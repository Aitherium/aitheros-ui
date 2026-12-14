"use strict";

/**
 * aw-cli.cjs -- the aw* CLIs from Alt+Space, the palette, the tray and the
 * right-click menu (owner 2026-11-02: "launcher/registry rows for the aw* CLIs").
 *
 * Each verb is ONE argv, run as the SYSTEM binary found on PATH (`where` on
 * Windows, `which` elsewhere) with execFile and no shell -- never Electron's own
 * executable as node, never `cmd /c` with typed text in it. A binary that
 * resolves to a .cmd/.bat shim is refused rather than run through a shell, so a
 * query can never become a command line. Every run is capped at 30 s and its
 * output is clipped for the orb's bubble.
 *
 * Recall, graph query, git state, recover list/restore and a settings PULL.
 * Nothing here commits, pushes or deletes. The one writer, `aw-recover-restore`,
 * can never pass `--discard-replaced`: awrecover moves the current tree aside to
 * `.awrecover-replaced-<label>-<pid>` next to it, so every desk restore is
 * undoable by moving that folder back.
 */

const os = require("node:os");

const TIMEOUT_MS = 30000;
const OUTPUT_MAX = 1800;
const ARG_MAX = 400;

/**
 * verb -> how to run it. `needsArg` verbs open the bubble's field when called
 * with nothing typed; `argv(arg)` builds the argument list (arg already cleaned).
 */
const AW_VERBS = Object.freeze({
  "aw-recall": Object.freeze({
    bin: "awm", needsArg: true, title: "Memory",
    placeholder: "Recall from memory… (optionally start with tenant:user:project)",
    // awm derives its scope from the cwd's repo and REFUSES outside one, so a
    // leading `tenant:user:project` token is passed as --scope; AWM_SCOPE and
    // DESK_AW_CWD (a repo dir) are the standing alternatives.
    argv: (arg) => {
      const m = /^([\w.-]+:[\w.-]+:[\w.-]+)\s+(.+)$/.exec(arg);
      return m
        ? ["recall", "--scope", m[1], "--query", m[2], "--limit", "8"]
        : ["recall", "--query", arg, "--limit", "8"];
    },
  }),
  "aw-graph": Object.freeze({
    bin: "awgraph", needsArg: true, title: "Code graph",
    placeholder: "Query the code graph…",
    argv: (arg) => ["query", arg, "-k", "8"],
  }),
  "aw-git": Object.freeze({
    bin: "awgit", needsArg: false, title: "Git state",
    // `awgit state`: branch, worktree, stack, open PRs. An arg is the repo dir.
    argv: () => ["state"], cwdFromArg: true,
  }),
  "aw-recover": Object.freeze({
    bin: "awrecover", needsArg: true, title: "Snapshots",
    placeholder: "Snapshot store directory to list…",
    // Listing only: restore/drop stay a typed CLI decision.
    argv: (arg) => ["list", "--store", arg],
  }),
  "aw-recover-restore": Object.freeze({
    bin: "awrecover", needsArg: true, title: "Restore snapshot", timeoutMs: 10 * 60 * 1000,
    placeholder: "<store> <label> <dest> -- quote paths with spaces; the current dest is kept aside",
    argv: (arg) => {
      const r = parseRestoreArg(arg);
      return r.error ? null : ["restore", "--store", r.store, "--label", r.label, "--dest", r.dest];
    },
    check: (arg) => parseRestoreArg(arg).error || null,
  }),
  "aw-settings": Object.freeze({
    bin: "awsettings", needsArg: false, title: "Settings sync",
    argv: () => ["--quiet", "pull"],
  }),
  "aw-share": Object.freeze({
    bin: "awshare", needsArg: true, title: "Verified artifact share",
    placeholder: "File path to publish or bundle URL/hash to fetch…",
    argv: (arg) => {
      const s = String(arg || "").trim();
      if (/^(https?:\/\/|sha256:|awshare:\/\/)/i.test(s)) return ["fetch", s];
      return ["publish", s];
    },
  }),
  "aw-doctor": Object.freeze({
    bin: "adk", needsArg: false, title: "awdk Doctor",
    argv: () => ["doctor"],
  }),
  "aw-sessions": Object.freeze({
    bin: "adk", needsArg: false, title: "Harness Sessions",
    argv: () => ["harness", "sessions"],
  }),
  "aw-tunnel": Object.freeze({
    bin: "awtunnel", needsArg: false, title: "AitherTunnel Status",
    argv: () => ["status"],
  }),
  "aw-node": Object.freeze({
    bin: "awnode", needsArg: false, title: "AitherNode Status",
    argv: () => ["status"],
  }),
  "aw-repl": Object.freeze({
    bin: "awrepl", needsArg: false, title: "awrepl Sandbox",
    placeholder: "Python expression to evaluate (empty runs --self-test)…",
    argv: (arg) => {
      const s = String(arg || "").trim();
      return s ? ["run", s] : ["--self-test"];
    },
  }),
  "aw-predict": Object.freeze({
    bin: "awpredict", needsArg: false, title: "awpredict Engines",
    argv: () => ["engines"],
  }),
  "aw-relay": Object.freeze({
    bin: "awrelay", needsArg: false, title: "awrelay Channels",
    argv: (arg) => {
      const s = String(arg || "").trim();
      return s ? splitArgs(s) : ["channels"];
    },
  }),
});

