"use strict";

/**
 * linux-hypr-adapter.cjs — Native Linux/Hyprland OS adapter for @aitherium/awkit-shell.
 *
 * Implements the EXACT same window, virtual desktop, volume, audio-playback,
 * and installed-app contract as win-appbar.cjs / encasing-shell.cjs on Win32,
 * allowing ONE shared @aitherium/awkit-shell UI codebase to run identically on
 * Windows (awdesk) and Linux (awnix0 / Hyprland).
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { execFile, spawn } = require("node:child_process");

const IGNORED_CLASSES = new Set([
  "chrome-hlmfknhcfhjjngckfpacgleffckpmphe__sidepanel.html-Default",
  "chrome-app.aitherium.com__embed_taskbar-Default",
  "Desk",
  "desk",
]);

const IGNORED_WORKSPACES = new Set([
  "special:awnix-right",
  "special:awnix-left",
  "special:desk-nudge-muted",
]);

function resolveHyprEnv(baseEnv = process.env) {
  const env = { ...baseEnv };
  const uid = typeof process.getuid === "function" ? process.getuid() : 1000;
  const rtDir = env.XDG_RUNTIME_DIR || `/run/user/${uid}`;
  env.XDG_RUNTIME_DIR = rtDir;
  if (!env.HYPRLAND_INSTANCE_SIGNATURE) {
    try {
      const hyprDir = path.join(rtDir, "hypr");
      const entries = fs.readdirSync(hyprDir)
        .map((name) => {
          const full = path.join(hyprDir, name);
          try { return { name, mtime: fs.statSync(full).mtimeMs }; } catch { return null; }
        })
        .filter(Boolean)
        .sort((a, b) => b.mtime - a.mtime);
      if (entries.length) env.HYPRLAND_INSTANCE_SIGNATURE = entries[0].name;
    } catch { /* ignore when not running under Hyprland */ }
  }
  return env;
}

function defaultExec(cmd, args, timeoutMs = 2000) {
  return new Promise((resolve) => {
    try {
      execFile(cmd, args, { timeout: timeoutMs, env: resolveHyprEnv() }, (err, stdout) => {
        if (err) return resolve("");
        resolve(String(stdout || ""));
      });
    } catch {
      resolve("");
    }
  });
}

function parseHyprClients(clientsRaw, activeRaw) {
  let clients;
  let active;
  try { clients = JSON.parse(clientsRaw || "[]"); } catch { clients = []; }
  try { active = JSON.parse(activeRaw || "{}"); } catch { active = {}; }
  if (!Array.isArray(clients)) return [];

  const activeAddr = String(active?.address || "");
  const out = [];
  for (const c of clients) {
    if (!c || typeof c !== "object") continue;
    const addr = String(c.address || "");
    const cls = String(c.class || "");
    const cl = cls.toLowerCase();
    const title = String(c.title || "");
    const ws = c.workspace && typeof c.workspace === "object" ? c.workspace : {};
    const wsId = Number(ws.id ?? 1);
    const wsName = String(ws.name || "");

    if (!addr || IGNORED_CLASSES.has(cls)) continue;
    if (IGNORED_WORKSPACES.has(wsName)) continue;
    if (cl.includes("copilot_sidepanel") || cl.includes("sidepanel.html")) continue;
    if (c.mapped === false && wsId > 0) continue;

    const minimized = wsId < 0;
    out.push({
      hwnd: addr,
      address: addr,
      title: title || cls || "Window",
      className: cls,
      process: cls,
      active: Boolean(activeAddr && addr === activeAddr && !minimized),
      minimized,
      docked: minimized,
      workspace: wsId,
      wsName,
    });
  }
  return out;
}

