"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");

const fleetPower = require("./fleet-power.cjs");

test("buildMagicPacket builds exact 102-byte WoL packet (0xFF*6 + MAC*16)", () => {
  const pkt = fleetPower.buildMagicPacket("9c-bf-0d-02-47-dd");
  assert.equal(pkt.length, 102);
  for (let i = 0; i < 6; i += 1) {
    assert.equal(pkt[i], 0xff);
  }
  const expectedMac = Buffer.from("9CBF0D0247DD", "hex");
  for (let i = 0; i < 16; i += 1) {
    assert.deepEqual(pkt.subarray(6 + i * 6, 6 + (i + 1) * 6), expectedMac);
  }
  assert.throws(() => fleetPower.buildMagicPacket("not-a-mac"));
});

test("sendMagicPacket enables broadcast and sends 102 bytes to UDP port 9", async () => {
  const calls = [];
  const fakeDgram = {
    createSocket(type) {
      calls.push({ op: "createSocket", type });
      return {
        once() {},
        bind(port, cb) {
          calls.push({ op: "bind", port });
          cb();
        },
        setBroadcast(flag) {
          calls.push({ op: "setBroadcast", flag });
        },
        send(buf, offset, length, port, address, cb) {
          calls.push({ op: "send", length, port, address, bytes: Buffer.from(buf.subarray(offset, offset + length)) });
          cb(null);
        },
        close() {
          calls.push({ op: "close" });
        },
      };
    },
  };

  const res = await fleetPower.sendMagicPacket("02:00:00:00:00:01", { dgramImpl: fakeDgram });
  assert.equal(res.ok, true);
  assert.equal(res.mac, "02:00:00:00:00:01");
  assert.equal(res.port, 9);
  assert.equal(res.broadcast, "255.255.255.255");
  assert.equal(res.bytes, 102);

  assert.equal(calls.find((c) => c.op === "setBroadcast")?.flag, true);
  const sendCall = calls.find((c) => c.op === "send");
  assert.equal(sendCall.length, 102);
  assert.equal(sendCall.port, 9);
  assert.equal(sendCall.address, "255.255.255.255");
  assert.equal(calls.some((c) => c.op === "close"), true);
});

test("loadWolHosts defaults empty (no hardcoded MACs) and resolveWolTarget resolves user-configured names & raw MACs", () => {
  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), "aither-wol-test-"));
  try {
    const emptyHosts = fleetPower.loadWolHosts({ homeDir: tmpHome });
    assert.deepEqual(emptyHosts, []);

    const cfgPath = path.join(tmpHome, ".aither", "wol-hosts.json");
    fs.mkdirSync(path.dirname(cfgPath), { recursive: true });
    fs.writeFileSync(cfgPath, JSON.stringify({
      hosts: [
        { name: "workstation-a", mac: "02:00:00:00:00:01", broadcast: "255.255.255.255" },
        { name: "server-b", mac: "02:00:00:00:00:02", broadcast: "255.255.255.255" },
      ],
    }), "utf8");

    const hosts = fleetPower.loadWolHosts({ homeDir: tmpHome });
    assert.deepEqual(hosts.map((h) => h.name), ["workstation-a", "server-b"]);
    assert.equal(fleetPower.resolveWolTarget("WORKSTATION-A", { homeDir: tmpHome })?.mac, "02:00:00:00:00:01");
    assert.equal(fleetPower.resolveWolTarget("server-b", { homeDir: tmpHome })?.mac, "02:00:00:00:00:02");
    assert.equal(fleetPower.resolveWolTarget("11-22-33-44-55-66", { homeDir: tmpHome })?.mac, "11:22:33:44:55:66");
    assert.equal(fleetPower.resolveWolTarget("nonexistent", { homeDir: tmpHome }), null);
  } finally {
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
});

test("parsePowerCfgStates and getPowerStatus report local MACs and sleep/hibernate readiness", async () => {
  const sample = [
    "The following sleep states are available on this system:",
    "    Standby (S3)",
    "    Hibernate",
    "    Fast Startup",
    "",
    "The following sleep states are not available on this system:",
    "    Standby (S1)",
    "    Standby (S0 Low Power Idle)",
  ].join("\r\n");

  const parsed = fleetPower.parsePowerCfgStates(sample);
  assert.equal(parsed.sleepReady, true);
  assert.equal(parsed.hibernateReady, true);
  assert.equal(parsed.availableStates.length, 3);

  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), "aither-pwr-test-"));
  try {
    const status = await fleetPower.getPowerStatus({
      platform: "win32",
      homeDir: tmpHome,
      execFileImpl: (_cmd, _args, _opts, cb) => cb(null, sample),
      osImpl: {
        hostname: () => "TEST-WIN",
        networkInterfaces: () => ({
          Ethernet: [
            { internal: false, mac: "02:00:00:00:00:50", address: "192.0.2.50" },
          ],
          Loopback: [
            { internal: true, mac: "00:00:00:00:00:00", address: "127.0.0.1" },
          ],
        }),
      },
    });
    assert.equal(status.ok, true);
    assert.equal(status.hostname, "TEST-WIN");
    assert.equal(status.sleepReady, true);
    assert.equal(status.hibernateReady, true);
    assert.deepEqual(status.localMacs, [{ iface: "Ethernet", mac: "02:00:00:00:00:50", address: "192.0.2.50" }]);
    assert.equal(status.wolHosts.length, 0);
  } finally {
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
});

test("Windows power helpers invoke expected commands", () => {
  const spawned = [];
  const fakeSpawn = (cmd, args) => {
    spawned.push({ cmd, args });
    return { unref() {} };
  };

  assert.equal(fleetPower.lock({ spawnImpl: fakeSpawn, platform: "win32" }).ok, true);
  assert.equal(fleetPower.sleep({ spawnImpl: fakeSpawn, platform: "win32" }).ok, true);
  assert.equal(fleetPower.hibernate({ spawnImpl: fakeSpawn, platform: "win32" }).ok, true);

  let openedUri = "";
  assert.equal(fleetPower.powerSettings({ openExternal: (u) => { openedUri = u; }, platform: "win32" }).ok, true);
  assert.equal(openedUri, "ms-settings:powersleep");

  assert.deepEqual(spawned, [
    { cmd: "rundll32.exe", args: ["user32.dll,LockWorkStation"] },
    { cmd: "rundll32.exe", args: ["powrprof.dll,SetSuspendState", "0,1,0"] },
    { cmd: "shutdown.exe", args: ["/h"] },
  ]);
});
