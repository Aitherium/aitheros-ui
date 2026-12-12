"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const preload = require("./awcopilot-preload.cjs");

function createMockDom() {
  const byId = new Map();
  function makeEl(tag) {
    const attrs = new Map();
    const listeners = new Map();
    const children = [];
    let idVal = "";
    const el = {
      tagName: String(tag || "div").toUpperCase(),
      style: {},
      textContent: "",
      type: "",
      title: "",
      children,
      get id() { return idVal; },
      set id(v) {
        if (idVal) byId.delete(idVal);
        idVal = String(v || "");
        if (idVal) byId.set(idVal, el);
      },
      setAttribute(k, v) {
        attrs.set(k, String(v));
        if (k === "id") el.id = v;
        if (k === "style") {
          for (const part of String(v).split(";")) {
            const idx = part.indexOf(":");
            if (idx > 0) {
              const prop = part.slice(0, idx).trim();
              const val = part.slice(idx + 1).trim();
              el.style[prop] = val;
            }
          }
        }
      },
      getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
      appendChild(child) { children.push(child); return child; },
      prepend(child) { children.unshift(child); return child; },
      addEventListener(ev, fn) {
        if (!listeners.has(ev)) listeners.set(ev, []);
        listeners.get(ev).push(fn);
      },
      async click() {
        for (const fn of (listeners.get("click") || [])) {
          await fn({ target: el });
        }
      },
    };
    return el;
  }
  const body = makeEl("body");
  const document = {
    body,
    createElement: makeEl,
    getElementById: (id) => byId.get(id) || null,
  };
  return { document, byId };
}

test("IPC_CHANNELS exposes exact expected channel names", () => {
  assert.deepEqual(preload.IPC_CHANNELS, {
    run: "aither-shell:run",
    deskSession: "aither-shell:desk-session",
    harnessToken: "aither-shell:awcopilot-harness-token",
    harnessHealth: "aither-shell:harness-health",
    harnessSessions: "aither-shell:harness-sessions",
    harnessSwarms: "aither-shell:harness-swarms",
    harnessSpawn: "aither-shell:harness-spawn",
    harnessSteer: "aither-shell:harness-steer",
    harnessInterrupt: "aither-shell:harness-interrupt",
    harnessEvents: "aither-shell:harness-events",
    awStackProbe: "aither-shell:aw-stack-probe",
    awVerb: "aither-shell:aw-verb",
  });
});

test("createAitherShellBridge wires all existing and new IPC methods with normalized payloads", async () => {
  const sent = [];
  const invoked = [];
  const ipc = {
    send(channel, payload) { sent.push([channel, payload]); },
    async invoke(channel, payload) {
      invoked.push([channel, payload]);
      if (channel === "aither-shell:desk-session") return { user: "alex" };
      if (channel === "aither-shell:awcopilot-harness-token") return { ok: true, token: "tok_123" };
      return { ok: true, channel, payload };
    },
  };

  const api = preload.createAitherShellBridge(ipc);

  api.run("shell.harness", { tab: "sessions" });
  assert.deepEqual(sent, [["aither-shell:run", { cmd: "shell.harness", arg: { tab: "sessions" } }]]);

  assert.deepEqual(await api.deskSession(), { user: "alex" });
  assert.equal(await api.harnessToken(), "tok_123");

  await api.getHarnessHealth();
  await api.listHarnessSessions();
  await api.listSwarms();
  await api.spawnHarnessSession({ harness: "awdk", cwd: "D:/repo" });
  await api.spawnHarnessSession();
  await api.steerHarnessSession("sess-1", "run tests");
  await api.steerHarnessSession("sess-1", "run tests", "awsh-remote");
  await api.interruptHarnessSession("sess-1");
  await api.interruptHarnessSession("sess-1", "awsh-remote");
  await api.pollHarnessEvents("sess-1");
  await api.pollHarnessEvents("sess-1", 42, "awsh-remote");
  await api.probeAwStack();
  await api.runAwVerb("aw-doctor");
  await api.runAwVerb("aw-git", "D:/aitheros-ui");

  assert.deepEqual(invoked, [
    ["aither-shell:desk-session", undefined],
    ["aither-shell:awcopilot-harness-token", undefined],
    ["aither-shell:harness-health", undefined],
    ["aither-shell:harness-sessions", undefined],
    ["aither-shell:harness-swarms", undefined],
    ["aither-shell:harness-spawn", { harness: "awdk", cwd: "D:/repo" }],
    ["aither-shell:harness-spawn", {}],
    ["aither-shell:harness-steer", { sessionId: "sess-1", text: "run tests" }],
    ["aither-shell:harness-steer", { sessionId: "sess-1", text: "run tests", daemon: "awsh-remote" }],
    ["aither-shell:harness-interrupt", { sessionId: "sess-1" }],
    ["aither-shell:harness-interrupt", { sessionId: "sess-1", daemon: "awsh-remote" }],
    ["aither-shell:harness-events", { sessionId: "sess-1", since: 0 }],
    ["aither-shell:harness-events", { sessionId: "sess-1", since: 42, daemon: "awsh-remote" }],
    ["aither-shell:aw-stack-probe", undefined],
    ["aither-shell:aw-verb", { verb: "aw-doctor", arg: "" }],
    ["aither-shell:aw-verb", { verb: "aw-git", arg: "D:/aitheros-ui" }],
  ]);
});

