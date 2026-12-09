"use strict";

/**
 * room-ear.cjs — LAN UDP Room Ear Arbitration (port 47942) for Windows & Linux awdesk.
 *
 * Parity with Aitherium/aitheros-ui desktop/linux/awnix-fairy-voice `_RoomEarArbiter`:
 *   - Broadcasts {"node", "idle_s", "rms", "claiming", "ts"} on UDP 47942.
 *   - On wake-word / speech onset, broadcasts claiming=true, waits 80ms for peer claims,
 *     and elects ONE deterministic winner across all machines in the room:
 *       1. Active input device (idle_s < 15s) beats idle devices
 *       2. Lowest idle_s
 *       3. Highest mic RMS (closest mic)
 *       4. Lexical node name tie-break
 */

const dgram = require("node:dgram");
const os = require("node:os");

const DEFAULT_PORT = Number(process.env.AWNIX_ROOM_EAR_PORT || 47942);

function estimateSpeakerDistance(rmsDb, noiseFloorDb = -55, micGainOffsetDb = 0) {
  const snrDb = Math.max(0, (Number(rmsDb) + Number(micGainOffsetDb)) - Number(noiseFloorDb));
  const rawD = 0.50 * Math.pow(10, (28.0 - snrDb) / (20.0 * 1.80));
  const estD = Math.max(0.15, Math.min(12.0, rawD));
  return { snrDb: Math.round(snrDb * 100) / 100, estDistM: Math.round(estD * 1000) / 1000 };
}

function createRoomEar({
  node = process.env.AWNIX_NODE_NAME || os.hostname(),
  port = DEFAULT_PORT,
  getIdleSeconds = () => 0,
  micGainOffsetDb = Number(process.env.AWNIX_MIC_GAIN_OFFSET_DB || 0),
  log = () => {},
} = {}) {
  let sock = null;
  let hbTimer = null;
  const peers = new Map();

  function start() {
    if (sock) return { ok: true, port, node };
    try {
      const s = dgram.createSocket({ type: "udp4", reuseAddr: true });
      s.on("error", (err) => {
        log(`[room-ear] udp error: ${err && err.message}`);
      });
      s.on("message", (buf) => {
        try {
          const msg = JSON.parse(buf.toString("utf8"));
          const peer = String(msg && msg.node || "");
          if (!peer || peer === node) return;
          const prms = Number(msg.rms_db ?? msg.rms ?? -60);
          const pfloor = Number(msg.noise_floor_db ?? -55);
          const est = estimateSpeakerDistance(prms, pfloor, 0);
          peers.set(peer, {
            node: peer,
            idle_s: Number(msg.idle_s ?? 999),
            rms: prms,
            snr_db: Number(msg.snr_db ?? est.snrDb),
            est_distance_m: Number(msg.est_distance_m ?? est.estDistM),
            arrival_ts_ms: Number(msg.arrival_ts_ms ?? 0),
            bio_verified: Boolean(msg.bio_verified),
            claiming: Boolean(msg.claiming),
            ts: Date.now(),
          });
        } catch { /* ignore malformed packet */ }
      });
      s.bind(port, () => {
        try { s.setBroadcast(true); } catch { /* ignore */ }
        broadcast(false, -60);
      });
      sock = s;
      // Broadcast idle_s presence every 1.5s so laptops in the room know which machine the owner is actively using.
      hbTimer = setInterval(() => broadcast(false, -60), 1500);
      if (hbTimer.unref) hbTimer.unref();
      return { ok: true, port, node };
    } catch (err) {
      return { ok: false, error: String((err && err.message) || err) };
    }
  }

  function broadcast(claiming, rms = -30, noiseFloor = -55, arrivalTsMs = 0, bioVerified = false) {
    if (!sock) return { snrDb: 0, estDistM: 12 };
    let idle_s;
    try { idle_s = Math.max(0, Number(getIdleSeconds()) || 0); } catch { idle_s = 0; }
    const est = estimateSpeakerDistance(rms, noiseFloor, micGainOffsetDb);
    const payload = Buffer.from(JSON.stringify({
      type: "hearth_acoustic_bid",
      node,
      idle_s: Math.round(idle_s * 100) / 100,
      rms: Math.round(Number(rms) * 10) / 10,
      rms_db: Math.round(Number(rms) * 100) / 100,
      noise_floor_db: Math.round(Number(noiseFloor) * 100) / 100,
      snr_db: est.snrDb,
      est_distance_m: est.estDistM,
      arrival_ts_ms: Math.round(Number(arrivalTsMs) * 100) / 100,
      bio_verified: Boolean(bioVerified),
      claiming: Boolean(claiming),
      ts: Date.now() / 1000,
    }), "utf8");
    try {
      sock.send(payload, 0, payload.length, port, "255.255.255.255");
    } catch { /* ignore */ }
    return est;
  }

  function tryClaim(rms = -30, waitMs = 80, opts = {}) {
    return new Promise((resolve) => {
      let myIdle = 0;
      try { myIdle = Math.max(0, Number(getIdleSeconds()) || 0); } catch { myIdle = 0; }
      const noiseFloor = Number(opts.noiseFloor ?? -55);
      const arrivalTsMs = Number(opts.arrivalTsMs ?? Date.now());
      const bioVerified = Boolean(opts.bioVerified);
      const myEst = broadcast(true, rms, noiseFloor, arrivalTsMs, bioVerified);
      setTimeout(() => {
        const now = Date.now();
        const cands = [{
          node,
          idle_s: myIdle,
          snr_db: myEst.snrDb,
          eff_d: Math.max(0.15, myEst.estDistM - (myIdle < 45 ? 0.20 : 0)),
          arrival_ts_ms: arrivalTsMs,
          bio: bioVerified ? 0 : 1,
        }];
        for (const p of peers.values()) {
          if (now - p.ts <= 1200 && p.claiming) {
            cands.push({
              node: p.node,
              idle_s: p.idle_s,
              snr_db: p.snr_db,
              eff_d: Math.max(0.15, p.est_distance_m - (p.idle_s < 45 ? 0.20 : 0)),
              arrival_ts_ms: p.arrival_ts_ms,
              bio: p.bio_verified ? 0 : 1,
            });
          }
        }
        const minEff = Math.min(...cands.map((c) => c.eff_d));
        cands.sort((a, b) => {
          if (a.bio !== b.bio) return a.bio - b.bio;
          const aTie = (a.eff_d - minEff) <= 0.25;
          const bTie = (b.eff_d - minEff) <= 0.25;
          const aDist = aTie ? 0 : Math.round(a.eff_d * 1000) / 1000;
          const bDist = bTie ? 0 : Math.round(b.eff_d * 1000) / 1000;
          if (aDist !== bDist) return aDist - bDist;
          if (aTie && bTie && a.arrival_ts_ms > 0 && b.arrival_ts_ms > 0 && a.arrival_ts_ms !== b.arrival_ts_ms) {
            return a.arrival_ts_ms - b.arrival_ts_ms;
          }
          if (a.snr_db !== b.snr_db) return b.snr_db - a.snr_db;
          return a.node.localeCompare(b.node);
        });
        const winner = cands[0].node;
        resolve({ won: winner === node, winner, peers: peers.size, estDistM: myEst.estDistM, snrDb: myEst.snrDb });
      }, waitMs);
    });
  }

  function stop() {
    if (hbTimer) { clearInterval(hbTimer); hbTimer = null; }
    if (!sock) return;
    try { sock.close(); } catch { /* ignore */ }
    sock = null;
  }

  return { start, stop, broadcast, tryClaim, node, port };
}

module.exports = { createRoomEar, DEFAULT_PORT };
