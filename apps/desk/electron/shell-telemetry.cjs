"use strict";

/**
 * shell-telemetry.cjs — Single-flight, TTL-cached desktop telemetry, window list,
 * and virtual desktop readers for AitherOS Encasing Shell.
 *
 * Eliminates overlapping `powershell.exe Get-Process` spawns and redundant
 * `LISTWIN` / registry probes across TopBar, WinStrip, Hotbar, and Radial.
 */

const { execFile } = require("node:child_process");
const http = require("node:http");
const os = require("node:os");

const DEFAULT_TELEMETRY_TTL_MS = 4000;
const DEFAULT_WINDOW_LIST_TTL_MS = 1750;
const DEFAULT_VDESK_TTL_MS = 30000;

function runExecAsync(execFileImpl, file, args, timeout = 1500) {
  return new Promise((resolve) => {
    try {
      execFileImpl(file, args, { timeout, windowsHide: true }, (err, stdout) => {
        resolve(err ? "" : String(stdout || "").trim());
      });
    } catch {
      resolve("");
    }
  });
}

function defaultFetchHealth(url, timeoutMs = 500) {
  return new Promise((resolve) => {
    try {
      const req = http.get(url, { timeout: timeoutMs, headers: { Accept: "application/json" } }, (res) => {
        res.resume();
        resolve(res.statusCode >= 200 && res.statusCode < 500);
      });
      req.on("timeout", () => { req.destroy(); resolve(false); });
      req.on("error", () => resolve(false));
    } catch {
      resolve(false);
    }
  });
}

function sampleCpuTotals(cpus) {
  if (!Array.isArray(cpus) || !cpus.length) return null;
  let idle = 0;
  let total = 0;
  for (const cpu of cpus) {
    const t = cpu && cpu.times;
    if (!t) continue;
    const u = Number(t.user || 0);
    const n = Number(t.nice || 0);
    const s = Number(t.sys || 0);
    const i = Number(t.idle || 0);
    const q = Number(t.irq || 0);
    idle += i;
    total += u + n + s + i + q;
  }
  return total > 0 ? { idle, total } : null;
}

function parseNvidiaSmiCsv(raw) {
  const txt = String(raw || "").trim();
  if (!txt) return null;
  const cols = txt.split(/\r?\n/)[0].split(",").map((s) => s.trim());
  if (cols.length < 5) return null;
  return {
    gpuName: cols[0].replace(/^NVIDIA GeForce\s+/i, ""),
    vramUsed: Math.round(Number(cols[1]) || 0),
    vramTot: Math.round(Number(cols[2]) || 0),
    gpuUtil: Math.round(Number(cols[3]) || 0),
    gpuTemp: Math.round(Number(cols[4]) || 0),
  };
}

