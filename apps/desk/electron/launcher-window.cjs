"use strict";

/**
 * launcher-window.cjs -- the ONE Alt+Space key (owner 2026-11-02: "SHOULD ALT+SPACE
 * JUST BE THE MAIN HOT KEY FOR EVERYTHING AWDESK? ... PRESS AND HOLD TO BRING UP A
 * RADIAL MENU ... KIND OF LIKE ALFRED ON MAC?").
 *
 * The key already belongs to the "search.universal" row. This module changes what a
 * PRESS does, without a keyboard hook:
 *
 *   press            show this window AT ONCE (show + focus) so its renderer can see
 *                    the key coming up; a 280 ms timer arms the radial.
 *   release < 280 ms the renderer reports keyup -> the launcher stays (a TAP).
 *   release >= 280 ms the radial (quick-menu.cjs) took the window at 280 ms and its
 *                    renderer reports keyup -> the slice under the pointer runs.
 *   focus refused    Windows' foreground lock can deny focus; without focus nobody
 *                    can report keyup, so the press degrades to a TAP launcher.
 *   auto-repeat      the OS repeats a held key; pressDecision() swallows it.
 *
 * The launcher is one box with one input, grouped results capped at five with a
 * real "+N more", and three prefixes:
 *
 *   (verbs)  a first word the desk owns: draw, gif, pin, youtube, board (desk-verbs.cjs)
 *            and the Aither Browser's -- a bare address, go, search, private, history,
 *            bookmark, tab, find, extension (browser-verbs.cjs).
 *   (plain)  universal search: AitherOS apps, the PC's own apps, desk actions, files,
 *            screenshots, clipboard, agents/tools/skills, and the web (search-client.cjs's
 *            awfind path, registered as one more provider -- never a parallel indexer).
 *            The last row is always "Ask Aither: <what you typed>".
 *   (scope)  a first word that narrows the box: app, file, agent, tool, skill, mem
 *            (memory / context / knowledge), web, action (launcher-core.cjs parseScope).
 *   (down)   a source that did not answer is a ROW with its reason and remedy
 *            ("Not answering"), never a silently empty group.
 *   >        an awsh / `adk desk ...` command line, spawned without a shell.
 *   ?        Ask Aither down the desk's existing /command path (or orb.ask when a
 *            parallel lane lands it).
 *   @        the Spirit when this build has a spirit command; an honest "not in this
 *            build" line when it does not.
 *
 * Pure timing/selection/ranking lives in launcher-core.cjs and is tested there; this
 * file owns the window, the state machine and the IPC.
 */

const path = require("node:path");
const fs = require("node:fs");
const os = require("node:os");
const { spawn } = require("node:child_process");
const core = require("./launcher-core.cjs");

/** Alfred-sized, upper third of the cursor's display. */
const SIZE = Object.freeze({ width: 760, height: 480 });

/** A held key's first repeat can land before the focus check; give focus this long. */
const FOCUS_CHECK_MS = 90;

/** How often the physical key state is read while a press is pending. */
const KEYS_POLL_MS = 20;
/** A stuck key-state read is abandoned for the old focus path after this long. */
const KEYS_MAX_MS = 8_000;

/** After a focus-locked press, ignore auto-repeats this long (else it closes itself). */
const LOCKED_IGNORE_MS = 1_000;

/** How long a spawned command may take before it is killed and its output shown. */
const COMMAND_TIMEOUT_MS = 30_000;
const OUTPUT_CAP = 200_000;

let wired = false;
// NOTE: the window is PER LAUNCHER (declared inside createLauncher). A module-level
// one made any second instance adopt the first one's window -- invisible in the app
// (one launcher) but it wedged tests and would wedge a second launcher.

function message(error) {
  return String((error && error.message) || error || "no reason").slice(0, 200);
}

/** A PATH entry list, without empties. */
function pathDirs() {
  return String(process.env.PATH || "").split(path.delimiter).filter(Boolean);
}

/** The first regular file matching `names` on PATH, or null. */
function findOnPath(names) {
  for (const dir of pathDirs()) {
    for (const name of names) {
      const full = path.join(dir, name);
      try { if (fs.statSync(full).isFile()) return full; } catch { /* not here */ }
    }
  }
  return null;
}

/** adk ships as adk.exe (a Python console script); a .cmd shim cannot be spawned without a shell. */
function resolveAdk() {
  return process.platform === "win32" ? findOnPath(["adk.exe", "adk"]) : findOnPath(["adk"]);
}

/**
 * awsh is an npm package whose bin shim is a .cmd — CreateProcess cannot run it
 * without a shell, which this module never uses. Resolve the JS entry instead and run
 * it with the system node.exe; that keeps `shell: false`. Never Electron-as-node:
 * the packaged Desk disables the RunAsNode fuse (electron-fuses.test.cjs), so that
 * route would work in dev and silently fail in the installed app.
 */
function resolveAwsh() {
  const rel = path.join("node_modules", "@aitherium", "awsh", "dist", "main.js");
  const candidates = [];
  if (process.env.APPDATA) candidates.push(path.join(process.env.APPDATA, "npm", rel));
  for (const dir of pathDirs()) candidates.push(path.join(dir, rel));
  for (const candidate of candidates) {
    try { if (fs.statSync(candidate).isFile()) return candidate; } catch { /* not here */ }
  }
  return null;
}

function homeDir() {
  try { return os.homedir(); } catch { return process.cwd(); }
}

/**
 * Run an allowed command line. No shell, no window, output captured.
 * Returns {ok:true, output, code, timedOut} — the panel is the surface — or
 * {ok:false, error} in the desk's "<count> <thing> — <remedy>" shape.
 */
function execPlan(plan) {
  return new Promise((resolve) => {
    let child;
    const argv = plan.argv;
    try {
      if (plan.exe === "awsh") {
        const script = resolveAwsh();
        if (!script) {
          resolve({ ok: false, error: "1 awsh command unavailable — awsh is not installed in this PATH (npm i -g @aitherium/awsh)" });
          return;
        }
        const node = process.platform === "win32" ? findOnPath(["node.exe"]) : findOnPath(["node"]);
        if (!node) {
          resolve({ ok: false, error: "1 awsh command unavailable — node is not on this PATH (install Node.js)" });
          return;
        }
        child = spawn(node, [script, ...argv.slice(1)], { windowsHide: true, shell: false, cwd: homeDir() });
      } else {
        const exe = resolveAdk();
        if (!exe) {
          resolve({ ok: false, error: "1 adk command unavailable — adk.exe is not on this PATH (pip install -e the adk tree)" });
          return;
        }
        child = spawn(exe, argv.slice(1), { windowsHide: true, shell: false, cwd: homeDir() });
      }
    } catch (error) {
      resolve({ ok: false, error: `1 command did not start — ${message(error)}` });
      return;
    }
    let output = "";
    let timedOut = false;
    const collect = (chunk) => {
      if (output.length >= OUTPUT_CAP) return;
      output += String(chunk);
      if (output.length > OUTPUT_CAP) output = `${output.slice(0, OUTPUT_CAP)}\n… output truncated at ${OUTPUT_CAP} characters`;
    };
    child.stdout.on("data", collect);
    child.stderr.on("data", collect);
    child.on("error", (error) => resolve({
      ok: false, error: `1 command did not start — ${error && error.code === "ENOENT" ? "the executable was not found; install it or use the terminal" : message(error)}`,
    }));
    const timer = setTimeout(() => { timedOut = true; try { child.kill(); } catch { /* gone */ } }, COMMAND_TIMEOUT_MS);
    if (timer.unref) timer.unref();
    child.on("close", (code) => {
      clearTimeout(timer);
      resolve({ ok: true, output: output || "(no output)", code, timedOut });
    });
  });
}

