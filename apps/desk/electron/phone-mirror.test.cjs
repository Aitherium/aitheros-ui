"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const {
  CODEC_H264,
  CTRL,
  ScrcpyVideoParser,
  encodeBackOrScreenOn,
  encodeKeycode,
  encodeResizeDisplay,
  encodeScroll,
  encodeSetClipboard,
  encodeStartApp,
  encodeText,
  encodeTouch,
  serverArgs,
} = require("./phone-mirror.cjs");

test("ScrcpyVideoParser parses device name, codec id, session meta, config, and key/delta frames across split TCP chunks", () => {
  const events = [];
  const parser = new ScrcpyVideoParser((m) => events.push(m));

  const dev = Buffer.alloc(64);
  dev.write("Pixel 10 Pro Fold", 0, "utf8");
  const codec = Buffer.alloc(4);
  codec.writeUInt32BE(CODEC_H264, 0);

  // Session meta packet: bit 63 set, width=1080, height=2340
  const sess = Buffer.alloc(12);
  sess.writeUInt32BE(0x80000000, 0);
  sess.writeUInt32BE(1080, 4);
  sess.writeUInt32BE(2340, 8);

  // Config packet: bit 62 set, 5 bytes SPS/PPS
  const cfgHdr = Buffer.alloc(12);
  cfgHdr.writeBigUInt64BE(1n << 62n, 0);
  cfgHdr.writeUInt32BE(5, 8);
  const cfgData = Buffer.from([0x00, 0x00, 0x00, 0x01, 0x67]);

  // Keyframe packet: bit 61 set, pts=123456, 4 bytes
  const keyHdr = Buffer.alloc(12);
  keyHdr.writeBigUInt64BE((1n << 61n) | 123456n, 0);
  keyHdr.writeUInt32BE(4, 8);
  const keyData = Buffer.from([0x00, 0x00, 0x00, 0x01]);

  const full = Buffer.concat([dev, codec, sess, cfgHdr, cfgData, keyHdr, keyData]);
  // Feed in awkward 7-byte chunks to prove boundary safety
  for (let i = 0; i < full.length; i += 7) {
    parser.push(full.subarray(i, i + 7));
  }

  assert.equal(events.length, 5);
  assert.deepEqual(events[0], { type: "device", deviceName: "Pixel 10 Pro Fold" });
  assert.deepEqual(events[1], { type: "codec", codecId: CODEC_H264 });
  assert.deepEqual(events[2], { type: "session", width: 1080, height: 2340, clientResize: false });
  assert.equal(events[3].type, "frame");
  assert.equal(events[3].config, true);
  assert.equal(events[3].key, false);
  assert.deepEqual(events[3].data, cfgData);
  assert.equal(events[4].type, "frame");
  assert.equal(events[4].config, false);
  assert.equal(events[4].key, true);
  assert.equal(events[4].pts, 123456);
  assert.deepEqual(events[4].data, keyData);
});

test("scrcpy v5.0.1 control packet encoders match ControlMessageReader byte layout", () => {
  const touch = encodeTouch({ action: 0, pointerId: -1n, x: 540, y: 1170, width: 1080, height: 2340, pressure: 1 });
  assert.equal(touch.length, 32);
  assert.equal(touch.readUInt8(0), CTRL.INJECT_TOUCH_EVENT);
  assert.equal(touch.readInt32BE(10), 540);
  assert.equal(touch.readInt32BE(14), 1170);
  assert.equal(touch.readUInt16BE(18), 1080);
  assert.equal(touch.readUInt16BE(20), 2340);
  assert.equal(touch.readUInt16BE(22), 0xffff);

  const scroll = encodeScroll({ x: 500, y: 900, width: 1080, height: 2340, hScroll: 0, vScroll: -4 });
  assert.equal(scroll.length, 21);
  assert.equal(scroll.readUInt8(0), CTRL.INJECT_SCROLL_EVENT);
  assert.ok(scroll.readInt16BE(15) < 0);

  const key = encodeKeycode(0, 66);
  assert.equal(key.length, 14);
  assert.equal(key.readInt32BE(2), 66);

  const text = encodeText("hi");
  assert.equal(text.length, 7);
  assert.equal(text.readUInt32BE(1), 2);

  const app = encodeStartApp("com.whatsapp");
  assert.equal(app.readUInt8(0), CTRL.START_APP);
  assert.equal(app.readUInt8(1), 12);

  const clip = encodeSetClipboard("hello", true);
  assert.equal(clip.readUInt8(0), CTRL.SET_CLIPBOARD);
  assert.equal(clip.readUInt8(9), 1);

  assert.equal(encodeBackOrScreenOn(0).length, 2);
  assert.equal(encodeResizeDisplay(1080, 2340).length, 5);
});

test("serverArgs enables new_display only in virtual mode and validates size spec", () => {
  const m = serverArgs({ scid: "1234abcd", mode: "mirror" });
  assert.ok(m.includes("scid=1234abcd"));
  assert.ok(!m.some((a) => a.startsWith("new_display=")));
  const v = serverArgs({ scid: "1234abcd", mode: "virtual", virtualSize: "1080x2340/420" });
  assert.ok(v.includes("new_display=1080x2340/420"));
  const bad = serverArgs({ scid: "1234abcd", mode: "virtual", virtualSize: "bad;reboot" });
  assert.ok(bad.includes("new_display=1080x2340/420"));
});
