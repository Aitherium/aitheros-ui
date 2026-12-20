"use strict";

/**
 * phone-qr.cjs -- Zero-cable Android Wireless Debugging QR pairing + mDNS auto-connect.
 *
 * Implements standard Android 11+ Wireless Debugging QR pairing:
 *   1. Generates a one-time `WIFI:T:ADB;S:<service>;P:<password>;;` payload.
 *   2. Encodes it as a standard ISO/IEC 18004 QR Code (Byte mode, ECC Level M,
 *      Version 3/4, pure zero-dependency GF(256) Reed-Solomon) -> SVG data URL.
 *   3. Watches `adb mdns services` for `<service>._adb-tls-pairing._tcp`, runs
 *      `adb pair <host:port> <password>`, then watches `_adb-tls-connect._tcp`
 *      on the phone's IP and runs `adb connect <host:port>` automatically.
 */

const { execFile } = require("node:child_process");
const nodeCrypto = require("node:crypto");

const PAIR_TIMEOUT_MS = 180_000;
const MDNS_POLL_MS = 1000;

// ── Pure ISO/IEC 18004 QR encoder (Byte mode, ECC Level M, Versions 2–5) ──────

const GF_EXP = new Uint8Array(512);
const GF_LOG = new Uint8Array(256);
(() => {
  let x = 1;
  for (let i = 0; i < 255; i += 1) {
    GF_EXP[i] = x;
    GF_LOG[x] = i;
    x <<= 1;
    if (x & 0x100) x ^= 0x11d;
  }
  for (let i = 255; i < 512; i += 1) GF_EXP[i] = GF_EXP[i - 255];
})();

function gfMul(a, b) {
  return a === 0 || b === 0 ? 0 : GF_EXP[GF_LOG[a] + GF_LOG[b]];
}

function rsGenerator(degree) {
  let poly = [1];
  for (let i = 0; i < degree; i += 1) {
    const next = new Array(poly.length + 1).fill(0);
    const factor = GF_EXP[i];
    for (let j = 0; j < poly.length; j += 1) {
      next[j] ^= poly[j];
      next[j + 1] ^= gfMul(poly[j], factor);
    }
    poly = next;
  }
  return poly;
}

function rsRemainder(data, ecCount) {
  const gen = rsGenerator(ecCount);
  const res = new Uint8Array(ecCount);
  for (const byte of data) {
    const factor = byte ^ res[0];
    res.copyWithin(0, 1);
    res[ecCount - 1] = 0;
    if (factor !== 0) {
      for (let i = 0; i < ecCount; i += 1) {
        res[i] ^= gfMul(gen[i + 1], factor);
      }
    }
  }
  return res;
}

// Level M tables (ISO/IEC 18004 Table 9): Versions 2–9 (all use 8-bit byte count indicator; up to 180 bytes!)
// Each group entry: [blockCount, dataCwPerBlock]
const VERSIONS_M = [
  { v: 2, dataCw: 28, ecPerBlock: 16, groups: [[1, 28]], align: [6, 18] },
  { v: 3, dataCw: 44, ecPerBlock: 26, groups: [[1, 44]], align: [6, 22] },
  { v: 4, dataCw: 64, ecPerBlock: 18, groups: [[2, 32]], align: [6, 26] },
  { v: 5, dataCw: 86, ecPerBlock: 24, groups: [[2, 43]], align: [6, 30] },
  { v: 6, dataCw: 108, ecPerBlock: 16, groups: [[4, 27]], align: [6, 34] },
  { v: 7, dataCw: 124, ecPerBlock: 18, groups: [[4, 31]], align: [6, 22, 38] },
  { v: 8, dataCw: 154, ecPerBlock: 22, groups: [[2, 38], [2, 39]], align: [6, 24, 42] },
  { v: 9, dataCw: 182, ecPerBlock: 22, groups: [[3, 36], [2, 37]], align: [6, 26, 46] },
];

function versionBits(v) {
  // ISO/IEC 18004 Annex D: 18-bit BCH(18,6) version info (poly 0x1f25), used for Version >= 7.
  let rem = v << 12;
  for (let i = 17; i >= 12; i -= 1) {
    if ((rem >>> i) & 1) rem ^= 0x1f25 << (i - 12);
  }
  return (v << 12) | rem;
}