test("fetchDeskSession and fetchHarnessToken fail safely on IPC errors", async () => {
  const brokenIpc = {
    async invoke() { throw new Error("ipc down"); },
  };
  assert.deepEqual(await preload.fetchDeskSession(brokenIpc), {});
  assert.equal(await preload.fetchHarnessToken(brokenIpc), "");

  const nonOkIpc = {
    async invoke() { return { ok: false, token: "should-ignore" }; },
  };
  assert.equal(await preload.fetchHarnessToken(nonOkIpc), "");
});

test("installAwcopilotShim sets __AWCOPILOT_DESK_BRIDGE__, seeds token, and shims chrome.identity & chrome.tabs", async () => {
  const stored = {};
  const sandbox = {
    window: {
      aitherShell: {
        deskSession: async () => ({ signedIn: true, email: "u@aitherium.com" }),
        harnessToken: async () => "awc_secret_token",
      },
      chrome: {
        storage: {
          local: {
            get(key, cb) { cb({ [key]: stored[key] }); },
            set(obj, cb) { Object.assign(stored, obj); cb(); },
          },
          onChanged: { addListener() {} },
        },
      },
      open() {},
    },
    setTimeout,
  };
  vm.createContext(sandbox);
  vm.runInContext(`(${preload.installAwcopilotShim.toString()})();`, sandbox);
  await new Promise((r) => setTimeout(r, 10));

  assert.deepEqual({ ...sandbox.window.__AWCOPILOT_DESK_BRIDGE__ }, {
    version: 2,
    harness: true,
    awStack: true,
  });
  assert.equal(stored.awc_harness_token, "awc_secret_token");
  assert.equal(typeof sandbox.window.chrome.identity.getRedirectURL, "function");
  assert.equal(typeof sandbox.window.chrome.identity.launchWebAuthFlow, "function");
  assert.deepEqual(await sandbox.window.chrome.identity.aitherDeskSession(), {
    signedIn: true,
    email: "u@aitherium.com",
  });
  assert.equal(typeof sandbox.window.chrome.tabs.query, "function");
  assert.equal(typeof sandbox.window.chrome.tabs.create, "function");
});

test("formatAwshPillState and formatAwVerbResult handle online/offline and verb responses", () => {
  assert.deepEqual(preload.formatAwshPillState({ ok: true }, [{ id: "1" }, { id: "2" }]), {
    online: true,
    count: 2,
    label: "● awsh 2",
  });
  assert.deepEqual(preload.formatAwshPillState({ status: "ok" }, { sessions: [{ id: "1" }] }), {
    online: true,
    count: 1,
    label: "● awsh 1",
  });
  assert.deepEqual(preload.formatAwshPillState({ ok: false }, [{ id: "1" }]), {
    online: false,
    count: 0,
    label: "○ awsh",
  });
  assert.deepEqual(preload.formatAwshPillState(null, null), {
    online: false,
    count: 0,
    label: "○ awsh",
  });

  assert.deepEqual(preload.formatAwVerbResult("awgit", { ok: true, title: "Git state", text: "main clean" }), {
    ok: true,
    title: "Git state",
    text: "main clean",
  });
  assert.deepEqual(preload.formatAwVerbResult("adk doctor", { ok: false, error: "adk not found" }), {
    ok: false,
    title: "adk doctor",
    text: "adk not found",
  });
  assert.equal(preload.formatAwVerbResult("awnode", null).ok, false);
});

