"use strict";

/**
 * files-window.cjs — the Files page's standalone twin, and the owner of its IPC.
 *
 * Same shape as ops-window.cjs. The page is the OWNER's local file explorer:
 * roots from cast.json (files-access.cjs), list / open / reveal in Explorer /
 * hand to agent, and the per-root switch that lets agents READ a root through
 * the desk MCP files_* tools.
 *
 * 2026-11-01 (owner: "do the same for file explorer"): the page is a real
 * Explorer replacement. The OWNER's write verbs -- new folder, rename, copy,
 * move, delete, drop-import, properties, preview, thumbnails, Send to Aitherium,
 * Ask Aither -- live in files-ops.cjs and are reachable ONLY through these IPC
 * channels, i.e. the owner's own page. The agent half (files-access agent, the
 * desk MCP files_* tools) is untouched and stays read-only. Delete is always
 * shell.trashItem (the Recycle Bin). The Win+E switch is files-wine.cjs.
 *
 * "Hand to agent" posts the path into the chat (main injects the poster with
 * setFilesHandOff -- the same relay line a dropped file produces) and says, in
 * that line, whether agents can actually read it. Handing over a path in an
 * UNSHARED root does not grant anything: the line says so, and the owner flips
 * the switch if he means it.
 *
 * 🚩 Sender check: every desk:files-* channel answers ONLY the local
 * electron/files.html (the detached window or the console's pane iframe), judged
 * on event.senderFrame.url as an exact file path -- never a substring. Any other
 * frame gets {ok:false, reason}. Import sources are resolved from dropped File
 * objects INSIDE the preload (importFiles), so page script never names a source.
 *
 * The Win+E switch stays shut (files-wine `routed`) until main.cjs routes
 * `--files` and says so with setFilesLaunchRouted(true).
 */

const fs = require("node:fs");
const os = require("node:os");
const net = require("node:net");
const path = require("node:path");
const { execFile, spawn } = require("node:child_process");
const { fileURLToPath } = require("node:url");
const dockIn = require("./dock-in-model.cjs");

let meshCache = { ts: 0, data: null };

function execText(cmd, args, timeout = 4000) {
  return new Promise((resolve) => {
    try {
      execFile(cmd, args, { timeout, windowsHide: true, maxBuffer: 2 * 1024 * 1024 }, (err, stdout) => {
        resolve(err ? "" : String(stdout || "").trim());
      });
    } catch { resolve(""); }
  });
}

function tcpOpen(ip, port, timeout = 350) {
  return new Promise((resolve) => {
    const s = new net.Socket();
    let done = false;
    const fin = (ok) => { if (!done) { done = true; try { s.destroy(); } catch { /* ignore */ } resolve(ok); } };
    s.setTimeout(timeout);
    s.once("connect", () => fin(true));
    s.once("timeout", () => fin(false));
    s.once("error", () => fin(false));
    try { s.connect(port, ip); } catch { fin(false); }
  });
}

function humanSize(n) {
  if (n == null || n < 0) return "—";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let v = Number(n);
  let i = 0;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i += 1; }
  return (i ? v.toFixed(1) : String(Math.round(v))) + " " + u[i];
}

function toWslPath(winPath) {
  const m = String(winPath || "").match(/^([A-Za-z]):[\\/](.*)$/);
  if (!m) return String(winPath || "");
  return `/mnt/${m[1].toLowerCase()}/${m[2].replace(/\\/g, "/")}`;
}

function findInPath(binName, env = process.env, platform = process.platform) {
  const pathVar = String((env && (env.PATH || env.Path)) || "");
  const sep = platform === "win32" ? ";" : ":";
  const dirs = pathVar.split(sep).filter(Boolean);
  if (platform !== "win32") {
    const lbin = path.join(os.homedir(), ".local", "bin");
    if (!dirs.includes(lbin)) dirs.unshift(lbin);
  }
  for (const dir of dirs) {
    const full = path.join(dir, binName);
    try {
      if (fs.existsSync(full) && fs.statSync(full).isFile()) return full;
    } catch { /* ignore */ }
  }
  return null;
}

function isValidSshTarget(host) {
  const h = String(host || "").trim();
  if (!h || h.length > 255 || h.startsWith("-")) return false;
  return /^[A-Za-z0-9._@:[\]-]+$/.test(h);
}