function pickVersion(byteLen) {
  // Byte mode header: 4 bits mode (0100) + 8 bits len + 8*byteLen + 4 bits terminator
  const needCw = Math.ceil((4 + 8 + byteLen * 8) / 8);
  const found = VERSIONS_M.find((spec) => needCw <= spec.dataCw);
  if (!found) throw new Error(`QR payload too long (${byteLen} bytes)`);
  return found;
}

function buildCodewords(bytes, spec) {
  const bits = [];
  const pushBits = (val, len) => {
    for (let i = len - 1; i >= 0; i -= 1) bits.push((val >>> i) & 1);
  };
  pushBits(0b0100, 4); // Byte mode
  pushBits(bytes.length, 8);
  for (const b of bytes) pushBits(b, 8);
  const maxBits = spec.dataCw * 8;
  pushBits(0, Math.min(4, maxBits - bits.length));
  while (bits.length % 8 !== 0) bits.push(0);
  const data = [];
  for (let i = 0; i < bits.length; i += 8) {
    let v = 0;
    for (let j = 0; j < 8; j += 1) v = (v << 1) | bits[i + j];
    data.push(v);
  }
  const pad = [0xec, 0x11];
  for (let i = 0; data.length < spec.dataCw; i += 1) data.push(pad[i & 1]);

  // Split into Group 1 (+ optional Group 2) blocks and interleave per ISO/IEC 18004 §7.6
  const dataBlocks = [];
  const ecBlocks = [];
  let pos = 0;
  let maxBlockLen = 0;
  for (const [count, blockLen] of spec.groups) {
    if (blockLen > maxBlockLen) maxBlockLen = blockLen;
    for (let b = 0; b < count; b += 1) {
      const slice = data.slice(pos, pos + blockLen);
      pos += blockLen;
      dataBlocks.push(slice);
      ecBlocks.push(rsRemainder(slice, spec.ecPerBlock));
    }
  }
  const out = [];
  for (let i = 0; i < maxBlockLen; i += 1) {
    for (const blk of dataBlocks) {
      if (i < blk.length) out.push(blk[i]);
    }
  }
  for (let i = 0; i < spec.ecPerBlock; i += 1) {
    for (const ec of ecBlocks) out.push(ec[i]);
  }
  return out;
}

function formatBits(mask) {
  // ECC Level M = 00 -> 5-bit data = (0b00 << 3) | mask
  const data = (0b00 << 3) | (mask & 7);
  let rem = data << 10;
  for (let i = 14; i >= 10; i -= 1) {
    if ((rem >>> i) & 1) rem ^= 0x537 << (i - 10);
  }
  return ((data << 10) | rem) ^ 0x5412;
}