test("installDragGrip renders awsh pill, collapsible aw* stack strip, toast, and wires all actions", async () => {
  const { document, byId } = createMockDom();
  const runs = [];
  const verbs = [];
  const mockShell = {
    run(cmd, arg) { runs.push([cmd, arg]); },
    async getHarnessHealth() { return { ok: true }; },
    async listHarnessSessions() { return { sessions: [{ id: "s1" }, { id: "s2" }, { id: "s3" }] }; },
    async runAwVerb(verb, arg) {
      verbs.push([verb, arg]);
      return { ok: true, title: verb, text: `${verb} healthy` };
    },
  };

  const handle = preload.installDragGrip({ document, window: { aitherShell: mockShell }, shell: mockShell, pollMs: 0 });
  assert.ok(handle, "installDragGrip should return control handles");

  // Wait for initial awsh pill poll
  await handle.refreshAwshPill();
  assert.equal(byId.get("aither-desk-grip-awsh").textContent, "● awsh 3");

  // Clicking awsh pill opens Harness cockpit
  await byId.get("aither-desk-grip-awsh").click();
  assert.deepEqual(runs[0], ["shell.harness", undefined]);

  // Clicking close button still hides sidecar
  await byId.get("aither-desk-grip-close").click();
  assert.deepEqual(runs[1], ["shell.sidecar-close", undefined]);

  // Toggling aw* Stack strip shows/hides #aither-desk-awstack-bar
  const stackBar = byId.get("aither-desk-awstack-bar");
  const awstackBtn = byId.get("aither-desk-grip-awstack");
  assert.equal(stackBar.style.display, "none");
  assert.equal(awstackBtn.getAttribute("aria-expanded"), "false");

  await awstackBtn.click();
  assert.equal(stackBar.style.display, "flex");
  assert.equal(awstackBtn.getAttribute("aria-expanded"), "true");

  // Verify all 6 quick-action buttons exist and work
  for (const id of ["adk-doctor", "awgit", "awsettings", "awtunnel", "awnode", "harness"]) {
    assert.ok(byId.get(`aither-desk-awstack-btn-${id}`), `expected button for ${id}`);
  }

  // Click a verb button -> runs runAwVerb and displays output in toast
  await byId.get("aither-desk-awstack-btn-adk-doctor").click();
  assert.deepEqual(verbs, [["aw-doctor", ""]]);
  assert.equal(byId.get("aither-desk-awstack-toast").style.display, "block");
  assert.equal(byId.get("aither-desk-awstack-toast-body").textContent, "aw-doctor healthy");

  // Dismiss toast
  await byId.get("aither-desk-awstack-toast-close").click();
  assert.equal(byId.get("aither-desk-awstack-toast").style.display, "none");

  // Click Harness button inside strip
  await byId.get("aither-desk-awstack-btn-harness").click();
  assert.deepEqual(runs[2], ["shell.harness", undefined]);
});

test("MV3 CSP & Electron executeInMainWorld conventions are preserved", () => {
  const src = fs.readFileSync(path.join(__dirname, "awcopilot-preload.cjs"), "utf8");
  assert.equal(/onclick\s*=/i.test(src), false, "must not use inline onclick= attributes (MV3 CSP)");
  assert.match(src, /executeInMainWorld\(\{\s*func:\s*installAwcopilotShim,\s*args:\s*\[\]\s*\}\)/);
  assert.ok(src.includes('HARNESS_KEY = "awc_harness_token"'));
});