function parseHyprWorkspaces(workspacesRaw, activeRaw) {
  let list;
  let active;
  try { list = JSON.parse(workspacesRaw || "[]"); } catch { list = []; }
  try { active = JSON.parse(activeRaw || "{}"); } catch { active = {}; }

  const activeId = Math.max(1, Number(active?.id || 1));
  const ids = new Set([1, activeId]);
  if (Array.isArray(list)) {
    for (const w of list) {
      const id = Number(w?.id || 0);
      if (id > 0) ids.add(id);
    }
  }
  const maxId = Math.max(...ids);
  const desktops = [];
  for (let i = 1; i <= Math.min(12, Math.max(2, maxId)); i++) {
    const found = Array.isArray(list) ? list.find((w) => Number(w?.id) === i) : null;
    desktops.push({
      index: i - 1,
      id: i,
      guid: `hypr-ws-${i}`,
      name: String(found?.name || i),
    });
  }
  return {
    ok: true,
    count: desktops.length,
    activeIndex: Math.max(0, activeId - 1),
    current: `hypr-ws-${activeId}`,
    desktops,
  };
}

function parseWpctlVolume(raw) {
  const s = String(raw || "").trim();
  const m = s.match(/Volume:\s*([0-9.]+)/i);
  if (!m) return { ok: false, volume: null, muted: false };
  const vol = Math.max(0, Math.min(150, Math.round(parseFloat(m[1]) * 100)));
  const muted = /\[MUTED\]/i.test(s);
  return { ok: true, volume: Math.min(100, vol), muted };
}

function parsePrimaryMonitor(monitorsRaw) {
  let list;
  try { list = JSON.parse(monitorsRaw || "[]"); } catch { list = []; }
  if (!Array.isArray(list) || !list.length) {
    return { name: "eDP-1", scale: 1, width: 1920, height: 1080 };
  }
  const focused = list.find((m) => m && m.focused) || list[0];
  const scale = Number(focused?.scale);
  return {
    name: String(focused?.name || "eDP-1"),
    scale: Number.isFinite(scale) && scale > 0.2 ? scale : 1,
    width: Number(focused?.width || 1920),
    height: Number(focused?.height || 1080),
  };
}