function maskCond(mask, r, c) {
  switch (mask) {
    case 0: return (r + c) % 2 === 0;
    case 1: return r % 2 === 0;
    case 2: return c % 3 === 0;
    case 3: return (r + c) % 3 === 0;
    case 4: return (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0;
    case 5: return ((r * c) % 2) + ((r * c) % 3) === 0;
    case 6: return (((r * c) % 2) + ((r * c) % 3)) % 2 === 0;
    default: return (((r + c) % 2) + ((r * c) % 3)) % 2 === 0;
  }
}

function buildMatrix(text) {
  const bytes = Buffer.from(String(text || ""), "utf8");
  const spec = pickVersion(bytes.length);
  const size = spec.v * 4 + 17;
  const codewords = buildCodewords(bytes, spec);

  const isFunc = Array.from({ length: size }, () => new Uint8Array(size));
  const base = Array.from({ length: size }, () => new Uint8Array(size));

  const setFunc = (r, c, dark) => {
    if (r < 0 || c < 0 || r >= size || c >= size) return;
    isFunc[r][c] = 1;
    base[r][c] = dark ? 1 : 0;
  };

  // Finder patterns + separators
  const drawFinder = (r0, c0) => {
    for (let dr = -1; dr <= 7; dr += 1) {
      for (let dc = -1; dc <= 7; dc += 1) {
        const inBox = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6;
        const border = dr === 0 || dr === 6 || dc === 0 || dc === 6;
        const center = dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4;
        setFunc(r0 + dr, c0 + dc, inBox && (border || center));
      }
    }
  };
  drawFinder(0, 0);
  drawFinder(0, size - 7);
  drawFinder(size - 7, 0);

  // Alignment pattern(s)
  for (const r of spec.align) {
    for (const c of spec.align) {
      if ((r === 6 && c === 6) || (r === 6 && c === size - 7) || (r === size - 7 && c === 6)) continue;
      for (let dr = -2; dr <= 2; dr += 1) {
        for (let dc = -2; dc <= 2; dc += 1) {
          const d = Math.max(Math.abs(dr), Math.abs(dc));
          setFunc(r + dr, c + dc, d !== 1);
        }
      }
    }
  }

  // Timing patterns
  for (let i = 8; i < size - 8; i += 1) {
    if (!isFunc[6][i]) setFunc(6, i, i % 2 === 0);
    if (!isFunc[i][6]) setFunc(i, 6, i % 2 === 0);
  }

  // Reserve format info strips + dark module
  for (let i = 0; i <= 8; i += 1) {
    if (!isFunc[8][i]) setFunc(8, i, false);
    if (!isFunc[i][8]) setFunc(i, 8, false);
  }
  for (let i = size - 8; i < size; i += 1) {
    setFunc(8, i, false);
    setFunc(i, 8, false);
  }
  setFunc(size - 8, 8, true);

  // Version information blocks for Version >= 7 (ISO/IEC 18004 Figure 27)
  if (spec.v >= 7) {
    const vb = versionBits(spec.v);
    for (let i = 0; i < 18; i += 1) {
      const bit = Boolean((vb >>> i) & 1);
      const a = Math.floor(i / 3);
      const b = size - 11 + (i % 3);
      setFunc(a, b, bit); // top-right 6x3 block
      setFunc(b, a, bit); // bottom-left 3x6 block
    }
  }

  // Place data bits in standard zigzag
  let bitIdx = 0;
  const totalBits = codewords.length * 8;
  for (let right = size - 1; right >= 1; right -= 2) {
    if (right === 6) right = 5;
    const upward = ((size - 1 - right) >> 1) % 2 === 0;
    for (let step = 0; step < size; step += 1) {
      const r = upward ? size - 1 - step : step;
      for (let j = 0; j < 2; j += 1) {
        const c = right - j;
        if (isFunc[r][c]) continue;
        let bit = 0;
        if (bitIdx < totalBits) {
          bit = (codewords[bitIdx >> 3] >>> (7 - (bitIdx & 7))) & 1;
          bitIdx += 1;
        }
        base[r][c] = bit;
      }
    }
  }

  const writeFormat = (grid, mask) => {
    const bits = formatBits(mask);
    // ISO/IEC 18004 Figure 25: bit 14 (MSB) at (8,0) and (size-1,8); bit 0 (LSB) at (0,8) and (8,size-1).
    for (let i = 0; i <= 5; i += 1) grid[8][i] = (bits >>> (14 - i)) & 1;
    grid[8][7] = (bits >>> 8) & 1;
    grid[8][8] = (bits >>> 7) & 1;
    grid[7][8] = (bits >>> 6) & 1;
    for (let i = 0; i <= 5; i += 1) grid[5 - i][8] = (bits >>> (5 - i)) & 1;
    for (let i = 0; i < 7; i += 1) grid[size - 1 - i][8] = (bits >>> (14 - i)) & 1;
    for (let i = 0; i < 8; i += 1) grid[8][size - 8 + i] = (bits >>> (7 - i)) & 1;
    grid[size - 8][8] = 1;
  };

  // Pick lowest-penalty mask (runs + 2x2 blocks + dark balance)
  let bestGrid = null;
  let bestScore = Infinity;
  for (let mask = 0; mask < 8; mask += 1) {
    const g = base.map((row, r) => row.map((v, c) => (isFunc[r][c] ? v : v ^ (maskCond(mask, r, c) ? 1 : 0))));
    writeFormat(g, mask);
    let score = 0;
    let dark = 0;
    for (let r = 0; r < size; r += 1) {
      let runR = 1;
      let runC = 1;
      for (let c = 0; c < size; c += 1) {
        if (g[r][c]) dark += 1;
        if (c > 0) {
          if (g[r][c] === g[r][c - 1]) { runR += 1; if (runR === 5) score += 3; else if (runR > 5) score += 1; } else runR = 1;
          if (g[c][r] === g[c - 1][r]) { runC += 1; if (runC === 5) score += 3; else if (runC > 5) score += 1; } else runC = 1;
        }
        if (r < size - 1 && c < size - 1) {
          const s = g[r][c] + g[r][c + 1] + g[r + 1][c] + g[r + 1][c + 1];
          if (s === 0 || s === 4) score += 3;
        }
        if (c <= size - 11) {
          // ISO/IEC 18004 Rule 3: penalize finder-like 1:1:3:1:1 patterns (10111010000 or 00001011101)
          const rMatch = (g[r][c] === 1 && g[r][c + 1] === 0 && g[r][c + 2] === 1 && g[r][c + 3] === 1 && g[r][c + 4] === 1 && g[r][c + 5] === 0 && g[r][c + 6] === 1 && g[r][c + 7] === 0 && g[r][c + 8] === 0 && g[r][c + 9] === 0 && g[r][c + 10] === 0)
            || (g[r][c] === 0 && g[r][c + 1] === 0 && g[r][c + 2] === 0 && g[r][c + 3] === 0 && g[r][c + 4] === 1 && g[r][c + 5] === 0 && g[r][c + 6] === 1 && g[r][c + 7] === 1 && g[r][c + 8] === 1 && g[r][c + 9] === 0 && g[r][c + 10] === 1);
          if (rMatch) score += 40;
          const cMatch = (g[c][r] === 1 && g[c + 1][r] === 0 && g[c + 2][r] === 1 && g[c + 3][r] === 1 && g[c + 4][r] === 1 && g[c + 5][r] === 0 && g[c + 6][r] === 1 && g[c + 7][r] === 0 && g[c + 8][r] === 0 && g[c + 9][r] === 0 && g[c + 10][r] === 0)
            || (g[c][r] === 0 && g[c + 1][r] === 0 && g[c + 2][r] === 0 && g[c + 3][r] === 0 && g[c + 4][r] === 1 && g[c + 5][r] === 0 && g[c + 6][r] === 1 && g[c + 7][r] === 1 && g[c + 8][r] === 1 && g[c + 9][r] === 0 && g[c + 10][r] === 1);
          if (cMatch) score += 40;
        }
      }
    }
    score += Math.floor(Math.abs((dark * 100) / (size * size) - 50) / 5) * 10;
    if (score < bestScore) { bestScore = score; bestGrid = g; }
  }
  return bestGrid;
}

function encodeQrSvg(text) {
  const grid = buildMatrix(text);
  const n = grid.length;
  const q = 4;
  const dim = n + q * 2;
  let d = "";
  for (let r = 0; r < n; r += 1) {
    for (let c = 0; c < n; c += 1) {
      if (grid[r][c]) d += `M${c + q},${r + q}h1v1h-1z`;
    }
  }
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${dim} ${dim}" shape-rendering="crispEdges"><rect width="${dim}" height="${dim}" fill="#fff"/><path d="${d}" fill="#000"/></svg>`;
  return `data:image/svg+xml;base64,${Buffer.from(svg, "utf8").toString("base64")}`;
}

/**
 * Generate a zero-ADB, zero-Developer-Options Aither Phone Link pairing QR.
 * Scanned directly inside the Aither Android app; works over LAN, Tailscale,
 * or Cloudflare Tunnel across any router/firewall with zero mDNS.
 */
function makeAitherPairQr({ deskId, deskName = "", addrs = [], meshAddr = "", port = 47938, code } = {}) {
  const cleanAddrs = [...new Set((Array.isArray(addrs) ? addrs : []).map((a) => String(a || "").trim()).filter(Boolean))].slice(0, 4);
  const params = new URLSearchParams();
  params.set("v", "1");
  params.set("d", String(deskId || "").slice(0, 64));
  if (deskName) params.set("n", String(deskName).slice(0, 28));
  if (cleanAddrs.length) params.set("a", cleanAddrs.join(","));
  if (meshAddr) params.set("m", String(meshAddr).trim());
  params.set("p", String(Number(port) || 47938));
  params.set("c", String(code || ""));
  const text = `aither://pair?${params.toString()}`;
  return {
    kind: "aither-link",
    deskId: String(deskId || ""),
    deskName: String(deskName || ""),
    addrs: cleanAddrs,
    lanAddrs: cleanAddrs,
    meshAddr: String(meshAddr || ""),
    port: Number(port) || 47938,
    code: String(code || ""),
    uri: text,
    text,
    qrDataUrl: encodeQrSvg(text),
  };
}

/** Generate a fresh Android 11+ Wireless Debugging QR code payload. */
function makeAdbQrPayload() {
  const service = `aither-${nodeCrypto.randomBytes(4).toString("hex")}`;
  const password = nodeCrypto.randomBytes(6).toString("hex");
  const text = `WIFI:T:ADB;S:${service};P:${password};;`;
  return { service, password, text, qrDataUrl: encodeQrSvg(text) };
}

/** Parse `adb mdns services` output into [{name, type, hostPort, ip}]. */
function parseMdnsServices(stdout) {
  const out = [];
  for (const line of String(stdout || "").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("List of")) continue;
    const parts = trimmed.split(/\s+/);
    if (parts.length < 3) continue;
    const [name, type, hostPort] = parts;
    if (!/:\d{2,5}$/.test(hostPort)) continue;
    const ip = hostPort.replace(/:\d+$/, "");
    out.push({ name, type, hostPort, ip });
  }
  return out;
}