/** Canonical aw* stack binaries probed by `probeAwStack`. */
const AW_STACK_TOOLS = Object.freeze([
  Object.freeze({ id: "awdk", bin: "adk", verb: "aw-doctor" }),
  Object.freeze({ id: "awsh", bin: "awsh", verb: "aw-sessions" }),
  Object.freeze({ id: "awm", bin: "awm", verb: "aw-recall" }),
  Object.freeze({ id: "awgraph", bin: "awgraph", verb: "aw-graph" }),
  Object.freeze({ id: "awgit", bin: "awgit", verb: "aw-git" }),
  Object.freeze({ id: "awsettings", bin: "awsettings", verb: "aw-settings" }),
  Object.freeze({ id: "awrecover", bin: "awrecover", verb: "aw-recover" }),
  Object.freeze({ id: "awshare", bin: "awshare", verb: "aw-share" }),
  Object.freeze({ id: "awtunnel", bin: "awtunnel", verb: "aw-tunnel" }),
  Object.freeze({ id: "awnode", bin: "awnode", verb: "aw-node" }),
  Object.freeze({ id: "awrepl", bin: "awrepl", verb: "aw-repl" }),
  Object.freeze({ id: "awpredict", bin: "awpredict", verb: "aw-predict" }),
  Object.freeze({ id: "awrelay", bin: "awrelay", verb: "aw-relay" }),
]);

/** Split typed text into tokens; "double quotes" keep spaces. Pure. */
function splitArgs(text) {
  const out = [];
  const re = /"([^"]*)"|(\S+)/g;
  let m;
  while ((m = re.exec(String(text || "")))) out.push(m[1] != null ? m[1] : m[2]);
  return out;
}

/** `<store> <label> <dest>` -> {store,label,dest} or {error}. Refuses a drive/filesystem root or a flag. */
function parseRestoreArg(arg) {
  const t = splitArgs(arg);
  if (t.length !== 3) return { error: "Restore needs exactly: <store> <label> <dest> (quote paths with spaces)." };
  if (t.some((x) => x.startsWith("-"))) return { error: "Restore arguments cannot start with '-'." };
  const [store, label, dest] = t;
  const bare = dest.replace(/[\\/]+$/, "");
  if (!bare || /^[A-Za-z]:$/.test(bare) || bare === "~") return { error: `Refusing to restore over a whole drive or home (${dest}).` };
  return { store, label, dest };
}

/** One line of typed text, no control characters, capped. */
function cleanArg(arg) {
  // eslint-disable-next-line no-control-regex -- stripping control characters is the point
  return String(arg == null ? "" : arg).replace(/[\u0000-\u001f\u007f]/g, " ").trim().slice(0, ARG_MAX);
}

/** Exactly what would run: {bin, args, cwd} or {error}. Pure. */
function plan(verb, arg, { home = process.env.DESK_AW_CWD || os.homedir() } = {}) {
  const spec = AW_VERBS[String(verb || "")];
  if (!spec) return { error: `unknown aw verb ${verb}` };
  const a = cleanArg(arg);
  if (spec.needsArg && !a) return { error: "needs-arg", spec };
  const bad = spec.check ? spec.check(a) : null;
  if (bad) return { error: bad };
  const cwd = spec.cwdFromArg && a ? a : home;
  const out = { bin: spec.bin, args: spec.needsArg ? spec.argv(a) : spec.argv(), cwd, title: spec.title };
  if (spec.timeoutMs) out.timeoutMs = spec.timeoutMs;
  return out;
}