function createShellTelemetry({
  osImpl = os,
  execFileImpl = execFile,
  fetchHealthImpl = defaultFetchHealth,
  platform = process.platform,
  nowFn = () => Date.now(),
  telemetryTtlMs = DEFAULT_TELEMETRY_TTL_MS,
  windowListTtlMs = DEFAULT_WINDOW_LIST_TTL_MS,
  vdeskTtlMs = DEFAULT_VDESK_TTL_MS,
  gpuTimeoutMs = 1500,
  awshTimeoutMs = 500,
} = {}) {
  let prevCpu = null;
  let telemCache = { ts: 0, dirty: true, data: null };
  let telemPending = null;
  let telemGen = 0;

  let winCache = { ts: 0, dirty: true, data: null };
  let winPending = null;
  let winGen = 0;

  let vdeskCache = { ts: 0, dirty: true, data: null };
  let vdeskPending = null;
  let vdGen = 0;

  function computeCpuPct() {
    let cpus;
    try { cpus = osImpl.cpus() || []; } catch { cpus = []; }
    const cur = sampleCpuTotals(cpus);
    if (!cur) return { count: 0, cpuPct: 0 };
    let cpuPct = 0;
    if (prevCpu && cur.total > prevCpu.total) {
      const dt = cur.total - prevCpu.total;
      const di = Math.max(0, cur.idle - prevCpu.idle);
      cpuPct = Math.max(0, Math.min(100, Math.round(((dt - di) / dt) * 100)));
    } else if (cur.total > 0) {
      cpuPct = Math.max(0, Math.min(100, Math.round(((cur.total - cur.idle) / cur.total) * 100)));
    }
    prevCpu = cur;
    return { count: cpus.length, cpuPct };
  }

  async function probeAwshOk() {
    for (const url of ["http://127.0.0.1:8362/health", "http://127.0.0.1:10001/health"]) {
      const ok = await fetchHealthImpl(url, awshTimeoutMs);
      if (ok) return true;
    }
    return false;
  }

  async function readHostTelemetry({ force = false } = {}) {
    const now = nowFn();
    if (!force && !telemCache.dirty && telemCache.data && (now - telemCache.ts) < telemetryTtlMs) {
      return telemCache.data;
    }
    if (telemPending) return telemPending;

    const gen = telemGen;
    const pending = (async () => {
      const tot = Number(osImpl.totalmem?.() || 0);
      const free = Number(osImpl.freemem?.() || 0);
      const used = Math.max(0, tot - free);
      const { count: cpus, cpuPct } = computeCpuPct();

      const snap = {
        platform,
        hostname: String(osImpl.hostname?.() || ""),
        cpus,
        cpuPct,
        ramTotGb: (tot / (1024 ** 3)).toFixed(1),
        ramUsedGb: (used / (1024 ** 3)).toFixed(1),
        ramPct: tot ? Math.round((used / tot) * 100) : 0,
        gpuName: "",
        vramUsed: 0,
        vramTot: 0,
        gpuUtil: 0,
        gpuTemp: 0,
        awshOk: false,
        procs: [],
      };

      const [nvRaw, awshOk] = await Promise.all([
        runExecAsync(
          execFileImpl,
          "nvidia-smi",
          [
            "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu",
            "--format=csv,noheader,nounits",
          ],
          gpuTimeoutMs,
        ),
        probeAwshOk(),
      ]);

      const gpu = parseNvidiaSmiCsv(nvRaw);
      if (gpu) {
        snap.gpuName = gpu.gpuName;
        snap.vramUsed = gpu.vramUsed;
        snap.vramTot = gpu.vramTot;
        snap.gpuUtil = gpu.gpuUtil;
        snap.gpuTemp = gpu.gpuTemp;
      }
      snap.awshOk = Boolean(awshOk);

      if (telemGen === gen) {
        telemCache = { ts: nowFn(), dirty: false, data: snap };
      }
      return snap;
    })();
    telemPending = pending;

    try {
      return await pending;
    } finally {
      if (telemPending === pending) telemPending = null;
    }
  }

  async function readWindowList(fetcher, { force = false } = {}) {
    if (typeof fetcher !== "function") return [];
    const now = nowFn();
    if (!force && !winCache.dirty && winCache.data !== null && (now - winCache.ts) < windowListTtlMs) {
      return winCache.data;
    }
    if (winPending) return winPending;

    const gen = winGen;
    const pending = (async () => {
      try {
        const res = await fetcher();
        const arr = Array.isArray(res) ? res : [];
        if (winGen === gen) {
          winCache = { ts: nowFn(), dirty: false, data: arr };
        }
        return arr;
      } catch {
        return Array.isArray(winCache.data) ? winCache.data : [];
      }
    })();
    winPending = pending;

    try {
      return await pending;
    } finally {
      if (winPending === pending) winPending = null;
    }
  }

  async function readVirtualDesktops(fetcher, { force = false } = {}) {
    const fallback = { desktops: [{ index: 1, guid: "", name: "Desktop 1" }], activeIndex: 0, count: 1 };
    if (typeof fetcher !== "function") return vdeskCache.data || fallback;
    const now = nowFn();
    if (!force && !vdeskCache.dirty && vdeskCache.data && (now - vdeskCache.ts) < vdeskTtlMs) {
      return vdeskCache.data;
    }
    if (vdeskPending) return vdeskPending;

    const gen = vdGen;
    const pending = (async () => {
      try {
        const res = await fetcher();
        if (res && typeof res === "object" && Array.isArray(res.desktops)) {
          if (vdGen === gen) {
            vdeskCache = { ts: nowFn(), dirty: false, data: res };
          }
          return res;
        }
        return vdeskCache.data || fallback;
      } catch {
        return vdeskCache.data || fallback;
      }
    })();
    vdeskPending = pending;

    try {
      return await pending;
    } finally {
      if (vdeskPending === pending) vdeskPending = null;
    }
  }

  function invalidateHostTelemetry() {
    telemGen += 1;
    telemCache.ts = 0;
    telemCache.dirty = true;
    telemPending = null;
  }

  function invalidateWindowList() {
    winGen += 1;
    winCache.ts = 0;
    winCache.dirty = true;
    winPending = null;
  }

  function invalidateVirtualDesktops() {
    vdGen += 1;
    vdeskCache.ts = 0;
    vdeskCache.dirty = true;
    vdeskPending = null;
  }

  function resetCache() {
    telemGen += 1;
    winGen += 1;
    vdGen += 1;
    telemCache = { ts: 0, dirty: true, data: null };
    winCache = { ts: 0, dirty: true, data: null };
    vdeskCache = { ts: 0, dirty: true, data: null };
    telemPending = null;
    winPending = null;
    vdeskPending = null;
  }

  return {
    readHostTelemetry,
    readWindowList,
    readVirtualDesktops,
    invalidateHostTelemetry,
    invalidateWindowList,
    invalidateVirtualDesktops,
    resetCache,
  };
}

const defaultTelemetry = createShellTelemetry();

module.exports = {
  DEFAULT_TELEMETRY_TTL_MS,
  DEFAULT_WINDOW_LIST_TTL_MS,
  DEFAULT_VDESK_TTL_MS,
  parseNvidiaSmiCsv,
  createShellTelemetry,
  readHostTelemetry: (opts) => defaultTelemetry.readHostTelemetry(opts),
  readWindowList: (fetcher, opts) => defaultTelemetry.readWindowList(fetcher, opts),
  readVirtualDesktops: (fetcher, opts) => defaultTelemetry.readVirtualDesktops(fetcher, opts),
  invalidateHostTelemetry: () => defaultTelemetry.invalidateHostTelemetry(),
  invalidateWindowList: () => defaultTelemetry.invalidateWindowList(),
  invalidateVirtualDesktops: () => defaultTelemetry.invalidateVirtualDesktops(),
  resetCache: () => defaultTelemetry.resetCache(),
};