function runAdb(adbBin, argv, timeoutMs = 10_000) {
  return new Promise((resolve) => {
    execFile(adbBin, argv, { timeout: timeoutMs, windowsHide: true, maxBuffer: 256 * 1024 }, (err, stdout, stderr) => {
      resolve({ ok: !err, error: err, stdout: String(stdout || ""), stderr: String(stderr || "") });
    });
  });
}

/**
 * Manage one live QR pairing session: displays a fresh QR code and polls
 * `adb mdns services` until the phone scans it, pairs automatically, and
 * connects to the phone's `_adb-tls-connect._tcp` endpoint.
 */
function createQrPairManager({ adbBin = "adb", onChange = () => {}, onConnected = () => {} } = {}) {
  let session = null;

  function snapshot() {
    if (!session) return null;
    return {
      active: session.active,
      state: session.state,
      message: session.message,
      qrDataUrl: session.qrDataUrl,
      service: session.service,
    };
  }

  function stop() {
    if (!session) return;
    session.active = false;
    if (session.timer) clearTimeout(session.timer);
    session = null;
    onChange();
  }

  function start() {
    stop();
    const payload = makeAdbQrPayload();
    const s = {
      ...payload,
      active: true,
      state: "scanning",
      message: "On your phone: Settings → Developer options → Wireless debugging → Pair device with QR code",
      pairedIp: "",
      startedAt: Date.now(),
      timer: null,
      busy: false,
    };
    session = s;
    onChange();

    const tick = async () => {
      if (!s.active || session !== s) return;
      if (Date.now() - s.startedAt > PAIR_TIMEOUT_MS) {
        s.state = "expired";
        s.message = "QR code expired — click New QR to generate another.";
        s.active = false;
        onChange();
        return;
      }
      if (!s.busy) {
        s.busy = true;
        try {
          const r = await runAdb(adbBin, ["mdns", "services"], 5000);
          const svcs = r.ok ? parseMdnsServices(r.stdout) : [];
          if (!s.pairedIp) {
            const match = svcs.find((x) => x.name === s.service && x.type.includes("_adb-tls-pairing"));
            if (match) {
              s.state = "pairing";
              s.message = `Found phone at ${match.hostPort} — pairing…`;
              onChange();
              const pr = await runAdb(adbBin, ["pair", match.hostPort, s.password], 15_000);
              const out = `${pr.stdout} ${pr.stderr}`.trim();
              if (pr.ok && /Successfully paired/i.test(out)) {
                s.pairedIp = match.ip;
                s.state = "connecting";
                s.message = "Paired! Connecting to Wireless Debugging…";
                onChange();
              } else {
                s.state = "error";
                s.message = out.slice(0, 180) || "Pairing failed — try New QR.";
                onChange();
              }
            }
          }
          if (s.pairedIp) {
            const conn = svcs.find((x) => x.ip === s.pairedIp && x.type.includes("_adb-tls-connect"))
              || svcs.find((x) => x.type.includes("_adb-tls-connect"));
            if (conn) {
              const cr = await runAdb(adbBin, ["connect", conn.hostPort], 10_000);
              const out = `${cr.stdout} ${cr.stderr}`.trim();
              if (cr.ok && /connected to/i.test(out)) {
                s.state = "paired";
                s.message = `Connected wirelessly (${conn.hostPort})!`;
                s.active = false;
                onChange();
                onConnected({ serial: conn.hostPort, ip: conn.ip });
                return;
              }
            }
          }
        } catch { /* retry next second */ } finally {
          s.busy = false;
        }
      }
      if (s.active && session === s) {
        s.timer = setTimeout(tick, MDNS_POLL_MS);
        if (s.timer.unref) s.timer.unref();
      }
    };

    s.timer = setTimeout(tick, 400);
    if (s.timer.unref) s.timer.unref();
    return snapshot();
  }

  return { start, stop, snapshot };
}

module.exports = {
  buildMatrix,
  createQrPairManager,
  encodeQrSvg,
  makeAdbQrPayload,
  makeAitherPairQr,
  parseMdnsServices,
};