function createLinuxHyprAdapter({ execFn = defaultExec } = {}) {
  async function listWindows() {
    const [clientsRaw, activeRaw] = await Promise.all([
      execFn("hyprctl", ["clients", "-j"], 1500),
      execFn("hyprctl", ["activewindow", "-j"], 1200),
    ]);
    return parseHyprClients(clientsRaw, activeRaw);
  }

  async function focusWindow(hwnd) {
    const addr = String(hwnd || "").trim();
    if (!addr) return false;
    const [clientsRaw, activeWsRaw] = await Promise.all([
      execFn("hyprctl", ["clients", "-j"], 1500),
      execFn("hyprctl", ["activeworkspace", "-j"], 1200),
    ]);
    let activeWs;
    try { activeWs = Math.max(1, Number(JSON.parse(activeWsRaw || "{}").id || 1)); } catch { activeWs = 1; }
    let target = null;
    try {
      const arr = JSON.parse(clientsRaw || "[]");
      if (Array.isArray(arr)) target = arr.find((c) => String(c?.address || "") === addr) || null;
    } catch { target = null; }

    const cmds = [];
    const targetWsId = Number(target?.workspace?.id ?? 1);
    if (targetWsId < 0) {
      cmds.push(`dispatch movetoworkspacesilent ${activeWs},address:${addr}`);
      const sz = Array.isArray(target?.size) ? target.size : [999, 999];
      if (target?.floating && (Number(sz[0]) < 680 || Number(sz[1]) < 460)) {
        cmds.push(`dispatch settiled address:${addr}`);
      }
    }
    cmds.push(`dispatch focuswindow address:${addr}`);
    await execFn("hyprctl", ["--batch", cmds.join(";")], 1500);
    return true;
  }

  async function minimizeWindow(hwnd) {
    const addr = String(hwnd || "").trim();
    if (!addr) return false;
    await execFn("hyprctl", ["dispatch", "movetoworkspacesilent", `special:hotbar,address:${addr}`], 1500);
    return true;
  }

  async function maximizeWindow(hwnd) {
    const addr = String(hwnd || "").trim();
    if (!addr) return false;
    await execFn("hyprctl", ["--batch", `dispatch focuswindow address:${addr};dispatch fullscreen 1`], 1500);
    return true;
  }

  async function closeWindow(hwnd) {
    const addr = String(hwnd || "").trim();
    if (!addr) return false;
    await execFn("hyprctl", ["dispatch", "closewindow", `address:${addr}`], 1500);
    return true;
  }

  async function controlActiveWindow(action) {
    const raw = await execFn("hyprctl", ["activewindow", "-j"], 1200);
    let addr;
    try { addr = String(JSON.parse(raw || "{}").address || ""); } catch { addr = ""; }
    if (!addr) return false;
    const act = String(action || "").trim().toLowerCase();
    if (act === "minimize") return minimizeWindow(addr);
    if (act === "maximize") return maximizeWindow(addr);
    if (act === "close") return closeWindow(addr);
    return false;
  }

  async function readVirtualDesktops() {
    const [wsRaw, activeRaw] = await Promise.all([
      execFn("hyprctl", ["workspaces", "-j"], 1200),
      execFn("hyprctl", ["activeworkspace", "-j"], 1200),
    ]);
    return parseHyprWorkspaces(wsRaw, activeRaw);
  }

  async function switchDesktop(targetIdx) {
    const idx = Math.max(1, Number(targetIdx) || 1);
    await execFn("hyprctl", ["dispatch", "workspace", String(idx)], 1200);
    return readVirtualDesktops();
  }

  async function newDesktop() {
    await execFn("hyprctl", ["dispatch", "workspace", "emptynm"], 1200);
    return readVirtualDesktops();
  }

  async function readMasterVolume() {
    const out = await execFn("wpctl", ["get-volume", "@DEFAULT_AUDIO_SINK@"], 1200);
    return parseWpctlVolume(out);
  }

  async function reserveShellMargins({ top = 0, bottom = 0, left = 0, right = 0, physical = true } = {}) {
    const monRaw = await execFn("hyprctl", ["monitors", "-j"], 1200);
    const mon = parsePrimaryMonitor(monRaw);
    const div = physical ? mon.scale : 1;
    const t = Math.max(0, Math.round(Number(top || 0) / div));
    const b = Math.max(0, Math.round(Number(bottom || 0) / div));
    const l = Math.max(0, Math.round(Number(left || 0) / div));
    const r = Math.max(0, Math.round(Number(right || 0) / div));
    const spec = `${mon.name},addreserved,${t},${b},${l},${r}`;
    await execFn("hyprctl", ["keyword", "monitor", spec], 1200);
    return { ok: true, monitor: mon.name, scale: mon.scale, reserved: { top: t, bottom: b, left: l, right: r }, spec };
  }

  async function clearShellMargins() {
    return reserveShellMargins({ top: 0, bottom: 0, left: 0, right: 0, physical: false });
  }

  async function syncHyprWindowRules(sourcePath, { homeDir = os.homedir(), fsImpl = fs } = {}) {
    const candidates = [
      sourcePath,
      path.join(__dirname, "..", "..", "vendor", "awkit-shell", "linux", "70-awkit-unified-shell.conf"),
      path.join(__dirname, "..", "..", "..", "..", "packages", "awkit-shell", "linux", "70-awkit-unified-shell.conf"),
      path.join(__dirname, "..", "..", "..", "aitheros-ui", "packages", "awkit-shell", "linux", "70-awkit-unified-shell.conf"),
    ].filter(Boolean);
    const src = candidates.find((p) => { try { return fsImpl.existsSync(p); } catch { return false; } });
    if (!src) return { ok: false, changed: false, reason: "missing-rules-template" };
    const dst = path.join(homeDir, ".config", "hypr", "conf.d", "70-awkit-unified-shell.conf");
    try {
      const content = fsImpl.readFileSync(src, "utf8");
      let prev;
      try { prev = fsImpl.readFileSync(dst, "utf8"); } catch { prev = ""; }
      if (prev === content) return { ok: true, changed: false, path: dst };
      fsImpl.mkdirSync(path.dirname(dst), { recursive: true });
      fsImpl.writeFileSync(dst, content, "utf8");
      await execFn("hyprctl", ["reload"], 1500);
      return { ok: true, changed: true, path: dst };
    } catch (err) {
      return { ok: false, changed: false, error: String(err?.message || err) };
    }
  }

  function openTerminal() {
    const env = resolveHyprEnv();
    for (const [bin, args] of [
      ["foot", []],
      ["kitty", []],
      ["alacritty", []],
      ["x-terminal-emulator", []],
    ]) {
      try {
        const child = spawn(bin, args, { detached: true, stdio: "ignore", env });
        child.on("error", () => {});
        child.unref();
        return true;
      } catch { /* try next */ }
    }
    return false;
  }

  async function openBrowser(url = "https://app.aitherium.com/os") {
    const wins = await listWindows();
    const hit = Array.isArray(wins)
      ? wins.find((w) => w && /^(chromium|chromium-browser|google-chrome|brave-browser)$/i.test(String(w.className || "")))
      : null;
    if (hit && hit.hwnd) return focusWindow(hit.hwnd);
    const env = resolveHyprEnv();
    for (const bin of ["chromium-browser", "chromium", "google-chrome", "xdg-open"]) {
      try {
        const args = bin === "xdg-open" ? [url] : ["--ozone-platform=wayland", url];
        const child = spawn(bin, args, { detached: true, stdio: "ignore", env });
        child.on("error", () => {});
        child.unref();
        return true;
      } catch { /* try next */ }
    }
    return false;
  }

  async function playAudioBase64(audioBase64, format = "mp3") {
    if (!audioBase64 || typeof audioBase64 !== "string") return false;
    const buf = Buffer.from(audioBase64, "base64");
    if (!buf.length) return false;
    const isRiff = buf.length >= 4 && buf.subarray(0, 4).toString("ascii") === "RIFF";
    const ext = isRiff ? "wav" : (String(format || "mp3").toLowerCase().includes("wav") ? "wav" : "mp3");
    const tmp = path.join(os.tmpdir(), `aither-narrate-${Date.now()}-${Math.random().toString(16).slice(2)}.${ext}`);
    try {
      fs.writeFileSync(tmp, buf);
      const playerCmds = ext === "wav"
        ? [["pw-play", [tmp]], ["paplay", [tmp]], ["ffplay", ["-nodisp", "-autoexit", "-loglevel", "quiet", tmp]]]
        : [["ffplay", ["-nodisp", "-autoexit", "-loglevel", "quiet", tmp]], ["pw-play", [tmp]]];
      for (const [bin, args] of playerCmds) {
        const ok = await new Promise((resolve) => {
          try {
            execFile(bin, args, { timeout: 60000 }, (err) => resolve(!err));
          } catch {
            resolve(false);
          }
        });
        if (ok) return true;
      }
      return false;
    } catch {
      return false;
    } finally {
      try { fs.unlinkSync(tmp); } catch { /* ignore */ }
    }
  }

  function listInstalledApps() {
    const dirs = [
      path.join(os.homedir(), ".local", "share", "applications"),
      "/usr/local/share/applications",
      "/usr/share/applications",
    ];
    const byName = new Map();
    for (const dir of dirs) {
      let files;
      try { files = fs.readdirSync(dir); } catch { continue; }
      for (const f of files) {
        if (!f.endsWith(".desktop")) continue;
        try {
          const txt = fs.readFileSync(path.join(dir, f), "utf8");
          if (/^NoDisplay=true$/m.test(txt)) continue;
          const nm = (txt.match(/^Name=(.+)$/m) || [])[1]?.trim();
          const ex = (txt.match(/^Exec=(.+)$/m) || [])[1]?.trim();
          if (!nm || !ex) continue;
          const key = nm.toLowerCase();
          if (!byName.has(key)) {
            byName.set(key, { name: nm, kind: "desktop", target: ex.replace(/\s+%[a-zA-Z]/g, ""), sub: "Linux App" });
          }
        } catch { /* ignore unreadable desktop file */ }
      }
    }
    return Array.from(byName.values()).sort((a, b) => a.name.localeCompare(b.name));
  }

  return {
    listWindows,
    focusWindow,
    minimizeWindow,
    maximizeWindow,
    closeWindow,
    controlActiveWindow,
    readVirtualDesktops,
    switchDesktop,
    newDesktop,
    readMasterVolume,
    reserveShellMargins,
    clearShellMargins,
    syncHyprWindowRules,
    openTerminal,
    openBrowser,
    playAudioBase64,
    listInstalledApps,
  };
}

module.exports = {
  resolveHyprEnv,
  parseHyprClients,
  parseHyprWorkspaces,
  parseWpctlVolume,
  parsePrimaryMonitor,
  createLinuxHyprAdapter,
};
