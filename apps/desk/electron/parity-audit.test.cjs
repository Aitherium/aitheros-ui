"use strict";

/**
 * parity-audit.test.cjs -- Standalone black-box acceptance & regression suite
 * verifying Windows Desktop (D:\desk & D:\aitheros-ui\desktop\windows) parity
 * with the canonical awnix0 reference spec (SPEC.md §5.2 + Follow-ups).
 *
 * Run: node --test electron/parity-audit.test.cjs
 */

const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const { execFile } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");
const { promisify } = require("node:util");

const execFileAsync = promisify(execFile);

const DESK_ROOT = path.resolve(__dirname, "..");
const ELECTRON_DIR = __dirname;
const IN_REPO_UI_ROOT = path.resolve(DESK_ROOT, "..", "..");
const IN_REPO_UI_WIN_DIR = path.join(IN_REPO_UI_ROOT, "desktop", "windows");
const INSIDE_AITHEROS_UI = fs.existsSync(path.join(IN_REPO_UI_ROOT, "packages", "awkit-shell"));
const UI_WIN_DIR = fs.existsSync(IN_REPO_UI_WIN_DIR)
  ? IN_REPO_UI_WIN_DIR
  : fs.existsSync("/var/mnt/d/aitheros-ui/desktop/windows")
    ? "/var/mnt/d/aitheros-ui/desktop/windows"
    : "D:\\aitheros-ui\\desktop\\windows";

function readElectron(rel) {
  return fs.readFileSync(path.join(ELECTRON_DIR, rel), "utf8");
}

function readDesk(rel) {
  return fs.readFileSync(path.join(DESK_ROOT, rel), "utf8");
}

