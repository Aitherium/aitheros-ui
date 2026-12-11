"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { buildMatrix, encodeQrSvg, makeAdbQrPayload, makeAitherPairQr, parseMdnsServices } = require("./phone-qr.cjs");

test("makeAitherPairQr encodes zero-ADB multi-address pairing URI across QR Versions 6-9", () => {
  const qr = makeAitherPairQr({
    deskId: "desk-pc-1234abcd",
    deskName: "DESKTOP-EG38V5F",
    addrs: ["192.168.1.122", "192.168.1.232"],
    meshAddr: "100.64.0.31",
    port: 47938,
    code: "0123456789abcdef01234567",
  });
  assert.equal(qr.kind, "aither-link");
  assert.ok(qr.text.startsWith("aither://pair?"));
  assert.ok(qr.text.includes("192.168.1.122"));
  assert.ok(qr.text.includes("100.64.0.31"));
  assert.ok(qr.qrDataUrl.startsWith("data:image/svg+xml;base64,"));
  const grid = buildMatrix(qr.text);
  assert.ok(grid.length >= 41 && grid.length <= 53, `expected V6-V9 matrix, got ${grid.length}`);
  // Also verify Version 8 & 9 uneven-block encoding does not throw
  const v8 = buildMatrix("aither://pair?" + "x".repeat(130));
  assert.equal(v8.length, 49, "Version 8 is 49x49");
  const v9 = buildMatrix("aither://pair?" + "x".repeat(160));
  assert.equal(v9.length, 53, "Version 9 is 53x53");
});

test("makeAdbQrPayload produces standard Android Wireless Debugging WIFI:T:ADB QR SVG data URL", () => {
  const p = makeAdbQrPayload();
  assert.match(p.service, /^aither-[0-9a-f]{8}$/);
  assert.match(p.password, /^[0-9a-f]{12}$/);
  assert.equal(p.text, `WIFI:T:ADB;S:${p.service};P:${p.password};;`);
  assert.ok(p.qrDataUrl.startsWith("data:image/svg+xml;base64,"));
  const svg = Buffer.from(p.qrDataUrl.slice("data:image/svg+xml;base64,".length), "base64").toString("utf8");
  assert.match(svg, /^<svg /);
  const grid = buildMatrix(p.text);
  assert.equal(grid.length, 33, "44-byte payload fits Version 4-M (33x33)");
  assert.equal(encodeQrSvg("WIFI:T:ADB;S:aither-01234567;P:abcdef012345;;").startsWith("data:image/svg+xml;base64,"), true);
});

test("parseMdnsServices parses pairing and connect services from adb mdns services", () => {
  const sample = [
    "List of discovered mdns services",
    "aither-1234abcd\t_adb-tls-pairing._tcp\t192.168.1.121:41234",
    "adb-58281FDCG000BB-x1\t_adb-tls-connect._tcp\t192.168.1.121:38451",
    "",
  ].join("\r\n");
  const rows = parseMdnsServices(sample);
  assert.deepEqual(rows, [
    { name: "aither-1234abcd", type: "_adb-tls-pairing._tcp", hostPort: "192.168.1.121:41234", ip: "192.168.1.121" },
    { name: "adb-58281FDCG000BB-x1", type: "_adb-tls-connect._tcp", hostPort: "192.168.1.121:38451", ip: "192.168.1.121" },
  ]);
});
