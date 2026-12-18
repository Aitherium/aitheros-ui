"use strict";

/**
 * social-automation.cjs -- local X feed engagement, posting, and GrokBot bridge
 * for awdesk (drives AitherOS `lib.social.x_automation_cli` over execFile + stdin JSON).
 *
 * Security invariants:
 *   - Prompts, post text, and webhook payloads pass strictly over stdin JSON, never argv.
 *   - `dry_run` defaults to true on engage/post unless the caller explicitly passes `dry_run: false`.
 *   - Pure Node (no Electron dependency); execFile is injectable for unit tests.
 */

const { execFile: defaultExecFile } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const ALLOWED_ACTIONS = new Set([
  "status",
  "engage",
  "compose",
  "post",
  "grok-status",
  "grok-research",
  "grok-ask",
  "grok-webhook",
  "grok-inbound",
  "grok-config",
]);

function resolveAitherOsPythonRoot({ env = process.env, home = os.homedir(), exists = fs.existsSync } = {}) {
  const candidates = [];
  if (env.AITHEROS_PYTHON_ROOT) candidates.push(String(env.AITHEROS_PYTHON_ROOT));
  if (env.AITHEROS_ROOT) {
    candidates.push(path.join(String(env.AITHEROS_ROOT), "AitherOS"));
    candidates.push(String(env.AITHEROS_ROOT));
  }
  candidates.push(
    path.join(home, "dev", "AitherOS", "AitherOS"),
    path.join(home, "AitherOS", "AitherOS"),
    "/opt/aitheros/AitherOS",
    "/var/opt/aitheros/AitherOS",
  );
  for (const dir of candidates) {
    if (dir && exists(path.join(dir, "lib", "social", "x_automation_cli.py"))) {
      return dir;
    }
  }
  return null;
}

function resolvePythonBin({ env = process.env, platform = process.platform, exists = fs.existsSync } = {}) {
  if (env.AITHER_SOCIAL_PYTHON) return String(env.AITHER_SOCIAL_PYTHON);
  if (platform !== "win32" && exists("/usr/bin/python3")) return "/usr/bin/python3";
  return platform === "win32" ? "python" : "python3";
}

function parseCliJson(stdout) {
  const text = String(stdout || "").trim();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    const idx = text.lastIndexOf("\n{");
    if (idx >= 0) {
      try {
        return JSON.parse(text.slice(idx + 1));
      } catch {
        return null;
      }
    }
    return null;
  }
}

function createSocialAutomation({
  execFile = defaultExecFile,
  env = process.env,
  home = os.homedir(),
  platform = process.platform,
  timeoutMs = 90_000,
  pyRoot: injectedPyRoot = null,
} = {}) {
  function run(action, payload = {}, customTimeoutMs = timeoutMs) {
    const act = String(action || "").trim().toLowerCase();
    if (!ALLOWED_ACTIONS.has(act)) {
      return Promise.resolve({ ok: false, error: `unknown social automation action: ${act}` });
    }
    const pyRoot = injectedPyRoot || resolveAitherOsPythonRoot({ env, home });
    if (!pyRoot) {
      return Promise.resolve({
        ok: false,
        error: "AitherOS social module not found on this machine (expected ~/dev/AitherOS/AitherOS/lib/social/x_automation_cli.py)",
      });
    }
    const pyBin = resolvePythonBin({ env, platform });
    const childEnv = {
      ...env,
      PYTHONPATH: env.PYTHONPATH ? `${pyRoot}${path.delimiter}${env.PYTHONPATH}` : pyRoot,
    };
    const input = JSON.stringify(payload && typeof payload === "object" ? payload : {});
    return new Promise((resolve) => {
      const child = execFile(
        pyBin,
        ["-m", "lib.social.x_automation_cli", act],
        {
          cwd: pyRoot,
          env: childEnv,
          windowsHide: true,
          timeout: customTimeoutMs,
          maxBuffer: 2 * 1024 * 1024,
        },
        (err, stdout, stderr) => {
          const parsed = parseCliJson(stdout);
          if (parsed && typeof parsed === "object") {
            resolve(parsed);
            return;
          }
          resolve({
            ok: false,
            error: String(
              (stderr && stderr.trim().split(/\r?\n/).pop())
              || (err && err.message)
              || "x_automation_cli returned no JSON",
            ).slice(0, 300),
          });
        },
      );
      if (child && child.stdin) {
        try {
          child.stdin.end(input);
        } catch { /* ignore */ }
      }
    });
  }

  return {
    run,
    status: (opts = {}) => run("status", opts, 20_000),
    engage: (opts = {}) => run("engage", { dry_run: true, ...opts }, 120_000),
    compose: (opts = {}) => run("compose", opts, 60_000),
    post: (opts = {}) => run("post", { dry_run: true, ...opts }, 90_000),
    grokStatus: () => run("grok-status", {}, 15_000),
    grokResearch: (opts = {}) => run("grok-research", opts, 60_000),
    grokAsk: (opts = {}) => run("grok-ask", opts, 60_000),
    grokWebhook: (opts = {}) => run("grok-webhook", opts, 30_000),
    grokInbound: (payload = {}, signature = "", expectedSecret = "") =>
      run("grok-inbound", { payload, signature, expected_secret: expectedSecret }, 60_000),
    grokConfig: (opts = {}) => run("grok-config", opts, 15_000),
  };
}

module.exports = {
  ALLOWED_ACTIONS,
  createSocialAutomation,
  parseCliJson,
  resolveAitherOsPythonRoot,
  resolvePythonBin,
};