function extractCommandsFromHtml(html, file) {
  const cmds = new Set();
  for (const m of html.matchAll(/\bcmd\s*:\s*["']([^"']+)["']/g)) {
    cmds.add(m[1].trim());
  }
  for (const m of html.matchAll(/\bdata-(?:cmd|qcmd)=["']([^"']+)["']/g)) {
    cmds.add(m[1].trim());
  }
  if (file === "encasing-shell-right.html") {
    // SPIRITS tuple entries: ["Aither", "Prime Orchestrator", "#6EA8FE", "app.cmdctr"]
    const spiritsBlock = html.match(/const\s+SPIRITS\s*=\s*\[([\s\S]*?)\];/);
    if (spiritsBlock) {
      for (const m of spiritsBlock[1].matchAll(/\[[^\]]*?,\s*["']([a-z0-9._:-]+)["']\s*\]/gi)) {
        cmds.add(m[1].trim());
      }
    }
  }
  return [...cmds].filter((c) => c && !c.startsWith("__"));
}

function makeFakeElectron({ createdWindows = [], createdViews = [], openedExternal = [] } = {}) {
  function makeWebContents() {
    return {
      url: "",
      sent: [],
      isLoading: () => false,
      isDestroyed: () => false,
      once: (ev, fn) => { if (ev === "did-finish-load") setImmediate(fn); },
      on: () => {},
      send: () => { },
      getURL: function () { return this.url; },
      loadURL: function (u) { this.url = u; return Promise.resolve(); },
      setWindowOpenHandler: () => {},
      executeJavaScript: async () => {},
      insertCSS: async () => {},
      close: () => {},
    };
  }
  class FakeWebContentsView {
    constructor(opts = {}) {
      this.opts = opts;
      this.bounds = { x: 0, y: 0, width: 800, height: 600 };
      this.webContents = makeWebContents();
      createdViews.push(this);
    }
    setBounds(b) { this.bounds = b; }
  }
  class FakeBrowserWindow extends EventEmitter {
    constructor(opts = {}) {
      super();
      this.opts = opts;
      this.title = opts.title || "";
      this.visible = opts.show !== false;
      this.destroyed = false;
      this.bounds = { x: opts.x || 0, y: opts.y || 0, width: opts.width || 800, height: opts.height || 600 };
      this.loadedFiles = [];
      this.loadedUrls = [];
      this.childViews = [];
      this.contentView = { addChildView: (v) => { this.childViews.push(v); } };
      this.webContents = {
        url: "",
        sent: [],
        isLoading: () => false,
        isDestroyed: () => this.destroyed,
        once: (ev, fn) => { if (ev === "did-finish-load") setImmediate(fn); },
        on: () => {},
        send: (ch, payload) => { this.webContents.sent.push([ch, payload]); },
        getURL: () => this.webContents.url,
        setWindowOpenHandler: () => {},
        executeJavaScript: async () => {},
      };
      createdWindows.push(this);
    }
    setAlwaysOnTop() {}
    setBounds(b) { this.bounds = b; }
    getBounds() { return { ...this.bounds }; }
    getContentBounds() { return { ...this.bounds }; }
    getNativeWindowHandle() { return Buffer.alloc(8); }
    setTitle(t) { this.title = t; }
    isMinimized() { return false; }
    restore() {}
    loadFile(p, q) { this.loadedFiles.push({ p, q }); this.webContents.url = `file://${p}`; }
    loadURL(u) { this.loadedUrls.push(u); this.webContents.url = u; return Promise.resolve(); }
    isDestroyed() { return this.destroyed; }
    isVisible() { return this.visible; }
    show() { this.visible = true; }
    hide() { this.visible = false; }
    focus() {}
    close() { this.destroyed = true; this.emit("closed"); }
  }
  const fakeDisplay = {
    bounds: { x: 0, y: 0, width: 2194, height: 1234 },
    workArea: { x: 0, y: 55, width: 2194, height: 1125 },
    scaleFactor: 1.75,
  };
  return {
    BrowserWindow: FakeBrowserWindow,
    WebContentsView: FakeWebContentsView,
    ipcMain: { on() {}, handle() {} },
    screen: {
      getCursorScreenPoint: () => ({ x: 1097, y: 617 }),
      getPrimaryDisplay: () => fakeDisplay,
      getDisplayMatching: () => fakeDisplay,
      getDisplayNearestPoint: () => fakeDisplay,
    },
    shell: {
      openExternal: (u) => { openedExternal.push(u); },
      openPath: async () => "",
    },
    app: { getPath: () => os.tmpdir() },
  };
}

// ── 1. Hotbar, Manifest & Dual-Router Completeness ───────────────────────────

test("hotbar manifest and applyManifest keep SMART 2/2 F4=AitherOne and F10=Dreams intact", () => {
  const manifest = JSON.parse(readDesk("vendor/hotbar-manifest.json"));
  const apps2 = manifest?.layers?.apps_2;
  assert.ok(Array.isArray(apps2) && apps2.length >= 10, "apps_2 must have >= 10 slots");
  assert.equal(apps2[3]?.id, "slot_aitherone", "apps_2[3] must be slot_aitherone");
  assert.equal(apps2[3]?.label, "AitherOne", "apps_2[3] label must be AitherOne");
  assert.equal(apps2[9]?.id, "slot_dreams", "apps_2[9] must be slot_dreams");
  assert.equal(apps2[9]?.label, "Dreams", "apps_2[9] label must be Dreams");

  const hotbarHtml = readElectron("encasing-shell-hotbar.html");
  // Ensure applyManifest does not blindly overwrite by index or canonical slots match manifest
  assert.match(hotbarHtml, /lb:\s*["']AitherOne["'],\s*cmd:\s*["']app\.aitherone["']/);
  assert.match(hotbarHtml, /lb:\s*["']Dreams["'],\s*cmd:\s*["']app\.dreams["']/);
});

test("zero talk.toggle remains across hotbar, left rail, right drawer, and radial constellation", () => {
  for (const htmlFile of [
    "encasing-shell-hotbar.html",
    "encasing-shell-left.html",
    "encasing-shell-right.html",
    "radial-constellation.html",
  ]) {
    const src = readElectron(htmlFile);
    assert.equal(
      src.includes("talk.toggle"),
      false,
      `${htmlFile} must not contain stale dead command talk.toggle`,
    );
  }
});

test("hotbar FlameGraph routes to app.flamegraph (:9446/brain#flame), C+A+S+2 -> app.pillars, zero /embed/chat popups, dynamic CATEGORIES", () => {
  const hotbarHtml = readElectron("encasing-shell-hotbar.html");
  const mainSrc = readElectron("main.cjs");
  const shellSrc = readElectron("encasing-shell.cjs");

  // FlameGraph in SKL·CODE 2/3 must use app.flamegraph
  assert.match(hotbarHtml, /lb:\s*["']FlameGraph["'],\s*cmd:\s*["']app\.flamegraph["']/);
  // WarmKV / Compact wired to brain.warm_kv / brain.compact
  assert.match(hotbarHtml, /lb:\s*["']WarmKV["'],\s*cmd:\s*["']brain\.warm_kv["']/);
  assert.match(hotbarHtml, /lb:\s*["']Compact["'],\s*cmd:\s*["']brain\.compact["']/);

  // Dynamic bank lookup in CATEGORIES / onHotbarLayer instead of hardcoded magic numbers
  assert.match(hotbarHtml, /ROWS\.findIndex\(/, "hotbar must resolve bank indices dynamically via ROWS.findIndex");

  // C+A+S+2 in main.cjs -> app.pillars
  assert.match(
    mainSrc,
    /["']CommandOrControl\+Alt\+Shift\+2["'][\s\S]{0,120}["']app\.pillars["']/,
    "CommandOrControl+Alt+Shift+2 must dispatch app.pillars",
  );

  // Zero /embed/chat popup URLs in encasing-shell.cjs
  assert.equal(
    shellSrc.includes("/embed/chat"),
    false,
    "encasing-shell.cjs must not spawn /embed/chat popups",
  );

  // encasing-shell.cjs handles app.flamegraph -> /brain#flame
  assert.match(shellSrc, /app\.flamegraph/);
  assert.match(shellSrc, /\/brain#flame/);
});

test("100% of button commands across hotbar, left rail, right drawer, and radial resolve in encasing-shell.cjs AND main.cjs", () => {
  const shellSrc = readElectron("encasing-shell.cjs");
  const mainSrc = readElectron("main.cjs");
  const { SPIRIT_URLS } = require("./encasing-shell.cjs");
  const registry = require("./command-registry.cjs");

  const htmlFiles = [
    "encasing-shell-hotbar.html",
    "encasing-shell-left.html",
    "encasing-shell-right.html",
    "radial-constellation.html",
  ];
  const allCmds = new Set();
  for (const f of htmlFiles) {
    for (const c of extractCommandsFromHtml(readElectron(f), f)) {
      allCmds.add(c);
    }
  }
  assert.ok(allCmds.size >= 40, `expected >= 40 unique UI commands, found ${allCmds.size}`);

  // Extract explicit cmd === "..." checks from encasing-shell.cjs dispatchAction
  const shellExplicit = new Set();
  for (const m of shellSrc.matchAll(/cmd\s*===\s*["']([^"']+)["']/g)) shellExplicit.add(m[1]);
  for (const k of Object.keys(SPIRIT_URLS || {})) shellExplicit.add(k);

  // Extract explicit case "..." checks from main.cjs runCommand
  const mainCases = new Set();
  for (const m of mainSrc.matchAll(/case\s+["']([^"']+)["']\s*:/g)) mainCases.add(m[1]);

  // Verify main.cjs runCommand delegates app.*, flamegraph, chat.open, files.open, settings.open, inbox.open, etc. to encasingShell.dispatchAction
  const hasEncasingDelegation = /encasingShell[\s\S]{0,200}dispatchAction/.test(mainSrc);
  assert.ok(hasEncasingDelegation, "main.cjs must delegate shell/app commands to encasingShell.dispatchAction");

  const isDataDrivenRegistryCmd = (cmd) => {
    const rec = registry.byId(cmd);
    return Boolean(rec && (rec.orb || rec.osApp || rec.layout || rec.browser || rec.assist));
  };

  const missingInShell = [];
  const missingInMain = [];

  for (const cmd of allCmds) {
    const handledByMain =
      mainCases.has(cmd) ||
      isDataDrivenRegistryCmd(cmd) ||
      (hasEncasingDelegation && (
        ["chat.open", "inbox.open", "settings.open", "files.open", "strata.open", "terminal.open", "browser.open", "note.new", "board.new", "voice.talk"].includes(cmd) ||
        ["app.", "brain.", "spirit.", "shell.", "input.", "radial.", "rolodex.", "launcher.", "stratagem.", "power.", "media.", "expedition.", "agent.", "read.", "fusion."].some((p) => cmd.startsWith(p))
      ));
    if (!handledByMain) missingInMain.push(cmd);

    const handledByShell =
      shellExplicit.has(cmd) ||
      cmd.startsWith("input.key.") ||
      cmd.startsWith("input.layer.") ||
      cmd.startsWith("launcher.open:") ||
      cmd.startsWith("wol.wake:") ||
      cmd.startsWith("fusion.preset:") ||
      mainCases.has(cmd) ||
      isDataDrivenRegistryCmd(cmd); // encasing-shell falls back to runCommand(cmd)
    if (!handledByShell) missingInShell.push(cmd);
  }

  assert.deepEqual(missingInShell, [], `Commands unresolved in encasing-shell.cjs: ${missingInShell.join(", ")}`);
  assert.deepEqual(missingInMain, [], `Commands unresolved in main.cjs: ${missingInMain.join(", ")}`);
});

test("encasing-shell-right.html fixes Spirits tab targets and supports chat/messenger tab aliases", () => {
  const rightHtml = readElectron("encasing-shell-right.html");
  assert.match(rightHtml, /["']Aither["'][\s\S]{0,80}["']app\.cmdctr["']/);
  assert.match(rightHtml, /["']Lyra["'][\s\S]{0,80}["']spirit\.lyra["']/);
  assert.match(rightHtml, /["']Saga["'][\s\S]{0,80}["']spirit\.saga["']/);
  assert.match(rightHtml, /["']Demiurge["'][\s\S]{0,80}["']spirit\.demiurge["']/);
  assert.match(rightHtml, /chat|messenger/i, "right drawer must map chat/messenger tab aliases to connect");
});

test("createEncasingShell dispatchAction routes app.flamegraph, app.fusion, chat.open, and app.messenger cleanly", async () => {
  const created = [];
  const createdViews = [];
  const openedExternal = [];
  const fakeElectron = makeFakeElectron({ createdWindows: created, createdViews, openedExternal });
  const runCalls = [];
  const tmpState = path.join(os.tmpdir(), `parity-shell-${process.pid}-${Date.now()}.json`);
  let sh = null;
  try {
    const { createEncasingShell } = require("./encasing-shell.cjs");
    const { createWinAppBar } = require("./win-appbar.cjs");
    const launcherCalls = [];
    sh = createEncasingShell({
      electron: fakeElectron,
      winAppBar: createWinAppBar({ platform: "linux" }),
      statePath: tmpState,
      runCommand: (c) => runCalls.push(c),
      loadLauncher: (name) => ({
        ensureMissionControlUrl: async ({ route, fallbackUrl } = {}) => {
          launcherCalls.push({ name, route, fallbackUrl });
          return `http://127.0.0.1:9446${route || "/"}`;
        },
      }),
    });

    sh.dispatchAction("app.fusion");
    sh.dispatchAction("chat.open");
    sh.dispatchAction("app.flamegraph");
    await new Promise((r) => setTimeout(r, 80));

    const urls = [
      ...created.flatMap((w) => w.loadedUrls),
      ...createdViews.map((v) => v.webContents.url).filter(Boolean),
      ...openedExternal,
    ];
    assert.ok(urls.some((u) => /127\.0\.0\.1:\d+\/fusion/.test(u)), `expected local fusion window URL, got ${JSON.stringify(urls)}`);
    assert.ok(urls.some((u) => /127\.0\.0\.1:\d+\/brain#flame/.test(u)), `expected local flamegraph URL, got ${JSON.stringify(urls)}`);
    assert.equal(urls.some((u) => /app\.aitherium\.com/.test(u)), false, `must never fall back to remote app.aitherium.com: ${JSON.stringify(urls)}`);
    assert.equal(urls.some((u) => /\/embed\/chat/.test(u)), false, "chat.open must never open /embed/chat");
    assert.ok(launcherCalls.some((c) => c.name === "mission-control-desktop.cjs" && c.route === "/fusion"));
  } finally {
    try { await sh?.shutdown?.(); } catch { /* ignore */ }
    try { fs.unlinkSync(tmpState); } catch { /* ignore */ }
  }
});

// ── 2. STT & Drop Hotfix Regression Tests ────────────────────────────────────

test("voice-client.cjs postBase64Stt keeps timeout >= 50000ms and transcribeHostFile treats '' silence as terminal", async () => {
  const vc = require("./voice-client.cjs");
  const vcSrc = readElectron("voice-client.cjs");
  assert.ok(
    Number(vc.DEFAULT_BASE64_STT_TIMEOUT_MS) >= 50000,
    `DEFAULT_BASE64_STT_TIMEOUT_MS must be >= 50000ms, got ${vc.DEFAULT_BASE64_STT_TIMEOUT_MS}`,
  );
  assert.match(
    vcSrc,
    /function\s+postBase64Stt[\s\S]*?(?:DEFAULT_BASE64_STT_TIMEOUT_MS|timeout:\s*(?:5\d{4}|[6-9]\d{4}|\d{6,}))/,
    "postBase64Stt must use DEFAULT_BASE64_STT_TIMEOUT_MS or >= 50000ms timeout",
  );

  // Black-box test against a real ephemeral HTTP server returning empty silence ""
  const srv = http.createServer((req, res) => {
    req.resume();
    req.on("end", () => {
      res.writeHead(200, { "Content-Type": "application/json", Connection: "close" });
      res.end(JSON.stringify({ text: "" }));
    });
  });
  await new Promise((resolve) => srv.listen(0, "127.0.0.1", resolve));
  const port = srv.address().port;
  const tmpWav = path.join(os.tmpdir(), `parity-silence-${process.pid}-${Date.now()}.wav`);
  fs.writeFileSync(tmpWav, Buffer.alloc(4096, 0));
  try {
    const { stdout } = await execFileAsync(
      process.execPath,
      [
        "-e",
        `const vc = require(${JSON.stringify(path.join(ELECTRON_DIR, "voice-client.cjs"))});` +
        `vc.transcribeHostFile(${JSON.stringify(tmpWav)}).then((r) => { console.log(JSON.stringify({ r })); process.exit(0); });`,
      ],
      {
        env: {
          ...process.env,
          AWDESK_AWNIX_STT_URL: `http://127.0.0.1:${port}/v1/audio/transcriptions`,
          AWDESK_STT_SHIM_URL: `http://127.0.0.1:1/unreachable`,
          AWDESK_LOCAL_VOICE_STT_URL: `https://127.0.0.1:1/unreachable`,
        },
        encoding: "utf8",
        timeout: 5000,
      },
    );
    const parsed = JSON.parse(stdout.trim());
    assert.strictEqual(parsed.r, "", "empty silence '' must return '' (not null)");
  } finally {
    srv.close();
    try { fs.unlinkSync(tmpWav); } catch { /* ignore */ }
  }
});

test("main.cjs desk:voice-transcribe preserves shimText !== null, hostSttFailed retry, and Errno 2 timeout mapping", () => {
  const mainSrc = readElectron("main.cjs");
  const idx = mainSrc.indexOf('"desk:voice-transcribe"');
  assert.ok(idx >= 0, "main.cjs must register desk:voice-transcribe IPC handler");
  const nextHandle = mainSrc.indexOf("ipcMain.handle(", idx + 30);
  const endIdx = nextHandle > idx ? Math.min(nextHandle, idx + 12000) : idx + 9000;
  const block = mainSrc.slice(idx, endIdx);

  assert.match(block, /if\s*\(\s*shimText\s*!==\s*null\s*\)/, "desk:voice-transcribe must check shimText !== null (allowing '' silence)");
  assert.match(block, /hostSttFailed/, "desk:voice-transcribe must retain single hostSttFailed retry");
  assert.match(block, /\/app\/AitherOS\/Library/, "desk:voice-transcribe must detect container-path Errno 2 errors");
  assert.match(block, /local speech recognizer timed out \(https:\/\/127\.0\.0\.1:8084\)/);
});

test("drop-router.cjs tries transcribeHostFile(hostPath) ahead of MCP transcribe_audio and passes frameHost on video drops", async () => {
  const dropSrc = readElectron("drop-router.cjs");
  assert.match(dropSrc, /async\s+function\s+transcribeAudio\s*\(\s*containerPath\s*,\s*call\s*,\s*hostPath\s*=\s*null/);
  assert.match(dropSrc, /transcribeHost\s*\(\s*hostPath\s*\)|transcribeHostFile\s*\(\s*hostPath\s*\)/);
  assert.match(dropSrc, /imageDataUrl\s*\(/, "analyzeImageLocalBonsai must downscale via imageDataUrl(..., 1024)");

  // Behavioral check 1: video routeDrop passes frameHost to analyzeImageLocalBonsai / analyzeImage
  const dr = require("./drop-router.cjs");
  const vidDir = fs.mkdtempSync(path.join(os.tmpdir(), "parity-vid-"));
  const vidFile = path.join(vidDir, "clip.mp4");
  const libDir = fs.mkdtempSync(path.join(os.tmpdir(), "parity-lib-"));
  fs.writeFileSync(vidFile, Buffer.alloc(128));
  let seenHostFrame = null;
  try {
    const verdict = await dr.routeDrop(
      { filePath: vidFile, mime: "video/mp4" },
      {
        libraryHost: libDir,
        deskSettings: () => ({ vision: { enabled: true } }),
        ffmpeg: (args) => {
          const outFrame = args[args.length - 1];
          fs.writeFileSync(outFrame, Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg==", "base64"));
        },
        analyzeImageLocalBonsai: async (hostPath) => {
          seenHostFrame = hostPath;
          return "A frame seen via hostPath.";
        },
        call: async () => { throw new Error("MCP should not be needed when local bonsai answers"); },
      },
    );
    assert.equal(verdict.ok, true, verdict.reason);
    assert.ok(seenHostFrame && /frame-.*\.png$/.test(seenHostFrame), `expected frameHost passed to analyzeImageLocalBonsai, got ${seenHostFrame}`);
  } finally {
    fs.rmSync(vidDir, { recursive: true, force: true });
    fs.rmSync(libDir, { recursive: true, force: true });
  }

  // Behavioral check 2: transcribeAudio uses host STT before MCP when call === callTool
  const srv = http.createServer((req, res) => {
    req.resume();
    req.on("end", () => {
      res.writeHead(200, { "Content-Type": "application/json", Connection: "close" });
      res.end(JSON.stringify({ text: "host local transcript" }));
    });
  });
  await new Promise((resolve) => srv.listen(0, "127.0.0.1", resolve));
  const port = srv.address().port;
  const tmpWav = path.join(os.tmpdir(), `parity-drop-audio-${process.pid}-${Date.now()}.wav`);
  fs.writeFileSync(tmpWav, Buffer.alloc(4096, 1));
  try {
    const { stdout } = await execFileAsync(
      process.execPath,
      [
        "-e",
        `const dr = require(${JSON.stringify(path.join(ELECTRON_DIR, "drop-router.cjs"))});` +
        `const gm = require(${JSON.stringify(path.join(ELECTRON_DIR, "gateway-mcp.cjs"))});` +
        `dr.transcribeAudio("/app/AitherOS/Library/tmp/missing.wav", gm.callTool, ${JSON.stringify(tmpWav)})` +
        `.then((t) => { console.log(JSON.stringify({ t })); process.exit(0); });`,
      ],
      {
        env: {
          ...process.env,
          AWDESK_AWNIX_STT_URL: `http://127.0.0.1:${port}/v1/audio/transcriptions`,
        },
        encoding: "utf8",
        timeout: 5000,
      },
    );
    const parsed = JSON.parse(stdout.trim());
    assert.equal(parsed.t, "host local transcript");
  } finally {
    srv.close();
    try { fs.unlinkSync(tmpWav); } catch { /* ignore */ }
  }
});

// ── 3. Vision, Chatterbox & Singular Fairy Contracts ─────────────────────────

test("orb-vision.cjs exposes askViaLocalBonsai (:8098 bonsai2.5-27b-5090), bounded imageDataUrl, and drops bonsai-4b-5090 default", async () => {
  const vision = require("./orb-vision.cjs");
  assert.equal(typeof vision.askViaLocalBonsai, "function", "orb-vision must export askViaLocalBonsai");
  assert.equal(typeof vision.imageDataUrl, "function", "orb-vision must export imageDataUrl");

  const models = vision.visionModels();
  assert.ok(!models.includes("bonsai-4b-5090"), "visionModels() must not default to unavailable bonsai-4b-5090");
  assert.ok(models.includes("bonsai2.5-27b-5090"), "visionModels() must include bonsai2.5-27b-5090");

  const tmpImg = path.join(os.tmpdir(), `parity-vis-${process.pid}-${Date.now()}.png`);
  fs.writeFileSync(
    tmpImg,
    Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg==", "base64"),
  );
  try {
    let seenUrl = "";
    let seenBody = null;
    const res = await vision.askViaLocalBonsai(tmpImg, "what is visible?", {
      postJson: async (url, payload) => {
        seenUrl = url;
        seenBody = payload;
        return {
          status: 200,
          body: JSON.stringify({ model: "bonsai2.5-27b-5090", choices: [{ message: { content: "A tiny pixel." } }] }),
        };
      },
    });
    assert.equal(res.ok, true);
    assert.equal(res.text, "A tiny pixel.");
    assert.match(seenUrl, /127\.0\.0\.1:8098\/v1\/chat\/completions/);
    assert.equal(seenBody.model, "bonsai2.5-27b-5090");
    const imgPart = seenBody.messages[0].content.find((c) => c.type === "image_url");
    assert.ok(imgPart?.image_url?.url?.startsWith("data:image/"), "payload must carry bounded data:image base64");
  } finally {
    try { fs.unlinkSync(tmpImg); } catch { /* ignore */ }
  }
});

test("voice-synth.cjs targets https://127.0.0.1:8084/voice/synthesize (chatterbox:aither, >=35s) + :8768 fallback, and voice-bridge defaults chatterbox:aither", async () => {
  const synthPath = path.join(ELECTRON_DIR, "voice-synth.cjs");
  assert.ok(fs.existsSync(synthPath), "electron/voice-synth.cjs must exist");
  const vs = require("./voice-synth.cjs");
  assert.equal(vs.DEFAULT_VOICE, "chatterbox:aither", "voice-synth DEFAULT_VOICE must be chatterbox:aither");
  assert.equal(vs.DEFAULT_PRIMARY_TTS_URL, "https://127.0.0.1:8084/voice/synthesize");
  assert.equal(vs.DEFAULT_SECONDARY_TTS_URL, "http://127.0.0.1:8768/v1/speech/synthesize");
  assert.ok(
    Number(vs.MIN_PRIMARY_TIMEOUT_MS) >= 35000,
    `MIN_PRIMARY_TIMEOUT_MS must be >= 35000ms for cold CUDA load, got ${vs.MIN_PRIMARY_TIMEOUT_MS}`,
  );
  // Shell Reconciliation Phase 1 retired the duplicate electron/unified/ fork onto main.cjs + voice-synth.cjs.
  assert.equal(fs.existsSync(path.join(ELECTRON_DIR, "unified", "unified-main.cjs")), false);
});

test("singular fairy defaults (swarm:false, cluster:false) and no corner snap-back in orb-window.cjs swarmDrag", () => {
  const mainSrc = readElectron("main.cjs");
  const orbSrc = readElectron("orb-window.cjs");

  // applyDisplayMode should not force swarm: true when mode !== "swarm"
  const applyIdx = mainSrc.indexOf("function applyDisplayMode");
  assert.ok(applyIdx >= 0, "main.cjs must define applyDisplayMode");
  const applyBlock = mainSrc.slice(applyIdx, applyIdx + 2600);
  assert.equal(
    /summonFairies\(\s*\{[^}]*swarm\s*:\s*true/.test(applyBlock),
    false,
    "applyDisplayMode must not force swarm:true outside swarm mode",
  );

  // orb-window.cjs swarmDrag end phase must NOT auto-snap to window corner
  const dragIdx = orbSrc.indexOf("function swarmDrag");
  assert.ok(dragIdx >= 0, "orb-window.cjs must define swarmDrag");
  const dragBlock = orbSrc.slice(dragIdx, dragIdx + 2400);
  assert.equal(
    /snapPinToWindow\s*\(/.test(dragBlock),
    false,
    "orb-window.cjs swarmDrag must not call snapPinToWindow(agent, p) on drop",
  );
});

test("encasing-shell-bubble.html includes 36x36 Aither portrait, scrollable context, and Copy/Chat/Fix/Open Thread/Snooze 15m controls", () => {
  const bubbleHtml = readElectron("encasing-shell-bubble.html");
  assert.match(bubbleHtml, /36px/, "bubble must include 36x36 Aither portrait sizing");
  assert.match(bubbleHtml, /overflow-y:\s*auto/, "bubble must support scrollable context");
  for (const label of ["Copy", "Chat", "Fix", "Open Thread", "Snooze 15m"]) {
    assert.ok(bubbleHtml.includes(label), `encasing-shell-bubble.html missing control: ${label}`);
  }
});

// ── 4. TopBar, WinStrip, Telemetry Cache & Gestures Contracts ────────────────

test("TopBar, WinStrip, shell-telemetry.cjs, and 8-way M5 DeskMouseHook contracts are present", () => {
  const topbar = readElectron("encasing-shell-topbar.html");
  assert.match(topbar, /record|recording/i, "TopBar must include recording indicator/pill");
  assert.match(topbar, /User Hub|userHub|user-btn/i, "TopBar must include User Hub button");

  const winstrip = readElectron("encasing-shell-winstrip.html");
  for (const ctrl of ["compact", "min", "max", "close"]) {
    assert.match(winstrip, new RegExp(ctrl, "i"), `WinStrip must include ${ctrl} window control`);
  }

  const telemetryPath = path.join(ELECTRON_DIR, "shell-telemetry.cjs");
  assert.ok(fs.existsSync(telemetryPath), "electron/shell-telemetry.cjs must exist");

  const hookCs = readDesk("native/windows/DeskMouseHook.cs");
  const mainSrc = readElectron("main.cjs");
  assert.ok(hookCs.includes("Classify8WayDir"), "DeskMouseHook.cs must define Classify8WayDir");
  for (const dir of ['"dl"', '"dr"', '"ul"', '"ur"']) {
    assert.ok(hookCs.includes(dir), `DeskMouseHook.cs Classify8WayDir missing sector ${dir}`);
  }
  assert.ok(hookCs.includes("3f_wheel"), "DeskMouseHook.cs must emit 3f_wheel");
  for (const sector of ["4f_dl", "4f_dr", "4f_ul", "4f_ur"]) {
    assert.ok(mainSrc.includes(`"${sector}"`), `main.cjs onHandGesture missing ${sector} handler`);
  }
});

// ── 5. Repo Sync Contract (D:\aitheros-ui\desktop\windows <-> D:\desk\electron)

test("all 13 canonical Windows shell files are byte-identical between apps/desk/electron and desktop/windows", (t) => {
  if (!fs.existsSync(UI_WIN_DIR)) {
    if (INSIDE_AITHEROS_UI) {
      assert.fail(`desktop/windows missing inside aitheros-ui at ${UI_WIN_DIR}`);
    }
    t.skip(`sibling aitheros-ui repo not present at ${UI_WIN_DIR} (CI standalone checkout)`);
    return;
  }
  const canonicalShared = [
    "encasing-shell-hotbar.html",
    "encasing-shell-left.html",
    "encasing-shell-topbar.html",
    "encasing-shell-launcher.html",
    "encasing-shell-mission-control.html",
    "encasing-shell-mesh.html",
    "encasing-shell-winfx.html",
    "gargbot-shell.html",
    "window-fx-win.cjs",
    "encasing-shell-winstrip.html",
    "encasing-shell-right.html",
    "encasing-shell-bubble.html",
    "radial-constellation.html",
  ];
  const diffs = [];
  for (const name of canonicalShared) {
    const deskPath = path.join(ELECTRON_DIR, name);
    const uiPath = path.join(UI_WIN_DIR, name);
    if (!fs.existsSync(deskPath)) { diffs.push(`${name}: missing in D:\\desk\\electron`); continue; }
    if (!fs.existsSync(uiPath)) { diffs.push(`${name}: missing in D:\\aitheros-ui\\desktop\\windows`); continue; }
    const a = fs.readFileSync(deskPath);
    const b = fs.readFileSync(uiPath);
    const aNorm = a.toString("utf8").replace(/\r\n/g, "\n");
    const bNorm = b.toString("utf8").replace(/\r\n/g, "\n");
    if (!a.equals(b) && aNorm !== bNorm) diffs.push(`${name}: byte mismatch (desk=${a.length}B vs ui=${b.length}B)`);
  }
  assert.deepEqual(diffs, [], `Repo sync drift detected:\n${diffs.join("\n")}`);
});