/**
 * Cross-OS terminal / SSH launcher for Files window actions (Windows, macOS, Linux).
 * Always attaches an error listener so missing binaries never emit uncaught ENOENT.
 */
function launchTerminal({
  cwd = null,
  sshHost = null,
  title = "",
  platform = process.platform,
  spawnImpl = spawn,
  findBin = findInPath,
} = {}) {
  if (sshHost != null) {
    const h = String(sshHost).trim();
    if (!isValidSshTarget(h)) throw new Error("invalid ssh host");
    const safeTitle = String(title || `SSH ${h}`).replace(/[\r\n"\\]/g, " ").trim();
    if (platform === "win32") {
      const wt = findBin("wt.exe", process.env, platform);
      const [cmd, args] = wt
        ? [wt, ["--title", safeTitle, "ssh", "--", h]]
        : ["cmd.exe", ["/c", "start", safeTitle, "ssh", "--", h]];
      const child = spawnImpl(cmd, args, { detached: true, stdio: "ignore", windowsHide: false });
      if (child && typeof child.on === "function") child.on("error", () => {});
      if (child && typeof child.unref === "function") child.unref();
      return { ok: true, cmd, args };
    }
    if (platform === "darwin") {
      const safeCmd = `ssh -- ${h}`.replace(/["\\]/g, "");
      const child = spawnImpl("osascript", ["-e", `tell application "Terminal" to do script "${safeCmd}"`, "-e", 'tell application "Terminal" to activate'], { detached: true, stdio: "ignore" });
      if (child && typeof child.on === "function") child.on("error", () => {});
      if (child && typeof child.unref === "function") child.unref();
      return { ok: true, cmd: "osascript", args: ["Terminal", h] };
    }
    const linuxCands = [
      ["awdesk", ["terminal", "--title", safeTitle, "--cmd", `ssh -- ${h}`]],
      ["foot", ["-T", safeTitle, "-e", "ssh", "--", h]],
      ["kitty", ["--title", safeTitle, "ssh", "--", h]],
      ["alacritty", ["-t", safeTitle, "-e", "ssh", "--", h]],
      ["ghostty", ["-e", "ssh", "--", h]],
      ["x-terminal-emulator", ["-e", "ssh", "--", h]],
      ["gnome-terminal", ["--", "ssh", "--", h]],
      ["konsole", ["-e", "ssh", "--", h]],
      ["xterm", ["-T", safeTitle, "-e", "ssh", "--", h]],
    ];
    for (const [bin, args] of linuxCands) {
      const resolved = findBin(bin, process.env, platform);
      if (resolved) {
        const child = spawnImpl(resolved, args, { detached: true, stdio: "ignore" });
        if (child && typeof child.on === "function") child.on("error", () => {});
        if (child && typeof child.unref === "function") child.unref();
        return { ok: true, cmd: resolved, args };
      }
    }
    throw new Error("no terminal emulator found on PATH");
  }

  const dir = String(cwd || os.homedir());
  if (platform === "win32") {
    const wt = findBin("wt.exe", process.env, platform);
    const [cmd, args] = wt ? [wt, ["-d", dir]] : ["powershell.exe", ["-NoExit", "-Command", `Set-Location -LiteralPath '${dir.replace(/'/g, "''")}'`]];
    const child = spawnImpl(cmd, args, { detached: true, stdio: "ignore", windowsHide: false });
    if (child && typeof child.on === "function") child.on("error", () => {});
    if (child && typeof child.unref === "function") child.unref();
    return { ok: true, cmd, args };
  }
  if (platform === "darwin") {
    const child = spawnImpl("open", ["-a", "Terminal", dir], { detached: true, stdio: "ignore" });
    if (child && typeof child.on === "function") child.on("error", () => {});
    if (child && typeof child.unref === "function") child.unref();
    return { ok: true, cmd: "open", args: ["-a", "Terminal", dir] };
  }
  const linuxDirCands = [
    ["awdesk", ["terminal", "--cwd", dir]],
    ["foot", ["-D", dir]],
    ["kitty", ["--directory", dir]],
    ["alacritty", ["--working-directory", dir]],
    ["ghostty", [`--working-directory=${dir}`]],
    ["x-terminal-emulator", []],
    ["gnome-terminal", ["--working-directory", dir]],
    ["konsole", ["--workdir", dir]],
    ["xterm", []],
  ];
  for (const [bin, args] of linuxDirCands) {
    const resolved = findBin(bin, process.env, platform);
    if (resolved) {
      const child = spawnImpl(resolved, args, { detached: true, stdio: "ignore", cwd: dir });
      if (child && typeof child.on === "function") child.on("error", () => {});
      if (child && typeof child.unref === "function") child.unref();
      return { ok: true, cmd: resolved, args };
    }
  }
  throw new Error("no terminal emulator found on PATH");
}

async function getTailscaleStatusJson() {
  const winCand = "C:\\Program Files\\Tailscale\\tailscale.exe";
  const attempts = [
    [process.platform === "win32" && fs.existsSync(winCand) ? winCand : "tailscale", ["status", "--json"]],
  ];
  if (process.platform === "win32") {
    attempts.push(["wsl.exe", ["-e", "tailscale", "status", "--json"]]);
  }
  for (const [cmd, args] of attempts) {
    const raw = await execText(cmd, args, 4000);
    if (!raw) continue;
    try {
      const parsed = JSON.parse(raw);
      if (parsed && parsed.BackendState === "Running") {
        return { st: parsed, viaWsl: cmd === "wsl.exe" };
      }
    } catch { /* try next */ }
  }
  return { st: null, viaWsl: false };
}

async function getMeshPeers(force = false) {
  const now = Date.now();
  if (!force && meshCache.data && (now - meshCache.ts) < 12_000) return meshCache.data;
  let selfInfo = { hostname: os.hostname(), ip: "127.0.0.1", os: process.platform, online: false, viaWsl: false };
  const peers = [];
  const { st, viaWsl } = await getTailscaleStatusJson();
  if (st) {
    const me = st.Self || {};
    const meIps = me.TailscaleIPs || [];
    selfInfo = {
      hostname: me.HostName || os.hostname(),
      dns: String(me.DNSName || "").replace(/\.$/, ""),
      ip: meIps[0] || "127.0.0.1",
      os: me.OS || process.platform,
      online: true,
      viaWsl,
    };
    const peerMap = st.Peer || {};
    const rawPeers = Object.values(peerMap).filter((p) => p && Array.isArray(p.TailscaleIPs) && p.TailscaleIPs[0]);
    const probed = await Promise.all(rawPeers.slice(0, 16).map(async (p) => {
      const ip = p.TailscaleIPs[0];
      const checks = await Promise.all([22, 443, 8001, 8310, 9445].map(async (pt) => ((await tcpOpen(ip, pt, 320)) ? pt : 0)));
      const ports = checks.filter(Boolean);
      return {
        hostname: p.HostName || ip,
        dns: String(p.DNSName || "").replace(/\.$/, ""),
        ip,
        os: p.OS || "",
        live: ports.length > 0 || Boolean(p.Online),
        ports,
      };
    }));
    probed.sort((a, b) => Number(b.live) - Number(a.live) || a.hostname.localeCompare(b.hostname));
    peers.push(...probed);
  }
  let disk = { pct: 0, used_h: "?", total_h: "?", free_h: "?" };
  try {
    if (typeof fs.statfsSync === "function") {
      const sfs = fs.statfsSync(os.homedir());
      const total = Number(sfs.blocks) * Number(sfs.bsize);
      const free = Number(sfs.bavail) * Number(sfs.bsize);
      const used = Math.max(0, total - free);
      disk = {
        total, used, free,
        pct: total ? Math.round((used / total) * 1000) / 10 : 0,
        total_h: humanSize(total), used_h: humanSize(used), free_h: humanSize(free),
      };
    }
  } catch { /* ignore */ }
  const inboxDir = path.join(os.homedir(), "Downloads", "StrataInbox");
  let inboxCount = 0;
  try {
    fs.mkdirSync(inboxDir, { recursive: true });
    inboxCount = fs.readdirSync(inboxDir).length;
  } catch { /* ignore */ }
  const data = { self: selfInfo, peers, disk, inbox_dir: inboxDir, inbox_count: inboxCount, ts: now };
  meshCache = { ts: now, data };
  return data;
}

const PAGE_FILE = path.join(__dirname, "files.html");
function electron() {
  return require("electron");
}

let filesWindow = null;
let wired = false;
let accessImpl = null;
let handOffImpl = null;
let wineImpl = null;
let launchRouted = false;

/**
 * main.cjs calls this with true NEXT TO the code that routes `--files` on first
 * launch and in second-instance argv to createFilesWindow(). Until then the
 * Win+E switch refuses to enable (it would hijack Win+E for nothing).
 * @param {boolean} routed
 */
function setFilesLaunchRouted(routed) {
  launchRouted = routed === true;
}

/**
 * Is this IPC from the local Files page? The detached window's exact file:// path of
 * electron/files.html (query/hash ignored), OR the aither://files pane it is opened as
 * in the Aither Browser. http(s), data:, another pane or a missing frame -> false.
 * @param {object} event  IpcMainInvokeEvent
 * @param {string} [page] the expected page path (tests)
 * @returns {boolean}
 */
function senderAllowed(event, page = PAGE_FILE) {
  try {
    const raw = event && event.senderFrame && event.senderFrame.url;
    if (!raw) return false;
    const url = new URL(String(raw));
    // The same page in the browser (dock-in slice 2): aither://files/?root=... .
    if (url.protocol === "aither:") return String(url.hostname).toLowerCase() === "files";
    if (url.protocol !== "file:" || (url.host && url.host !== "localhost")) return false;
    url.search = "";
    url.hash = "";
    const got = path.resolve(fileURLToPath(url.href));
    const want = path.resolve(page);
    return process.platform === "win32" ? got.toLowerCase() === want.toLowerCase() : got === want;
  } catch {
    return false;
  }
}

/** Wrap every handler with senderAllowed; a refused frame gets the fail-soft shape. */
function guardHandlers(handlers, allowed = senderAllowed) {
  const out = {};
  for (const [channel, handler] of Object.entries(handlers)) {
    out[channel] = (event, ...args) => (allowed(event)
      ? handler(event, ...args)
      : { ok: false, reason: "1 caller refused -- only the desk's own Files page may use this", error: "caller refused" });
  }
  return out;
}

/** The Win+E switch, pointed at THIS desk binary (plus the app dir when unpackaged). */
function wine() {
  if (!wineImpl) {
    const { app } = electron();
    wineImpl = require("./files-wine.cjs").createWinE({
      exe: process.execPath, appArgs: app.isPackaged ? [] : [app.getAppPath()],
      routed: () => launchRouted,
    });
  }
  return wineImpl;
}

/** Shell thumbnail (any file type Explorer can thumbnail) as a data URL, or null. */
async function defaultThumbnail(absPath, size) {
  try {
    const { nativeImage } = electron();
    if (typeof nativeImage.createThumbnailFromPath !== "function") return null;
    const img = await nativeImage.createThumbnailFromPath(absPath, { width: size, height: size });
    return img && !img.isEmpty() ? img.toDataURL() : null;
  } catch {
    return null;
  }
}

function access() {
  if (!accessImpl) accessImpl = require("./files-access.cjs").createFilesAccess();
  return accessImpl;
}

/** main.cjs: (text, {path, rootId, rootLabel, agentRead}) => {ok} | Promise. */
function setFilesHandOff(fn) {
  handOffImpl = typeof fn === "function" ? fn : null;
}

async function answer(fn) {
  try {
    return { ok: true, data: await fn() };
  } catch (error) {
    return { ok: false, error: String((error && error.message) || error) };
  }
}

/** Is `child` the same as or below `parent` (both absolute)? */
function withinPath(parent, child) {
  const rel = path.relative(parent, child);
  return rel === "" || (rel.split(path.sep)[0] !== ".." && !path.isAbsolute(rel));
}

/**
 * Resolve a DROPPED absolute path to a Files root + root-relative folder.
 * Inside an existing root: that root and the relative folder. Otherwise the folder is
 * added as a root (the same cast.json write "Add folder" does), so the page can list it.
 * A file resolves to ITS FOLDER with the file named in `select`.
 *
 * @param {string} absPath
 * @param {object} [deps] { files } for tests
 * @returns {{rootId: string, rel: string, select: string|null, root: string, added: boolean}}
 */
function resolvePath(absPath, { files = access() } = {}) {
  const raw = String(absPath == null ? "" : absPath);
  // A share on another machine never becomes a root here: statSync on it blocks the
  // main process on the SMB timeout and can hand the share's host an NTLM challenge.
  if (dockIn.isNetworkPath(raw)) throw new Error(`${raw} is on another machine -- Files opens folders on this PC`);
  if (!raw || !path.isAbsolute(raw)) throw new Error("expected an absolute path");
  const target = path.resolve(raw);
  let stat;
  try {
    stat = fs.statSync(target);
  } catch {
    throw new Error(`${target} is not on this machine`);
  }
  const isDir = stat.isDirectory();
  const folder = isDir ? target : path.dirname(target);
  const select = isDir ? null : path.basename(target);
  const containing = files.roots().roots.find((r) => r && r.exists && withinPath(r.path, folder));
  if (containing) {
    const rel = path.relative(containing.path, folder).split(path.sep).join("/");
    return { rootId: containing.id, rel, select, root: containing.path, added: false };
  }
  const made = files.addRoot(folder);
  return { rootId: made.id, rel: "", select, root: folder, added: made.added === true };
}

function handOffLine(loc) {
  const share = loc.root.agentRead
    ? `agents may read it (desk files_read, root "${loc.root.label}")`
    : `its folder "${loc.root.label}" is NOT shared with agents -- grant it in Files to let them read it`;
  return `📂 The owner handed over ${loc.path} -- ${share}.`;
}

function defaultShell() {
  return electron().shell;
}

async function defaultPickFolder() {
  const { dialog, BrowserWindow } = electron();
  const parent = BrowserWindow.getFocusedWindow() || undefined;
  const picked = await dialog.showOpenDialog(parent, { properties: ["openDirectory"] });
  return picked && !picked.canceled && picked.filePaths && picked.filePaths[0] ? picked.filePaths[0] : null;
}

/**
 * The handler table, pure over injected dependencies so it is testable without Electron.
 * @param {object} deps
 * @param {object} [deps.files]      files-access instance
 * @param {object} [deps.shell]      {openPath(p) -> Promise<string>, showItemInFolder(p)}
 * @param {Function} [deps.handOff]  (text, meta) -> {ok}; default: what main injected
 * @param {Function} [deps.pickFolder] () -> Promise<string|null>
 */
function filesHandlers({
  files = access(), shell = null, handOff = null, pickFolder = defaultPickFolder, ops = null, winE = null,
  thumbnail = defaultThumbnail,
} = {}) {
  const sh = () => shell || defaultShell();
  let opsImpl = ops;
  const op = () => {
    if (!opsImpl) {
      opsImpl = require("./files-ops.cjs").createFilesOps({
        files, trash: (p) => sh().trashItem(p), thumbnail,
      });
    }
    return opsImpl;
  };
  const w = () => winE || wine();
  const list = (v) => (Array.isArray(v) ? v : [v]).map((x) => String(x == null ? "" : x)).filter(Boolean).slice(0, 5000);
  const s = (v) => String(v == null ? "" : v);
  return {
    "desk:files-roots": () => answer(() => files.roots()),
    "desk:files-list": (_e, rootId, rel) => answer(() => files.list(String(rootId || ""), String(rel || ""))),
    "desk:files-open": (_e, rootId, rel) => answer(async () => {
      const loc = files.locate(String(rootId || ""), String(rel || ""));
      const why = await sh().openPath(loc.path);
      if (why) throw new Error(why);
      return { opened: loc.path };
    }),
    "desk:files-reveal": (_e, rootId, rel) => answer(() => {
      const loc = files.locate(String(rootId || ""), String(rel || ""));
      sh().showItemInFolder(loc.path);
      return { revealed: loc.path };
    }),
    "desk:files-hand": (_e, rootId, rel) => answer(async () => {
      const post = handOff || handOffImpl;
      if (!post) throw new Error("the chat is not wired in this build -- nothing was posted");
      const loc = files.locate(String(rootId || ""), String(rel || ""));
      const text = handOffLine(loc);
      const verdict = await post(text, { path: loc.path, rootId: loc.root.id, rootLabel: loc.root.label,
        agentRead: loc.root.agentRead });
      if (verdict && verdict.ok === false) throw new Error(verdict.error || verdict.detail || verdict.reason || "chat refused the post");
      return { posted: text, agentRead: loc.root.agentRead };
    }),
    "desk:files-grant": (_e, rootId, allowed) => answer(() => files.setAgentRead(String(rootId || ""),
      allowed === true)),
    "desk:files-add-root": () => answer(async () => {
      const picked = await pickFolder();
      if (!picked) return { added: false, cancelled: true };
      return files.addRoot(picked);
    }),
    "desk:files-remove-root": (_e, rootId) => answer(() => files.removeRoot(String(rootId || ""))),
    /**
     * A dropped folder/file (dock-in slice 2): aither://files/?root=<path>&select=<name>.
     * Answers {rootId, rel, select}; the page then opens that root at `rel`.
     */
    "desk:files-open-path": (_e, absPath) => answer(() => resolvePath(String(absPath || ""), { files })),
    // ── owner write verbs (files-ops.cjs); each resolves {ok, ...} | {ok:false, reason} ──
    "desk:files-mkdir": (_e, rootId, rel, name) => op().mkdir(s(rootId), s(rel), name ? s(name) : undefined),
    "desk:files-rename": (_e, rootId, rel, name) => op().rename(s(rootId), s(rel), s(name)),
    "desk:files-copy": (_e, srcRoot, rels, dstRoot, dstRel) => op().copy(s(srcRoot), list(rels), s(dstRoot), s(dstRel)),
    "desk:files-move": (_e, srcRoot, rels, dstRoot, dstRel) => op().move(s(srcRoot), list(rels), s(dstRoot), s(dstRel)),
    "desk:files-trash": (_e, rootId, rels) => op().remove(s(rootId), list(rels)),
    "desk:files-import": (_e, paths, dstRoot, dstRel, move) => op().importPaths(list(paths), s(dstRoot), s(dstRel),
      { move: move === true }),
    "desk:files-props": (_e, rootId, rel) => op().properties(s(rootId), s(rel)),
    "desk:files-preview": (_e, rootId, rel) => op().preview(s(rootId), s(rel)),
    "desk:files-thumb": (_e, rootId, rel, size) => op().thumb(s(rootId), s(rel), Number(size) || 96),
    "desk:files-address": (_e, text) => op().resolveAddress(s(text)),
    "desk:files-send": (_e, rootId, rels) => op().sendToAitherium(s(rootId), list(rels)),
    "desk:files-cloud": () => op().cloudList(),
    "desk:files-ask": (_e, rootId, rel, question) => op().ask(s(rootId), s(rel), s(question)),
    "desk:files-wine-status": () => w().status(),
    "desk:files-wine-enable": (_e, consent) => w().enable({ consent: consent === true }),
    "desk:files-wine-restore": () => w().restore(),
    // ── AitherStrata Mesh & OS parity verbs (1:1 awnix-strata-server) ──
    "desk:files-mesh": (_e, force) => answer(() => getMeshPeers(force === true)),
    "desk:files-taildrop-send": (_e, rootId, rel, host) => answer(async () => {
      const targetHost = s(host).trim();
      if (!targetHost) throw new Error("pick a mesh peer first");
      const loc = files.locate(s(rootId), s(rel));
      const { viaWsl } = await getTailscaleStatusJson();
      const winCand = "C:\\Program Files\\Tailscale\\tailscale.exe";
      const cmd = viaWsl ? "wsl.exe" : (fs.existsSync(winCand) ? winCand : "tailscale");
      const args = viaWsl
        ? ["-e", "tailscale", "file", "cp", toWslPath(loc.path), `${targetHost}:`]
        : ["file", "cp", loc.path, `${targetHost}:`];
      await new Promise((resolve, reject) => {
        execFile(cmd, args, { timeout: 45_000, windowsHide: true }, (err, stdout, stderr) => {
          if (err) reject(new Error(String(stderr || stdout || err.message || "tailscale file cp failed").trim().slice(0, 180)));
          else resolve();
        });
      });
      return { msg: `Sent ${path.basename(loc.path)} → ${targetHost} via Taildrop` };
    }),
    "desk:files-taildrop-get": () => answer(async () => {
      const inboxDir = path.join(os.homedir(), "Downloads", "StrataInbox");
      fs.mkdirSync(inboxDir, { recursive: true });
      const { viaWsl } = await getTailscaleStatusJson();
      const winCand = "C:\\Program Files\\Tailscale\\tailscale.exe";
      const cmd = viaWsl ? "wsl.exe" : (fs.existsSync(winCand) ? winCand : "tailscale");
      const args = viaWsl
        ? ["-e", "tailscale", "file", "get", "--conflict=rename", toWslPath(inboxDir)]
        : ["file", "get", "--conflict=rename", inboxDir];
      const msg = await execText(cmd, args, 20_000);
      return { msg: msg || "Strata Inbox up to date", inbox_dir: inboxDir };
    }),
    "desk:files-ssh": (_e, host, label) => answer(() => {
      const h = s(host).trim();
      if (!h) throw new Error("missing host");
      launchTerminal({ sshHost: h, title: `SSH ${s(label || h)}` });
      return { msg: `Opened SSH terminal to ${s(label || h)}` };
    }),
    "desk:files-term": (_e, rootId, rel) => answer(() => {
      const loc = files.locate(s(rootId), s(rel));
      let dir = loc.path;
      try { if (!fs.statSync(dir).isDirectory()) dir = path.dirname(dir); } catch { dir = os.homedir(); }
      launchTerminal({ cwd: dir });
      return { msg: `Opened terminal in ${dir}` };
    }),
    "desk:files-open-external": (_e, url) => answer(() => {
      const u = s(url).trim();
      if (!/^https?:\/\//i.test(u)) throw new Error("invalid url");
      sh().openExternal(u);
      return { opened: u };
    }),
    "desk:files-window-ctrl": (event, action) => answer(() => {
      const { BrowserWindow } = electron();
      const win = BrowserWindow.fromWebContents(event.sender);
      if (!win || win.isDestroyed()) return { ok: false };
      if (action === "minimize") win.minimize();
      else if (action === "maximize") { if (win.isMaximized()) win.unmaximize(); else win.maximize(); }
      else if (action === "close") win.close();
      return { ok: true };
    }),
    // Drag OUT to Explorer / another app: located (confined) paths only.
    "desk:files-drag-out": (event, rootId, rels) => answer(() => {
      const paths = list(rels).map((rel) => op().locateOp(s(rootId), rel));
      if (!paths.length) throw new Error("nothing to drag");
      const { nativeImage } = electron();
      let icon = nativeImage.createFromPath(path.join(__dirname, "..", "build", "icon.png"));
      if (!icon.isEmpty()) icon = icon.resize({ width: 32, height: 32 });
      event.sender.startDrag({ file: paths[0], files: paths, icon });
      // The page compares a later drop against THESE, so a stale drag never moves the wrong files.
      return { dragging: paths.length, paths };
    }),
  };
}

function ensureFilesIpc() {
  if (wired) return;
  wired = true;
  const { ipcMain } = electron();
  for (const [channel, handler] of Object.entries(guardHandlers(filesHandlers()))) ipcMain.handle(channel, handler);
}

function createFilesWindow() {
  ensureFilesIpc();
  const { BrowserWindow } = electron();
  if (filesWindow && !filesWindow.isDestroyed()) {
    filesWindow.show();
    filesWindow.focus();
    return filesWindow;
  }
  filesWindow = new BrowserWindow({
    width: 1280,
    height: 840,
    minWidth: 760,
    minHeight: 500,
    show: false,
    frame: false,
    title: "AitherStrata — Mesh File Manager",
    backgroundColor: "#06080E",
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "files-preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      // The preview pane shows a PDF through Chromium's built-in viewer.
      plugins: true,
    },
  });
  filesWindow.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  filesWindow.webContents.on("will-navigate", (event) => event.preventDefault());
  filesWindow.once("ready-to-show", () => {
    filesWindow.show();
    filesWindow.focus();
  });
  filesWindow.on("closed", () => {
    filesWindow = null;
  });
  void filesWindow.loadFile(path.join(__dirname, "files.html"));
  return filesWindow;
}

function closeFilesWindow() {
  if (filesWindow && !filesWindow.isDestroyed()) filesWindow.close();
}

function isFilesWindowOpen() {
  return Boolean(filesWindow && !filesWindow.isDestroyed());
}

module.exports = {
  ensureFilesIpc, createFilesWindow, closeFilesWindow, isFilesWindowOpen, filesHandlers,
  setFilesHandOff, handOffLine, wine, setFilesLaunchRouted, senderAllowed, guardHandlers, PAGE_FILE,
  resolvePath, withinPath, launchTerminal, isValidSshTarget, findInPath,
};