/** The first PATH hit for `bin`, or null. Shims (.cmd/.bat/.ps1) are skipped. */
function resolveBin(bin, { execFile = require("node:child_process").execFile, platform = process.platform } = {}) {
  const finder = platform === "win32" ? "where" : "which";
  return new Promise((resolve) => {
    try {
      execFile(finder, [bin], { timeout: 5000, windowsHide: true }, (error, stdout) => {
        if (error) return resolve(null);
        const hits = String(stdout || "").split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
        const ok = hits.find((h) => !/\.(cmd|bat|ps1)$/i.test(h));
        resolve(ok || null);
      });
    } catch {
      resolve(null);
    }
  });
}

/** Clip output for the bubble: the head is what matters, so keep it. */
function clip(text) {
  // eslint-disable-next-line no-control-regex -- ANSI colour codes off the CLI
  const s = String(text || "").replace(/\r\n/g, "\n").replace(/\u001b\[[0-9;]*m/g, "").trim();
  return s.length > OUTPUT_MAX ? `${s.slice(0, OUTPUT_MAX - 1)}…` : s;
}

/**
 * Run one verb. Resolves {ok, text, code?, missing?, needsArg?}; never rejects.
 */
async function runAw(verb, arg, {
  execFile = require("node:child_process").execFile, platform = process.platform,
  timeoutMs = TIMEOUT_MS, home = process.env.DESK_AW_CWD || os.homedir(), resolve = null,
} = {}) {
  const p = plan(verb, arg, { home });
  if (p.error === "needs-arg") return { ok: false, needsArg: true, text: p.spec.placeholder };
  if (p.error) return { ok: false, text: p.error };
  if (p.timeoutMs) timeoutMs = p.timeoutMs;
  const exe = await (resolve || ((b) => resolveBin(b, { execFile, platform })))(p.bin);
  if (!exe) return { ok: false, missing: true, text: `${p.bin} is not installed on this computer (not on PATH).` };
  return new Promise((done) => {
    try {
      execFile(exe, p.args, {
        cwd: p.cwd, timeout: timeoutMs, windowsHide: true, shell: false, maxBuffer: 1024 * 1024,
        env: { ...process.env, PYTHONIOENCODING: "utf-8", NO_COLOR: "1" },
      }, (error, stdout, stderr) => {
        const out = clip(stdout) || clip(stderr);
        if (error) {
          const timedOut = error.killed || error.signal === "SIGTERM" || error.code === "ETIMEDOUT";
          const why = timedOut ? `${p.bin} timed out after ${Math.round(timeoutMs / 1000)} s` : `${p.bin} failed (${error.code ?? "error"})`;
          return done({ ok: false, code: typeof error.code === "number" ? error.code : null, title: p.title, text: out ? `${why}\n${out}` : why });
        }
        done({ ok: true, code: 0, title: p.title, text: out || `${p.bin}: done (no output).` });
      });
    } catch (error) {
      done({ ok: false, title: p.title, text: `${p.bin} could not start: ${String((error && error.message) || error)}` });
    }
  });
}

/**
 * Probe PATH availability in parallel for the canonical aw* stack binaries.
 */
async function probeAwStack({
  resolve = null,
  execFile = require("node:child_process").execFile,
  platform = process.platform,
} = {}) {
  const find = resolve || ((b) => resolveBin(b, { execFile, platform }));
  const tools = await Promise.all(
    AW_STACK_TOOLS.map(async (entry) => {
      let found = null;
      try {
        found = (await find(entry.bin)) || null;
      } catch {
        found = null;
      }
      const spec = AW_VERBS[entry.verb] || {};
      return {
        id: entry.id,
        bin: entry.bin,
        installed: Boolean(found),
        path: found,
        verb: entry.verb,
        needsArg: Boolean(spec.needsArg),
        title: spec.title || entry.id,
      };
    })
  );
  const installedCount = tools.filter((t) => t.installed).length;
  return { ok: true, installedCount, total: tools.length, tools };
}

module.exports = { AW_VERBS, AW_STACK_TOOLS, TIMEOUT_MS, OUTPUT_MAX, plan, cleanArg, splitArgs, parseRestoreArg, resolveBin, runAw, probeAwStack, clip };