/**
 * @param {object} opts
 * @param {object} opts.electron  require("electron")
 * @param {object} opts.registry  command-registry.cjs
 * @param {Function} opts.run     (id) => void
 * @param {Function} [opts.ask]   (text) => verdict | Promise<verdict>
 * @param {Function} [opts.spirit] (text) => verdict | Promise<verdict>
 * @param {object} opts.quickMenu createQuickMenu() -- the radial
 * @param {Function} [opts.now]
 */
function createLauncher({
  electron, registry, run, ask = null, spirit = null, quickMenu, now = Date.now,
  // () => Promise<{space, alt} | null>. The PHYSICAL key state, so a HOLD can be
  // decided without showing a focus-taking window or sampling the host on every
  // press (owner 2026-11-23: the Alt+Space ring made the whole PC stutter). Null =
  // the old focus-catching path, unchanged.
  keyState = null,
  /** How often the physical keys are read (tests make this 1 ms). */
  pollMs = KEYS_POLL_MS,
  /** ({at, hold, onDone}) => verdict|Promise -- the ONE ring, fairy-first (orbWindow.openRing). */
  openRing = null,
  // () => Promise<host-context sample>. Started the instant Alt+Space goes DOWN,
  // before showAtCursor() takes focus -- sampled any later, the foreground window
  // is the launcher itself. Null = the empty box stays "Type to search".
  hostContext = null,
  // The writing rows (assist-window.cjs `launcher`): {capture(), group(captured, typed), choose(captured, key, typed)}.
  // capture() is started on KEY-DOWN with hostContext, before the box takes the focus: when the
  // owner pressed Alt+Space on a selection or in a text field, the box leads with the writing
  // actions and choosing one inserts / replaces at that caret. Null or no text = Alt+Space is
  // exactly what it was.
  assist = null,
  // Talk mode "hold" (Settings -> Talk mode -> Hold): the HOLD gesture is push-to-talk --
  // Alt+Space down starts listening, the keyup (the radial reports it) stops and sends.
  // A tap still opens the launcher, because that decision was already made before the
  // hold timer fires. Null = Alt+Space-only launcher, exactly as before.
  onHoldStart = null,
  onHoldEnd = null,
  // () => cards list (decision-cards.listSnapshot()). The empty box leads with
  // "Needs you (N)" -- the owner's cards ARE the reason to press the key -- and
  // the foreground-window group follows. Null = no card group.
  cards = null,
  // () => {id, title} | null -- the card the fairy is nudging about right now
  // (orb-window.nudgeCard). Non-null: the empty box leads with "Ask the fairy
  // about: <title>"; null: the box is exactly as before.
  fairy = null,
  // (cardId) => verdict -- open the fairy bubble with that card as context.
  askFairy = null,
  // The Aither Browser's lists for `history <words>`, `bookmark <words>` and `tab <words>`
  // (browser-verbs.cjs): {history(words, limit), bookmarks(words, limit), tabs()}, each the
  // OWNER's own -- main hands browser-window's ownerHistory/ownerBookmarks/ownerTabs.
  // Null = those verbs answer with their page row only.
  browser = null,
  // () => the universal search (universal-search.cjs). Null = search-window.cjs's shared
  // one; launcher-search.test.cjs hands a fake so scope / ask / down rows run under node.
  universalSearch = null,
  // The intent bar (intent-bar.cjs createIntentBar): the registry as tools with schemas,
  // `>` ranks them (pinned + recent first), and a plain sentence with no exact match
  // gets a "Do it" row that plans it through MicroScheduler. Null = Alt+Space as before.
  intentBar = null,
  // (text) => boolean: clipboard text that must not ride along (clipboard-sync looksSecret).
  looksSecret = (text) => require("./clipboard-sync.cjs").looksSecret(text),
} = {}) {
  // The "Right now" sample for THIS press. A promise, so the empty search can wait
  // the few hundred ms the probe takes instead of racing it.
  let pressContext = null;
  let pressAssist = null;
  if (!electron) throw new Error("launcher needs electron");
  if (!quickMenu) throw new Error("launcher needs the quick menu's radial");

  const { BrowserWindow, ipcMain, screen, shell, clipboard } = electron;
  let phase = "idle"; // idle | pending | launcher | radial-hold
  let win = null;
  let pressAt = 0;
  let lastPressAt = 0;
  let releasedAt = 0;
  let ignoreUntil = 0;
  let holdTimer = null;
  let focusTimer = null;
  // A HOLD needs proof the key is still down: the OS auto-repeating the hotkey
  // (press() during "pending"). Measured 2026-11-02: a tap released before the
  // window took focus never produced a keyup, so the 280 ms timer read every such
  // tap as a hold and opened the radial. No proof by HOLD_GRACE_MS -> a tap.
  let heldSeen = false;
  let graceTimer = null;
  let pressPoll = null;
  let searchSeq = 0;
  let inflight = null;
  let webRegistered = false;
  let ccRegistered = false;
  // The rows the last VERB answer offered (desk-verbs.cjs): key -> action. The page
  // runs a row BY KEY; the action never crosses the bridge.
  const verbActions = new Map();
  // The "Not answering" rows of the last run: key -> the full line Enter repeats.
  const issueLines = new Map();
  // What the "Ask Aither: ..." row sends: the term main last searched, never page text alone.
  let askTerm = "";
  // The tool rows of the last run: key -> {id, arg}. The page runs a tool BY KEY.
  const toolRows = new Map();
  // The intent plan waiting for its confirm line (intent-bar createPlanRunner id).
  let intentPending = "";

  function alive() {
    return Boolean(win && !win.isDestroyed());
  }

  function clearTimers() {
    if (holdTimer) { clearTimeout(holdTimer); holdTimer = null; }
    if (focusTimer) { clearTimeout(focusTimer); focusTimer = null; }
    if (graceTimer) { clearTimeout(graceTimer); graceTimer = null; }
    if (pressPoll) { clearInterval(pressPoll); pressPoll = null; }
  }

  function send(channel, payload) {
    if (!alive() || !win.webContents || win.webContents.isLoading()) return;
    try { win.webContents.send(channel, payload); } catch { /* window went away */ }
  }

  function boundsFor(point) {
    let area = { x: 0, y: 0, width: 1920, height: 1080 };
    try { area = screen.getDisplayNearestPoint(point).workArea; } catch { /* defaults */ }
    const width = Math.min(SIZE.width, area.width);
    const height = Math.min(SIZE.height, area.height);
    return {
      x: Math.round(area.x + (area.width - width) / 2),
      y: Math.round(area.y + Math.max(0, Math.round(area.height * 0.16))),
      width, height,
    };
  }

  function create() {
    win = new BrowserWindow({
      ...boundsFor(screen.getCursorScreenPoint()),
      show: false, frame: false, transparent: true, resizable: false, movable: true,
      minimizable: false, maximizable: false, fullscreenable: false, skipTaskbar: true,
      alwaysOnTop: true, hasShadow: true, backgroundColor: "#00000000", title: "Aither",
      webPreferences: {
        preload: path.join(__dirname, "launcher-preload.cjs"),
        contextIsolation: true, nodeIntegration: false, sandbox: true,
      },
    });
    win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
    win.webContents.on("will-navigate", (event) => event.preventDefault());
    // Clicking away closes the box. Only the settled launcher treats a blur as a
    // dismissal: during `pending` focus may land a beat late, and during a hold the
    // radial has the window.
    win.on("blur", () => { if (phase === "launcher") hide(); });
    win.on("hide", () => {
      if (phase === "pending" || phase === "launcher") { clearTimers(); phase = "idle"; }
    });
    win.on("closed", () => { win = null; phase = "idle"; });
    void win.loadFile(path.join(__dirname, "launcher.html"));
    return win;
  }

  function showAtCursor() {
    if (!alive()) create();
    win.setBounds(boundsFor(screen.getCursorScreenPoint()));
    win.show();
    win.focus();
    send("launcher:focus");
  }

  function hide() {
    if (alive() && win.isVisible()) win.hide();
    if (phase === "pending" || phase === "launcher") { clearTimers(); phase = "idle"; }
  }

  /** The TAP outcome: the box stays and the input takes the caret. */
  function enterLauncher({ locked = false } = {}) {
    clearTimers();
    phase = "launcher";
    if (locked) {
      // No keyup will ever arrive (the window never had focus), so a quick repeat
      // of the hotkey would read as "the owner pressed again" and close the box.
      ignoreUntil = now() + LOCKED_IGNORE_MS;
      releasedAt = 0;
    }
    send("launcher:focus");
  }

  /** The HOLD outcome: the ONE ring takes over; its renderer reports the keyup, and
   *  when physical keyState is available we also watch for key-up directly so Windows
   *  Alt-key focus lock can never wedge the ring open after release. */
  function startRadialReleasePoll() {
    if (typeof keyState !== "function") return;
    if (pressPoll) { clearInterval(pressPoll); pressPoll = null; }
    let busy = false;
    let sawDown = false;
    pressPoll = setInterval(() => {
      if (phase !== "radial-hold" || busy) return;
      busy = true;
      Promise.resolve()
        .then(() => keyState())
        .catch(() => null)
        .then((keys) => {
          busy = false;
          if (phase !== "radial-hold" || !keys) return;
          const down = keys.space === true || keys.alt === true;
          if (down) { sawDown = true; return; }
          if (sawDown) {
            clearTimers();
            release();
          }
        });
    }, Math.max(15, Number(pollMs) || KEYS_POLL_MS));
    if (pressPoll && typeof pressPoll.unref === "function") pressPoll.unref();
  }

  function enterRadial() {
    clearTimers();
    phase = "radial-hold";
    if (typeof onHoldStart === "function") { try { onHoldStart(); } catch { /* voice optional */ } }
    if (alive()) win.hide();
    const done = () => {
      clearTimers();
      phase = "idle"; lastPressAt = pressAt; releasedAt = now();
      if (typeof onHoldEnd === "function") { try { onHoldEnd(); } catch { /* voice optional */ } }
    };
    const fallback = () => {
      // No ring renderer (or it refused): end the hold and be a launcher.
      clearTimers();
      if (typeof onHoldEnd === "function") { try { onHoldEnd(); } catch { /* voice optional */ } }
      phase = "idle";
      showAtCursor();
      enterLauncher();
    };
    // The ONE ring: the fairy snaps to the ring anchor and the ring opens around it.
    if (typeof openRing === "function") {
      let verdict;
      try {
        verdict = openRing({ at: screen.getCursorScreenPoint(), hold: true, onDone: done });
      } catch {
        verdict = null;
      }
      if (verdict && typeof verdict.then === "function") {
        verdict.then((r) => {
          if (!r || r.ok === false) fallback();
          else if (phase === "radial-hold") startRadialReleasePoll();
        }).catch(fallback);
      } else if (!verdict || verdict.ok === false) {
        fallback();
      } else {
        startRadialReleasePoll();
      }
      return;
    }
    const opened = quickMenu.openRadial({
      at: screen.getCursorScreenPoint(),
      hold: true,
      onDone: done,
    });
    if (!opened || !opened.ok) fallback();
    else startRadialReleasePoll();
  }

  /**
   * The global shortcut. Called ONLY for surface "shortcut" (Alt+Space / the
   * fallback); the tray and the palette keep the existing search-page launcher.
   */
  /** Start the host sample and the writing capture NOW, while the app under the
   *  owner still owns the foreground (showAtCursor takes it a moment later). */
  function sampleForeground() {
    pressContext = hostContext
      ? Promise.resolve().then(() => hostContext()).catch((error) => ({ ok: false, reason: String((error && error.message) || error) }))
      : null;
    // Captured BEFORE showAtCursor() takes the focus, like hostContext. A capture that lost the
    // race (the foreground is already the desk) is dropped by assist.group (pid check).
    pressAssist = assist && typeof assist.capture === "function"
      ? Promise.resolve().then(() => assist.capture()).catch(() => null)
      : null;
  }

  /** The TAP outcome: the key came up before HOLD_MS. Sample, then show the box. */
  function beginTap() {
    sampleForeground();
    showAtCursor();
    enterLauncher({ locked: !(alive() && win.isFocused()) });
  }

  /** The HOLD outcome: no launcher window, no host sample -- the ring takes over. */
  function beginHold() {
    enterRadial();
  }

  /** The old focus-catching path: show the box and infer tap/hold from focus and
   *  the OS auto-repeat. Used when the physical key state is unavailable. */
  function beginLegacyPress() {
    sampleForeground();
    showAtCursor();
    // The key is down; the renderer can only report it coming UP if it has focus.
    focusTimer = setTimeout(() => {
      focusTimer = null;
      if (phase !== "pending") return;
      if (!alive() || !win.isFocused()) enterLauncher({ locked: true });
    }, FOCUS_CHECK_MS);
    holdTimer = setTimeout(() => {
      holdTimer = null;
      if (phase !== "pending") return;
      if (heldSeen) { enterRadial(); return; }
      // No keyup and no auto-repeat yet: wait for the OS repeat delay; still
      // nothing means the key went up before we had focus -- a tap.
      graceTimer = setTimeout(() => {
        graceTimer = null;
        if (phase !== "pending") return;
        enterLauncher({ locked: !(alive() && win.isFocused()) });
      }, core.HOLD_GRACE_MS);
    }, core.HOLD_MS);
  }

  /** Decide tap vs hold from the PHYSICAL keys: no focus steal, no host sample, and
   *  the ring opens the instant HOLD_MS is crossed. Falls back if the probe is mute. */
  function startKeyPoll(startedAt) {
    clearTimers();
    let busy = false;
    pressPoll = setInterval(() => {
      if (phase !== "pending" || busy) return;
      busy = true;
      Promise.resolve()
        .then(() => keyState())
        .catch(() => null)
        .then((keys) => {
          busy = false;
          if (phase !== "pending") return;
          const elapsed = now() - startedAt;
          if (keys === null || elapsed > KEYS_MAX_MS) {
            clearTimers();
            // Fail soft: a broken legacy path must never leave the press pending.
            try { beginLegacyPress(); } catch (error) { console.warn(`[desk] launcher fallback: ${error && error.message ? error.message : error}`); }
            return;
          }
          const down = keys.space === true || keys.alt === true;
          if (!down) {
            clearTimers();
            if (elapsed < core.HOLD_MS) beginTap(); else beginHold();
          } else if (elapsed >= core.HOLD_MS) {
            clearTimers();
            beginHold();
          }
        });
    }, Math.max(1, Number(pollMs) || KEYS_POLL_MS));
    if (pressPoll && typeof pressPoll.unref === "function") pressPoll.unref();
  }

  function press() {
    const at = now();
    const decision = core.pressDecision({ phase, now: at, lastPressAt, releasedAt, ignoreUntil });
    if (decision === "ignore") {
      // An auto-repeat while pending IS the proof of a hold -- under the old path.
      // With the key poll, the poll owns tap/hold and the repeat is simply ignored.
      if (phase === "pending" && !pressPoll) {
        heldSeen = true;
        if (!holdTimer && graceTimer) enterRadial();
      }
      return { ok: true, ignored: true };
    }
    if (decision === "close") {
      hide();
      return { ok: true, closed: true };
    }
    phase = "pending";
    pressAt = at;
    lastPressAt = at;
    releasedAt = 0;
    heldSeen = false;
    // The physical-key path decides first and only samples the foreground on a TAP, so
    // a HOLD never touches the owner's focused app (owner 2026-11-23: stutter). No key
    // state reachable = the old path, exactly as it was.
    if (typeof keyState === "function") startKeyPoll(at);
    else beginLegacyPress();
    return { ok: true, phase };
  }

  /** The renderer saw Space/Alt come up. */
  function release() {
    const at = now();
    if (phase === "pending") {
      const kind = core.classifyRelease(pressAt, at);
      releasedAt = at;
      if (kind === "tap") {
        enterLauncher();
        return { ok: true, mode: "launcher" };
      }
      // Released at/after the threshold before the timer ran: the ring is still
      // the right outcome, and the key is already up, so select immediately.
      enterRadial();
      const picked = quickMenu.releaseSelection ? quickMenu.releaseSelection() : { ok: true };
      return { ok: true, mode: "radial", picked };
    }
    if (phase === "radial-hold") {
      const picked = quickMenu.releaseSelection ? quickMenu.releaseSelection() : { ok: true };
      phase = "idle";
      lastPressAt = pressAt;
      releasedAt = at;
      return { ok: true, mode: "radial", picked };
    }
    if (phase === "launcher" && !releasedAt) releasedAt = at;
    return { ok: true, ignored: true };
  }

  // ── search ────────────────────────────────────────────────────────────────
  // The web is one more provider on the SAME universal search (universal-search.cjs),
  // run through search-client.cjs's awfind path. Registering it lazily keeps the
  // search page's existing groups unchanged until the launcher first needs it.
  function ensureWeb(universal) {
    if (webRegistered) return;
    if (!universal || !universal.registry || universal.registry.has("web")) { webRegistered = true; return; }
    const sw = require("./search-window.cjs");
    universal.register({
      id: "web", label: "Web", priority: 6, fast: false,
      search: async (query, { signal = null } = {}) => {
        const ctl = new AbortController();
        const deadline = setTimeout(() => ctl.abort(), 15_000);
        if (deadline.unref) deadline.unref();
        const combined = signal && typeof AbortSignal.any === "function"
          ? AbortSignal.any([signal, ctl.signal])
          : (signal || ctl.signal);
        try {
          const r = await sw.client().search("q", query, { limit: 8, signal: combined });
          if (!r || !r.ok) return { ok: false, reason: (r && r.error) || "awfind did not answer" };
          return r.results.map((row) => ({
            title: row.title,
            subtitle: String(row.source || row.snippet || "Web").slice(0, 120),
            kind: "web",
            target: row.url,
            score: 30,
          }));
        } catch (error) {
          const aborted = error && (error.name === "AbortError" || error.code === "ABORT_ERR");
          return { ok: false, reason: aborted ? "awfind took over 15 s" : message(error) };
        } finally {
          clearTimeout(deadline);
        }
      },
    });
    webRegistered = true;
  }

  // The COMMAND CENTER (command-center.cjs): agents & runs, work, knowledge, time and
  // people as five more providers on the same registry -- the box stays ONE box.
  function commandCenter() {
    return require("./command-center.cjs").sharedCommandCenter();
  }

  function ensureCommandCenter(universal) {
    if (ccRegistered || !universal || !universal.registry) return;
    for (const p of commandCenter().providers()) {
      if (!universal.registry.has(p.id)) universal.register(p);
    }
    ccRegistered = true;
  }

  /** Open decision cards whose words match the term, as the answerable "Needs you" group. */
  async function matchingCards(term) {
    if (typeof cards !== "function") return null;
    let snapshot;
    try { snapshot = await cards(); } catch { return null; }
    const words = String(term || "").toLowerCase().split(/\s+/).filter(Boolean);
    if (!words.length) return null;
    const t = String(term).toLowerCase().trim();
    const wantsAll = ["cards", "decisions", "needs you", "approve"].includes(t);
    // A category word ("runs", "agents") asks for that category, not for every card containing it.
    if (!wantsAll && Object.values(require("./command-center.cjs").CATEGORY_WORDS).some((w) => w.includes(t))) return null;
    const hits = (Array.isArray(snapshot) ? snapshot : []).filter((c) => {
      const hay = `${c.title || ""} ${c.summary || ""} ${c.raisedBy || c.raised_by || ""}`.toLowerCase();
      return wantsAll || words.every((w) => hay.includes(w));
    });
    const built = require("./launcher-context.cjs").needsYouGroup(hits);
    if (!built.group) return null;
    const shown = require("./search-window.cjs").publicRun({ ok: true, query: term, phase: "idle", groups: [built.group], total: built.items.length });
    return shown.groups[0] || null;
  }

  /** Carry out a command-center verdict: a URL, a file, a chat line, or text for the pane. */
  async function carryOut(verdict) {
    const sw = require("./search-window.cjs");
    if (!verdict || verdict.ok === false) return verdict || { ok: false, error: "1 action answered nothing" };
    if (verdict.url) {
      const r = await sw.openWebUrl(verdict.url);
      if (!r.ok) return r;
      return { ok: true, did: verdict.did, hide: true };
    }
    if (verdict.file) {
      const err = await shell.openPath(verdict.file);
      return err ? { ok: false, error: `1 file did not open — ${err}` } : { ok: true, did: verdict.did, hide: true };
    }
    if (verdict.chat) {
      if (!ask) return { ok: false, error: "1 Ask path not wired in main.cjs" };
      const sent = await sw.sendChat(ask, verdict.chat);
      return sent.ok ? { ok: true, did: sent.did, hide: true } : sent;
    }
    if (verdict.text != null) return { ok: true, did: verdict.did, pane: { kind: "text", title: verdict.title || "", text: String(verdict.text) } };
    if (verdict.center) {
      // Edge refs stay in main: the pane needs only opaque node ids.
      const edges = (verdict.edges || []).map((e) => ({ to: e.to, label: e.label, source: e.source }));
      // The peek's way into the full view: a row action the pane's button runs (runVerb).
      if (verdict.explore) verbActions.set("verb:explore-from-graph", { type: "command", id: "explore.open", arg: verdict.explore });
      return { ok: true, did: verdict.did || "graph", pane: { kind: "graph", center: verdict.center, nodes: verdict.nodes, edges, notes: verdict.notes,
        explore: verdict.explore ? "verb:explore-from-graph" : null } };
    }
    return { ok: true, did: verdict.did };
  }

  /** A verb on one result (Ctrl+Enter steer, Ctrl+. stop, Ctrl+T transcript, Ctrl+G graph, Ctrl+P phone link). */
  async function actRow(key, verb, text) {
    const sw = require("./search-window.cjs");
    const k = String(key || "");
    const v = String(verb || "open");
    const remembered = sw.rememberedItem ? sw.rememberedItem(k) : null;
    if (k.startsWith("card:")) {
      const id = (remembered && remembered.cardId) || k.slice("card:".length);
      if (v === "phone") {
        const url = `https://aitherium.com/approve?card=${encodeURIComponent(id)}`;
        clipboard.writeText(url);
        return { ok: true, did: `copied the phone approve link (${url})` };
      }
      return { ok: false, error: "1 card takes 1-9 to answer, or Ctrl+P for its phone approve link" };
    }
    const { CC_KINDS } = require("./command-center.cjs");
    if (!remembered || !CC_KINDS.has(remembered.kind)) {
      return { ok: false, error: "1 result has no agent verbs — steer, stop, transcript and graph work on agents, runs, work, knowledge, time and people" };
    }
    const verdict = await commandCenter().act(remembered.target, v, text);
    const done = await carryOut(verdict);
    if (done && done.hide) { lastPressAt = pressAt; hide(); }
    return done;
  }

  function statusFor(groups, errors, indexing, scope = null) {
    const narrowed = scope ? `${scope.label} only · ` : "";
    if (errors && errors.length) return core.statusText({ errors });
    if (groups && groups.length) return narrowed + core.statusText({ groups, indexing });
    if (indexing && scope) return `Searching ${scope.label.toLowerCase()} — still coming`;
    if (indexing) return "Searching — apps, desk actions and screenshots answered; files, agents, tools, skills, knowledge and the web are still coming";
    if (scope) return `0 ${scope.label.toLowerCase()} match “${scope.term}” — drop “${scope.word}” to search everything, or Enter asks Aither`;
    return "0 results — Enter asks Aither; or try a shorter word, or > for a command";
  }

  // ── the intent bar ───────────────────────────────────────────────────────
  function bar() {
    return typeof intentBar === "function" ? intentBar() : intentBar;
  }

  const EFFECT_NOTE = { read: "reads", ui: "opens", write: "changes something · Enter twice", send: "sends · Enter twice", spend: "spends compute · Enter twice" };
  // A `>` row that writes / sends / spends: the first Enter arms it (the status says
  // what it will do), a second Enter on the SAME row within ARM_MS runs it.
  const ARM_MS = 8_000;
  let armedTool = { key: "", at: 0 };

  /** Ranked tools as launcher items. `arg` rides with a prompt tool picked by its first word. */
  function toolItems(ranked, arg = "") {
    return ranked.map((r) => {
      const t = r.tool;
      const takes = Boolean(t.schema && (t.schema.required || []).includes("text"));
      const key = `tool:${t.id}${takes && arg ? `:${require("./universal-search.cjs").itemKey("arg", arg)}` : ""}`;
      toolRows.set(key, { id: t.id, arg: takes ? arg : "" });
      return {
        key, kind: "tool", group: "tools", effect: t.effect, pinned: r.pinned,
        title: `${r.pinned ? "★ " : ""}${t.label}${takes && arg ? ` — “${arg.slice(0, 60)}”` : ""}`,
        subtitle: `${t.id} · ${EFFECT_NOTE[t.effect] || t.effect}${takes && !arg ? " · type the argument after the name" : ""}`,
      };
    });
  }

  /** `>` words: the tools whose name matches, and prompt tools named by the FIRST word with the rest as the argument. */
  function toolGroups(term) {
    const b = bar();
    if (!b) return [];
    toolRows.clear();
    const words = String(term || "").trim().split(/\s+/).filter(Boolean);
    let items = toolItems(b.rank(term, { limit: 40 }));
    if (words.length > 1) {
      const head = b.rank(words[0], { limit: 10 }).filter((r) => r.tool.schema && (r.tool.schema.required || []).includes("text"));
      const withArg = toolItems(head, words.slice(1).join(" "));
      const seen = new Set(withArg.map((i) => i.key));
      items = [...withArg, ...items.filter((i) => !seen.has(i.key))];
    }
    if (!items.length) return [];
    return [{ id: "tools", label: words.length ? "Desk commands" : "Pinned, recent and every desk command", total: items.length, items }];
  }

  /** The empty box's Pinned and Recent groups (tools the owner keeps reaching for). */
  function memoryGroups() {
    const b = bar();
    if (!b) return [];
    toolRows.clear();
    const all = b.rank("", { limit: 300 });
    const pinned = toolItems(all.filter((r) => r.pinned));
    const recent = toolItems(all.filter((r) => r.recent && !r.pinned).slice(0, 5));
    const out = [];
    if (pinned.length) out.push({ id: "pinned", label: "Pinned", total: pinned.length, items: pinned });
    if (recent.length) out.push({ id: "recent", label: "Recent", total: recent.length, items: recent });
    return out;
  }

  /** The "Do it" row: a sentence becomes a plan of desk tools. */
  function intentGroup(term) {
    if (!bar() || !String(term || "").trim()) return null;
    const item = { key: "intent:query", kind: "intent", title: `Do it: ${String(term).slice(0, 120)}`,
      subtitle: "Plan it with the desk's own tools (MicroScheduler) — reads run now, changes ask first" };
    return { id: "intent", label: "Intent", total: 1, items: [item] };
  }

  /** The screen context that may ride with an intent (#109 rules: intent-bar contextParts). */
  async function intentContext() {
    const ib = require("./intent-bar.cjs");
    let captured;
    let host;
    try { captured = pressAssist ? await pressAssist : null; } catch { captured = null; }
    try { host = pressContext ? await pressContext : null; } catch { host = null; }
    let clip;
    try { clip = clipboard && clipboard.readText ? clipboard.readText() : ""; } catch { clip = ""; }
    if (captured && captured.pid === process.pid) captured = null; // the box itself is never the subject
    return ib.contextParts({ captured, host, clipboard: clip, looksSecret });
  }

  async function runIntent(text) {
    const b = bar();
    if (!b) return { ok: false, error: "1 intent bar not wired in main.cjs — ? asks Aither" };
    const body = String(text || "").trim();
    if (!body) return { ok: false, error: "0 words — type what you want done" };
    if (intentPending) { b.cancel(intentPending); intentPending = ""; }
    const answer = await b.intent(body, { context: await intentContext(), surface: "launcher" });
    if (answer && answer.pending) intentPending = answer.pending.id;
    return { ...answer, kind: "intent" };
  }

  async function confirmIntent(id) {
    const b = bar();
    if (!b || !id || id !== intentPending) return { ok: false, error: "1 plan expired — press Enter on “Do it” again" };
    intentPending = "";
    return { ...(await b.confirm(id)), kind: "intent" };
  }

  function cancelIntent(id) {
    const b = bar();
    if (b && id && id === intentPending) b.cancel(id);
    intentPending = "";
    return { ok: true, did: "plan cancelled — nothing that changes anything ran" };
  }

  async function runTool(key, query) {
    const row = toolRows.get(String(key || ""));
    const b = bar();
    if (!row || !b) return { ok: false, error: "1 row expired — type it again" };
    const arg = row.arg || "";
    const tool = b.tools().find((t) => t.id === row.id);
    if (!tool) return { ok: false, error: `1 command ${row.id} is not available right now` };
    const takes = Boolean(tool.schema && (tool.schema.required || []).includes("text"));
    if (takes && !arg) return { ok: false, error: `${tool.label} needs words — type them after its name (e.g. >${tool.id.split(".")[0]} …)` };
    if (!require("./intent-bar.cjs").AUTO.has(tool.effect)) {
      const armed = armedTool.key === String(key) && now() - armedTool.at < ARM_MS;
      if (!armed) {
        armedTool = { key: String(key), at: now() };
        return { ok: false, needsConfirm: true, error: `Enter again to run: ${tool.label}${arg ? ` “${arg.slice(0, 120)}”` : ""} [${tool.effect}] — Esc cancels` };
      }
      armedTool = { key: "", at: 0 };
    }
    if (row.id === "agent.ask") return runAsk(arg || query);
    const sw = require("./search-window.cjs");
    const verdict = await run(row.id, takes ? arg : undefined);
    const bad = sw.failureOf(verdict, "desk command");
    if (bad) return { ok: false, error: bad };
    b.touch(row.id);
    lastPressAt = pressAt;
    hide();
    return { ok: true, did: (verdict && (verdict.did || verdict.message)) || tool.label };
  }

  function pinTool(key) {
    const row = toolRows.get(String(key || ""));
    const b = bar();
    if (!row || !b) return { ok: false, error: "1 row is not a desk command — only commands pin" };
    const on = b.togglePin(row.id);
    return { ok: true, pinned: on, did: on ? `pinned ${row.id}` : `unpinned ${row.id}` };
  }

  /** The tail every plain search carries: the Ask Aither row, then the sources that did not answer. */
  function tailGroups(term, errors, notes) {
    const out = [];
    const doIt = intentGroup(term);
    if (doIt) out.push(doIt);
    const ask = core.askGroup(term);
    if (ask) out.push(ask);
    const issues = core.issuesGroup(errors, notes);
    issueLines.clear();
    if (issues) {
      for (const it of issues.items) issueLines.set(it.key, `${it.title} — ${it.subtitle}`);
      out.push(issues);
    }
    return out;
  }

  /**
   * A desk verb (draw, gif, pin, youtube, board, canvas, pins -- desk-verbs.cjs).
   * Returns the launcher answer, or {extraGroup, status} for a bare verb that keeps
   * the ordinary search underneath its rows.
   */
  async function verbSearch(v, token) {
    const verbs = require("./desk-verbs.cjs");
    const ctx = { hasCanvas: Boolean(registry && registry.byId && registry.byId("canvas.open")) };
    if (v.verb === "gif" && v.arg) {
      try { ctx.gifs = await require("./gif-picker-window.cjs").gifSearch().search(v.arg, { limit: 8 }); }
      catch (error) { ctx.gifs = { ok: false, reason: message(error) }; }
    }
    if (v.verb === "pin" && v.target === "app") {
      try {
        const r = await require("./search-window.cjs").universal().run(v.value, { phase: "fast" });
        const apps = r && r.ok ? r.groups.find((g) => g.id === "apps") : null;
        ctx.apps = apps ? apps.items : [];
      } catch { ctx.apps = []; }
    }
    if (v.verb === "pins") {
      try { ctx.pins = require("./pins-window.cjs").listPins(); } catch { ctx.pins = []; }
    }
    if (token !== searchSeq) return { ok: true, token, ignored: true };
    const { rows, status } = verbs.verbRows(v, ctx);
    verbActions.clear();
    for (const r of rows) verbActions.set(r.key, r.action);
    const group = verbs.verbGroup(v, rows);
    if (v.bare && ["draw", "board", "canvas", "pins", "screen", "region", "voice", "fairy"].includes(v.verb)) return { extraGroup: group, status };
    return { ok: true, token, mode: "all", term: v.arg, phase: "idle", groups: group ? core.capGroups([group]) : [], status };
  }

  /**
   * A browser verb (a bare address, go, search, private, history, bookmark, tab, find,
   * extension -- browser-verbs.cjs). Same answer shape as verbSearch: its own rows, or
   * {extraGroup, status} when the ordinary search stays underneath (`keepSearch`).
   */
  async function browserVerbSearch(v, token) {
    const verbs = require("./browser-verbs.cjs");
    const ctx = {};
    const ask = async (name, ...args) => {
      if (!browser || typeof browser[name] !== "function") return [];
      try { const got = await browser[name](...args); return Array.isArray(got) ? got : []; } catch { return []; }
    };
    if (v.verb === "history" && v.target === "match") ctx.history = await ask("history", v.arg, verbs.MAX_ROWS);
    if (v.verb === "bookmark" && v.target === "match") ctx.bookmarks = await ask("bookmarks", v.arg, verbs.MAX_ROWS);
    if (v.verb === "tab") ctx.tabs = await ask("tabs");
    if (token !== searchSeq) return { ok: true, token, ignored: true };
    const { rows, status } = verbs.verbRows(v, ctx);
    verbActions.clear();
    for (const r of rows) verbActions.set(r.key, r.action);
    const group = verbs.verbGroup(v, rows);
    if (v.keepSearch) return { extraGroup: group, status };
    return { ok: true, token, mode: "all", term: v.arg, phase: "idle", groups: group ? core.capGroups([group]) : [], status };
  }

  /**
   * An Explore verb (graph, wiki, context -- explore-verbs.cjs). The "open Explore" row
   * paints at once; the inline results land when the source answers (a graph search is
   * seconds), on the same token, so a newer keystroke still wins.
   */
  async function exploreVerbSearch(v, token) {
    const verbs = require("./explore-verbs.cjs");
    const paint = (ctx) => {
      const { rows, status } = verbs.verbRows(v, ctx);
      verbActions.clear();
      for (const r of rows) verbActions.set(r.key, r.action);
      return { group: verbs.verbGroup(v, rows), status };
    };
    const first = paint({});
    if (v.keepSearch) return { extraGroup: first.group, status: first.status };
    const answer = (p, phase) => ({ ok: true, token, mode: "all", term: v.arg, phase,
      groups: p.group ? core.capGroups([p.group]) : [], status: p.status });
    if (!v.session) {
      void (async () => {
        let ctx;
        try { ctx = await require("./explore-window.cjs").verbLookup(v); }
        catch (error) { ctx = { [v.verb === "context" ? "sessions" : v.verb]: { ok: false, reason: message(error) } }; }
        if (token !== searchSeq) return;
        send("launcher:results", answer(paint(ctx), "all"));
      })();
    }
    return answer(first, v.session ? "idle" : "fast");
  }

  async function runVerb(key) {
    const action = verbActions.get(String(key || ""));
    if (!action) return { ok: false, error: "1 row expired — type it again" };
    const sw = require("./search-window.cjs");
    let verdict;
    if (action.type === "command") verdict = await run(action.id, action.arg);
    else if (action.type === "pin") verdict = require("./pins-window.cjs").addPin(action.card);
    else if (action.type === "pin-tab") verdict = await run("pins.tab");
    else if (action.type === "gif-pin") verdict = require("./gif-picker-window.cjs").pinGif(action.id);
    else if (action.type === "gif-picker") verdict = require("./gif-picker-window.cjs").openGifPicker(action.query || "");
    else if (action.type === "browse") verdict = require("./pins-window.cjs").openInBrowser(action.url);
    else if (action.type === "pin-show") verdict = require("./pins-window.cjs").showPin(action.id);
    else if (action.type === "pin-close") verdict = require("./pins-window.cjs").closePin(action.id);
    else if (action.type === "orb") verdict = await require("./orb-window.cjs").run(action.verb, { arg: action.arg });
    else if (action.type === "orb-view") verdict = { ok: true, view: require("./orb-window.cjs").setView({ mode: action.mode }) };
    else return { ok: false, error: `1 verb row has an unknown action ${action.type}` };
    const bad = sw.failureOf(verdict, "desk action");
    if (bad) return { ok: false, error: bad };
    lastPressAt = pressAt;
    hide();
    return { ok: true, did: action.type };
  }

  async function search(text) {
    const token = ++searchSeq;
    if (inflight) { try { inflight.ctl.abort(); } catch { /* already done */ } inflight = null; }
    const verb = require("./desk-verbs.cjs").parseDeskVerb(text);
    const exploreVerb = verb ? null : require("./explore-verbs.cjs").parseExploreVerb(text);
    let verbExtra = null;
    if (verb) {
      const answered = await verbSearch(verb, token);
      if (!("extraGroup" in answered)) return answered;
      verbExtra = answered;
    } else if (exploreVerb) {
      // graph / wiki / context <words>: rows that open aither://explore at that query.
      const answered = await exploreVerbSearch(exploreVerb, token);
      if (!("extraGroup" in answered)) return answered;
      verbExtra = answered;
    } else {
      // The Aither Browser's verbs: an address, go, search, private, history, bookmark, tab, find.
      const browserVerb = require("./browser-verbs.cjs").parseBrowserVerb(text);
      if (browserVerb) {
        const answered = await browserVerbSearch(browserVerb, token);
        if (!("extraGroup" in answered)) return answered;
        verbExtra = answered;
      }
    }
    if (token !== searchSeq) return { ok: true, token, ignored: true };
    let cardGroup = null;
    let writeGroup = null;
    const withVerb = (groups) => {
      const lead = [writeGroup, verbExtra && verbExtra.extraGroup, cardGroup].filter(Boolean);
      return lead.length ? [...lead, ...groups] : groups;
    };
    const parsed = core.parseQuery(text);
    if (parsed.mode === "command" && bar() && !/^(adk|awsh)(\s|$)/i.test(parsed.term)) {
      const groups = toolGroups(parsed.term);
      return {
        ok: true, token, mode: "command", term: parsed.term, phase: "idle", groups: core.capGroups(groups, 8), chip: "> Desk commands",
        status: groups.length ? "Enter runs · Ctrl+P pins · arguments after the name (>timer 10m tea) · >adk / >awsh for a command line"
          : `0 desk commands match “${parsed.term}” — Esc, then type it as a sentence for “Do it”`,
      };
    }
    if (parsed.mode === "command") {
      const plan = core.commandPlan(parsed.term);
      return {
        ok: true, token, mode: "command", term: parsed.term, phase: "idle", groups: [],
        needsConfirm: Boolean(plan.ok && plan.needsConfirm),
        status: plan.reason || "Enter runs it",
      };
    }
    if (parsed.mode === "ask") {
      return { ok: true, token, mode: "ask", term: parsed.term, phase: "idle", groups: [],
        status: parsed.term ? "Enter sends this to Aither" : "Type a question after ?" };
    }
    if (parsed.mode === "spirit") {
      const hasSpirit = Boolean(spirit || (registry && registry.byId && registry.byId("spirit.go")));
      return { ok: true, token, mode: "spirit", term: parsed.term, phase: "idle", groups: [],
        status: hasSpirit
          ? (parsed.term ? "Enter sends this to Spirit" : "Type a message after @")
          : "No Spirit command in this build — press ? to Ask Aither" };
    }
    // `!private` / `!hide`: a deliberate, short reveal of the hidden-by-default rows.
    // While TYPING this only shows a hint -- the device check runs on Enter
    // (runRow "reveal:..."), never on a keystroke, so typing "!pri" cannot pop a
    // Windows Hello prompt.
    const raw = String(text || "").trim().toLowerCase();
    if (raw === "!private" || raw === "!hidden" || raw === "!hide") {
      const reveal = require("./private-reveal.cjs").sharedReveal();
      const showing = reveal.active();
      const item = raw === "!hide" || showing
        ? { key: "reveal:lock", kind: "reveal", title: "Hide private results again",
          subtitle: showing ? `Showing them for ${Math.ceil(reveal.remainingMs() / 60000)} more min` : "They are already hidden" }
        : { key: "reveal:unlock", kind: "reveal", title: "Show hidden results for 5 minutes",
          subtitle: "Games and private titles. Asks Windows Hello / Touch ID first." };
      return { ok: true, token, mode: "all", term: "", phase: "idle",
        groups: [{ id: "private", label: "Private", total: 1, shown: [item], items: [item], more: 0 }],
        status: "Enter to confirm" };
    }
    if (!parsed.term) {
      // The empty box is the LISTS: "Needs you (N)" first (the open decision
      // cards, in the store's one rank order), then what the owner is LOOKING AT
      // (launcher-context.cjs). Both groups are rows launchItem can run, so
      // nothing new becomes executable here.
      const sw = require("./search-window.cjs");
      const context = require("./launcher-context.cjs");
      const groups = [];
      let status = "";
      let total = 0;
      if (typeof fairy === "function" && typeof askFairy === "function") {
        let nudge;
        try { nudge = await fairy(); } catch { nudge = null; }
        if (token !== searchSeq) return { ok: true, token, superseded: true, groups: [] };
        const builtFairy = context.fairyGroup(nudge);
        if (builtFairy.group) { groups.push(builtFairy.group); total += builtFairy.items.length; }
      }
      if (typeof cards === "function") {
        let snapshot;
        try { snapshot = await cards(); } catch { snapshot = []; }
        if (token !== searchSeq) return { ok: true, token, superseded: true, groups: [] };
        const builtCards = context.needsYouGroup(snapshot);
        if (builtCards.group) { groups.push(builtCards.group); total += builtCards.items.length; }
      }
      try {
        const hot = await commandCenter().workingNow();
        if (token !== searchSeq) return { ok: true, token, superseded: true, groups: [] };
        if (hot.length) {
          const items = hot.map((r, i) => ({ key: require("./universal-search.cjs").itemKey(r.kind, r.ref), group: "cc-live", kind: r.kind,
            title: r.title, subtitle: r.subtitle, target: r.ref, score: 1 - i / 1000 }));
          groups.push({ id: "cc-live", label: "Working now", total: items.length, items });
          total += items.length;
        }
      } catch { /* the command center is optional on an empty box */ }
      const waitBounded = (promise, ms = 120) => Promise.race([
        promise,
        new Promise((resolve) => {
          const t = setTimeout(() => resolve(null), ms);
          if (t.unref) t.unref();
        }),
      ]).catch(() => null);
      if (pressAssist && assist) {
        const captured = await waitBounded(pressAssist, 120);
        if (token !== searchSeq) return { ok: true, token, superseded: true, groups: [] };
        const writing = captured ? assist.group(captured, "") : null;
        if (writing) { groups.unshift(writing); total += writing.items.length; }
      }
      if (pressContext) {
        const sample = await waitBounded(pressContext, 120);
        if (token !== searchSeq) return { ok: true, token, superseded: true, groups: [] };
        if (sample) {
          const hasAction = (id) => Boolean(registry && registry.byId && registry.byId(id));
          const built = context.rightNowGroup(sample, hasAction);
          if (built.group) { groups.push(built.group); total += built.items.length; }
          if (built.status) status = built.status;
        }
      }
      groups.push(...memoryGroups());
      if (groups.length === 0) {
        return { ok: true, token, mode: "all", term: "", phase: "idle", groups: [], status: status || core.IDLE_STATUS };
      }
      const shown = sw.publicRun({ ok: true, query: "", phase: "idle", groups, total });
      // The empty box names every source it searches even while its lists are up.
      return { ok: true, token, mode: "all", term: "", phase: "idle", groups: core.capGroups(shown.groups), status: status || core.IDLE_STATUS };
    }
    const sw = require("./search-window.cjs");
    const universal = typeof universalSearch === "function" ? universalSearch() : sw.universal();
    ensureWeb(universal);
    ensureCommandCenter(universal);
    // A scope word (`tool git`, `file invoice`, `mem roadmap`) narrows the SAME run to
    // its providers; a verb that kept the search underneath is never also a scope.
    const scope = verbExtra ? null : core.parseScope(text);
    const term = scope ? scope.term : parsed.term;
    const narrowed = scope ? { only: scope.only, scope: { id: scope.id, domains: scope.domains || null } } : {};
    const chip = scope ? core.scopeChip(scope) : "";
    askTerm = term;
    if (!scope) cardGroup = await matchingCards(parsed.term);
    // On a selection / in a text field, what was typed is also a WRITING request: the first row.
    if (!scope && !verbExtra && pressAssist && assist) {
      writeGroup = assist.group(await pressAssist, parsed.term);
    }
    if (token !== searchSeq) return { ok: true, token, ignored: true };
    const ctl = new AbortController();
    inflight = { token, ctl };
    const view = (result) => {
      if (result && result.ok) {
        const shown = sw.publicRun(result);
        return { groups: shown.groups || [], errors: shown.errors || [], notes: shown.notes || [] };
      }
      if (result && result.superseded) return null;
      return { groups: [], errors: [{ group: "search", label: "Search", reason: (result && result.reason) || "no answer" }], notes: [] };
    };
    const none = { groups: [], errors: [], notes: [] };
    let fast;
    try { fast = await universal.run(term, { phase: "fast", signal: ctl.signal, ...narrowed }); }
    catch (error) { fast = { ok: false, reason: message(error) }; }
    if (token !== searchSeq) return { ok: true, token, ignored: true };
    const fastView = view(fast) || none;
    const payload = {
      ok: true, token, mode: "all", term, phase: "fast", chip,
      groups: core.capGroups([...withVerb(fastView.groups), ...tailGroups(term, fastView.errors, fastView.notes)]),
      status: statusFor(fastView.groups, fastView.errors, true, scope),
    };
    // The slow half (files, agents, the web) lands when it lands; the box is usable
    // the moment the fast half paints.
    void (async () => {
      let all;
      try { all = await universal.run(term, { phase: "all", signal: ctl.signal, ...narrowed }); }
      catch (error) { all = { ok: false, reason: message(error) }; }
      if (token !== searchSeq) return;
      const allView = view(all) || none;
      send("launcher:results", {
        ok: true, token, mode: "all", term, phase: "all", chip,
        groups: core.capGroups([...withVerb(allView.groups), ...tailGroups(term, allView.errors, allView.notes)]),
        status: statusFor(allView.groups, allView.errors, false, scope),
      });
    })();
    return payload;
  }

  // ── actions ───────────────────────────────────────────────────────────────
  async function runRow(key, query) {
    if (String(key || "").startsWith("verb:")) return runVerb(key);
    if (String(key || "").startsWith("tool:")) return runTool(key, query);
    if (key === "intent:query") return runIntent(askTerm || query);
    if (String(key || "").startsWith("assist:")) {
      if (!assist || typeof assist.choose !== "function") return { ok: false, error: "1 writing action is not wired in main.cjs" };
      const captured = pressAssist ? await pressAssist : null;
      // The box leaves FIRST: the pop-up then opens at the original caret and the original
      // window gets its focus back for the insert.
      hide();
      const result = await assist.choose(captured, String(key), String(query || ""));
      return result && result.ok === false ? result : { ok: true, did: "writing in the window you were in" };
    }
    if (String(key || "").startsWith("fairy:")) {
      const id = String(key).slice("fairy:".length);
      if (typeof askFairy !== "function") return { ok: false, error: "1 fairy chat not wired in main.cjs" };
      const sw = require("./search-window.cjs");
      const verdict = await askFairy(id);
      const bad = sw.failureOf(verdict, "fairy chat");
      if (bad) return { ok: false, error: bad };
      hide();
      return { ok: true, did: "asked the fairy" };
    }
    if (String(key || "").startsWith("card:")) {
      // A card row: `query` is a NUMBER (the 1-9 keys) or the option the owner
      // typed. Both resolve to the card's own key and are written by awask, so a
      // number key, a click and a typed answer are one implementation (DCS001).
      const sw = require("./search-window.cjs");
      const remembered = sw.rememberedItem ? sw.rememberedItem(key) : null;
      const id = (remembered && remembered.cardId) || String(key).slice("card:".length);
      const text = String(query || "").trim();
      if (!text) return { ok: false, error: "Press Enter to open the card, or 1-9 / type an option to answer" };
      const spec = /^\d+$/.test(text) ? { id, index: Number(text) } : { id, text };
      const verdict = await run("card-answer", spec);
      const bad = sw.failureOf(verdict, "answer");
      if (bad) return { ok: false, error: bad };
      if (verdict && verdict.ok === false) return verdict;
      hide();
      return { ok: true, did: (verdict && verdict.did) || `answered ${id}` };
    }
    // The fall-through row: what was typed goes to Aither, down the `?` path.
    if (key === "ask:query") return runAsk(askTerm || query);
    // A source that did not answer: Enter repeats the reason and the remedy; nothing runs.
    if (String(key || "").startsWith("issue:")) {
      const line = issueLines.get(String(key));
      return { ok: false, error: line ? `1 source down — ${line}` : "1 row expired — search again" };
    }
    if (key === "reveal:unlock" || key === "reveal:lock") {
      const reveal = require("./private-reveal.cjs").sharedReveal();
      if (key === "reveal:lock") return { ...reveal.lock(), did: "hidden results hidden again" };
      const verdict = await reveal.unlock();
      return verdict.ok
        ? { ok: true, did: "showing hidden results for 5 minutes" }
        : { ok: false, error: `Hidden results stay hidden — ${verdict.reason}` };
    }
    {
      const sw = require("./search-window.cjs");
      const item = sw.rememberedItem ? sw.rememberedItem(key) : null;
      if (item && require("./command-center.cjs").CC_KINDS.has(item.kind)) return actRow(key, "open", "");
    }
    const sw = require("./search-window.cjs");
    const remembered = String(key || "").startsWith("ctx:") && sw.rememberedItem ? sw.rememberedItem(key) : null;
    const effective = String(query || "") || (remembered && remembered.prompt) || "";
    const result = await sw.launchItem(String(key || ""), effective, {
      shell, clipboard,
      action: (id) => run(id),
      chat: ask || null,
    });
    if (result && result.ok) { lastPressAt = pressAt; hide(); }
    return result;
  }

  async function runAsk(text) {
    const body = String(text || "").trim();
    if (!body) return { ok: false, error: "0 words to ask — type a question after ?" };
    const orb = registry && registry.byId ? registry.byId("orb.ask") : null;
    const sw = require("./search-window.cjs");
    if (orb) {
      const verdict = await run("orb.ask", body);
      const bad = sw.failureOf(verdict, "ask");
      if (bad) return { ok: false, error: bad };
      hide();
      return { ok: true, did: "asked Aither" };
    }
    if (!ask) return { ok: false, error: "1 Ask path not wired in main.cjs — open Chat from the tray until the ask sender lands" };
    const sent = await sw.sendChat(ask, body);
    if (sent.ok) hide();
    return sent;
  }

  async function runSpirit(text) {
    const body = String(text || "").trim();
    if (!body) return { ok: false, error: "0 words for Spirit — type a message after @" };
    if (spirit) {
      const sw = require("./search-window.cjs");
      const verdict = await spirit(body);
      const bad = sw.failureOf(verdict, "spirit message");
      if (bad) return { ok: false, error: bad };
      hide();
      return { ok: true, did: "sent to Spirit" };
    }
    if (registry && registry.byId && registry.byId("spirit.go")) {
      const verdict = await run("spirit.go", body);
      const sw = require("./search-window.cjs");
      const bad = sw.failureOf(verdict, "spirit message");
      if (bad) return { ok: false, error: bad };
      hide();
      return { ok: true, did: "sent to Spirit" };
    }
    return { ok: false, error: "1 Spirit channel missing — this build has no Spirit command yet; press ? to Ask Aither" };
  }

  async function runLine(text, confirm = false) {
    const plan = core.commandPlan(text);
    if (!plan.ok) return { ok: false, error: plan.reason };
    if (plan.needsConfirm && !confirm) return { ok: true, needsConfirm: true, reason: plan.reason };
    return execPlan(plan);
  }

  // ── IPC ───────────────────────────────────────────────────────────────────
  const guard = (fn) => async (event, ...args) => {
    if (!alive() || !event || event.sender !== win.webContents) return { ok: false, error: "not the launcher" };
    try { return await fn(...args); } catch (error) {
      return { ok: false, error: `1 launcher action failed — ${message(error)}` };
    }
  };

  function ensureIpc() {
    if (wired) return;
    wired = true;
    ipcMain.handle("launcher:search", guard((text) => search(text)));
    ipcMain.handle("launcher:run", guard((key, query) => runRow(key, query)));
    ipcMain.handle("launcher:command", guard((text, confirm) => runLine(text, confirm === true)));
    ipcMain.handle("launcher:ask", guard((text) => runAsk(text)));
    ipcMain.handle("launcher:spirit", guard((text) => runSpirit(text)));
    ipcMain.handle("launcher:act", guard((key, verb, text) => actRow(key, verb, text)));
    ipcMain.handle("launcher:hide", guard(() => { hide(); return { ok: true }; }));
    ipcMain.handle("launcher:release", guard(() => release()));
    ipcMain.handle("launcher:intent", guard((text) => runIntent(text)));
    ipcMain.handle("launcher:intent-confirm", guard((id) => confirmIntent(String(id || ""))));
    ipcMain.handle("launcher:intent-cancel", guard((id) => cancelIntent(String(id || ""))));
    ipcMain.handle("launcher:pin", guard((key) => pinTool(key)));
  }

  /** Create the window after `app.whenReady()` so the first press paints at once. */
  function warm() {
    try {
      ensureIpc();
      if (!alive()) create();
    } catch (error) {
      console.warn(`[desk] launcher warm-up failed: ${message(error)}`);
    }
  }

  return {
    press, release, hide, search, runRow, runAsk, runSpirit, runLine, warm, actRow,
    runIntent, confirmIntent, cancelIntent, pinTool,
    isVisible: () => Boolean(alive() && win.isVisible()),
    phase: () => phase,
    __armAssist: (promise) => { pressAssist = promise; },
    __state: () => ({ phase, pressAt, lastPressAt, releasedAt, ignoreUntil }),
  };
}

module.exports = { SIZE, FOCUS_CHECK_MS, COMMAND_TIMEOUT_MS, createLauncher, execPlan };
