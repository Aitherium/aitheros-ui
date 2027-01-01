"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");

const {
  DEFAULT_SRE_BASE_URL,
  sanitizeLoopbackBaseUrl,
  checkSelfHealProdGuard,
  translateSreStatusToPills,
  createFairySre,
} = require("./fairy-sre.cjs");
const { createBridgeServer } = require("./bridge-server.cjs");
const { createEncasingShell } = require("./encasing-shell.cjs");

function httpReq({ port, method = "GET", reqPath = "/", headers = {}, body = null }) {
  return new Promise((resolve, reject) => {
    const raw = body != null ? Buffer.from(JSON.stringify(body), "utf8") : null;
    const req = http.request({
      hostname: "127.0.0.1",
      port,
      path: reqPath,
      method,
      headers: {
        Host: `127.0.0.1:${port}`,
        ...(raw ? { "Content-Type": "application/json", "Content-Length": raw.length } : {}),
        ...headers,
      },
    }, (res) => {
      const chunks = [];
      res.on("data", (c) => chunks.push(c));
      res.on("end", () => {
        const text = Buffer.concat(chunks).toString("utf8");
        let json = null;
        try { json = text ? JSON.parse(text) : null; } catch { /* ignore */ }
        resolve({ status: res.statusCode, headers: res.headers, text, json });
      });
    });
    req.on("error", reject);
    if (raw) req.write(raw);
    req.end();
  });
}

test("sanitizeLoopbackBaseUrl accepts loopback and refuses remote hosts (fail-closed)", () => {
  assert.equal(sanitizeLoopbackBaseUrl("http://127.0.0.1:8362/"), "http://127.0.0.1:8362");
  assert.equal(sanitizeLoopbackBaseUrl("http://localhost:8362"), "http://localhost:8362");
  assert.equal(sanitizeLoopbackBaseUrl("http://[::1]:8362"), "http://[::1]:8362");
  assert.throws(() => sanitizeLoopbackBaseUrl("https://evil.example.com"), /non-loopback/);
  assert.throws(() => sanitizeLoopbackBaseUrl("http://10.0.0.5:8362"), /non-loopback/);
  assert.throws(() => sanitizeLoopbackBaseUrl("ftp://127.0.0.1:8362"), /unsupported protocol/);
});

test("translateSreStatusToPills maps awsvc, awcert, awstorage, awlog, awdrift, awnetdiag, and pwsh7/AitherZero", () => {
  const payload = {
    ok: true,
    bricks: {
      awsvc: {
        crash_loops: [{ name: "aither-worker.service", restart_count: 7, crash_loop_reason: "7 restarts in 90s" }],
        oom_cgroups: [{ name: "inference.slice", oom_events: 2 }],
        failed_units: [{ name: "aux-sync.service", state: "failed" }],
      },
      awcert: {
        entries: [
          { target: "internal-api.local", status: "expiring", days_to_expiry: 5 },
          { target: "legacy-edge.local", status: "expired", days_to_expiry: -1 },
        ],
      },
      awstorage: {
        volumes: [
          { mount: "/var/lib/containers", free_percent: 3.4, under_floor: true, reason: "3.4% free (< 5% floor)" },
          { mount: "/home", free_percent: 62.0, ok: true },
        ],
      },
      awlog: {
        status: "degraded",
        regressed: true,
        error_count: 42,
        top_clusters: [{ signature: "ConnectionRefusedError: postgres:5432", unit: "api.service" }],
      },
      awdrift: {
        critical_count: 1,
        items: [{ severity: "critical", target: "/etc/ssh/sshd_config", message: "PermitRootLogin drifted" }],
      },
      awnetdiag: {
        ok: false,
        status: "degraded",
        findings: ["Split-horizon DNS mismatch on internal.local"],
      },
      aitherzero: {
        pwsh_available: true,
        pwsh_version: "7.4.6",
        ready: true,
        scripts_count: 14,
      },
    },
  };

  const { pills, anomalies, readiness, overall } = translateSreStatusToPills(payload);
  assert.equal(overall, "critical");
  assert.equal(readiness.pwsh_available, true);
  assert.equal(readiness.pwsh_version, "7.4.6");
  assert.equal(readiness.scripts_count, 14);

  const domains = new Set(pills.map((p) => p.domain));
  for (const d of ["awsvc", "awcert", "awstorage", "awlog", "awdrift", "awnetdiag", "aitherzero"]) {
    assert.ok(domains.has(d), `expected pill for domain ${d}`);
  }
  assert.ok(anomalies.length >= 8);
  // Highest severity comes first
  assert.equal(pills[0].severity, "critical");
  // Every actionable anomaly pill offers Dry-Run Self-Heal + Inspect in SRE Console
  const crashPill = pills.find((p) => p.id === "sre:awsvc:crash-loop:aither-worker.service");
  assert.ok(crashPill);
  const dryAction = crashPill.actions.find((a) => a.id === "self-heal-dry-run");
  assert.ok(dryAction);
  assert.equal(dryAction.endpoint, "/sre/self-heal");
  assert.equal(dryAction.payload.action, "awsvc_restart");
  assert.equal(dryAction.payload.service, "aither-worker.service");
  assert.equal(dryAction.payload.apply, false);
  assert.equal(dryAction.payload.dry_run, true);
  const inspectAction = crashPill.actions.find((a) => a.id === "inspect-sre-console");
  assert.ok(inspectAction);
  assert.equal(inspectAction.command, "app.sre");
});

test("translateSreStatusToPills consumes exact live /ops/sre/status schema (bricks.aitherzero_pwsh, storage.disk, top-level anomalies)", async () => {
  const liveSchemaPayload = {
    ok: true,
    status: "critical",
    checked_at: "2027-01-01T12:41:00Z",
    host: "awnix0",
    platform: "linux",
    bricks: {
      awsvc: { installed: true, version: "0.1.0", status: "degraded", summary: "1 crash-loop", crash_loops: [{ name: "aither-api.service", restart_count: 4 }], oom_cgroups: [] },
      awstorage: { installed: true, version: "0.10.7", status: "critical", summary: "low disk", disk: { ok: false, path: "/var", total_bytes: 100e9, used_bytes: 97e9, free_bytes: 3e9, free_percent: 3.0 } },
      awcert: { installed: true, version: "0.1.0", status: "degraded", summary: "2 expiring", expiring_soon: 2 },
      awdrift: { installed: true, version: "0.1.0", status: "degraded", summary: "drift detected", drift_score: 60 },
      awpatch: { installed: true, version: "0.2.0", status: "ok", drivers: ["microsec-rules", "config-dropin", "os-pkg", "container-oci", "binary-wheel"], summary: "5 drivers" },
      aitherzero_pwsh: { installed: true, pwsh7_available: true, pwsh_version: "7.4.6", aitherzero_root: "/opt/aitherzero", script_count: 18, playbook_count: 4, status: "ok", summary: "ready" },
    },
    anomalies: [
      { id: "net-01", source: "awnetdiag", severity: "warning", title: "DNS split horizon", detail: "Internal resolver mismatch", recommended_action: "auto" },
    ],
    summary: "Multiple local anomalies",
    last_receipt: null,
  };

  const { pills, readiness, overall } = translateSreStatusToPills(liveSchemaPayload);
  assert.equal(overall, "critical");
  assert.equal(readiness.pwsh_available, true);
  assert.equal(readiness.pwsh_version, "7.4.6");
  assert.equal(readiness.script_count, 18);
  assert.equal(readiness.playbook_count, 4);
  assert.equal(readiness.aitherzero_root, "/opt/aitherzero");

  assert.ok(pills.some((p) => p.domain === "awstorage" && p.severity === "critical" && p.target === "/var"));
  assert.ok(pills.some((p) => p.domain === "awcert" && p.severity === "high"));
  assert.ok(pills.some((p) => p.domain === "awdrift" && p.severity === "critical"));
  assert.ok(pills.some((p) => p.domain === "awnetdiag" && p.id === "sre:anomaly:net-01"));
  assert.ok(pills.some((p) => p.domain === "aitherzero" && p.badge === "OK"));

  // Verify self-heal forwards canonical action + service + script_number
  const sent = [];
  const sre = createFairySre({
    readToken: () => "tok",
    fetchImpl: async (_url, init) => {
      sent.push(JSON.parse(init.body));
      return { ok: true, status: 200, json: async () => ({ ok: true, status: "dry_run" }) };
    },
  });
  await sre.runSelfHeal({ action: "service_restart", service: "aither-api.service", target: "local" });
  assert.equal(sent[0].action, "awsvc_restart");
  assert.equal(sent[0].service, "aither-api.service");
});

test("createFairySre degrades silently when offline (zero exceptions, zero popup/speech spam)", async () => {
  const sre = createFairySre({
    baseUrl: DEFAULT_SRE_BASE_URL,
    fetchImpl: async () => { throw new Error("ECONNREFUSED"); },
    readToken: () => "tok-123",
  });
  const snap = await sre.poll({ fresh: true });
  assert.equal(snap.ok, false);
  assert.equal(snap.reachable, false);
  assert.equal(snap.status, "offline");
  assert.deepEqual(snap.pills, []);
  assert.equal(snap.notify, false);
  assert.equal(snap.speak, false);
});

test("createFairySre deduplicates repeated anomalies and suppresses speech spam", async () => {
  let clock = 1_700_000_000_000;
  let mode = "crash";
  const changes = [];
  const sre = createFairySre({
    now: () => clock,
    cooldownMs: 10 * 60_000,
    readToken: () => "tok-test",
    onStateChange: (s) => changes.push(s.signature),
    fetchImpl: async () => ({
      ok: true,
      status: 200,
      json: async () => {
        if (mode === "healthy") return { ok: true, bricks: { awsvc: { crash_loops: [] } } };
        return {
          ok: true,
          bricks: {
            awsvc: { crash_loops: [{ name: "veil.service", restart_count: 5 }] },
          },
        };
      },
    }),
  });

  // Poll 1: newly raised critical -> notify: true, speak: false
  const s1 = await sre.poll({ fresh: true });
  assert.equal(s1.ok, true);
  assert.equal(s1.notify, true);
  assert.equal(s1.speak, false);
  assert.equal(s1.newly_raised.length, 1);
  assert.equal(changes.length, 1);

  // Poll 2 (1 min later, identical anomaly): deduplicated -> notify: false, newly_raised: []
  clock += 60_000;
  const s2 = await sre.poll({ fresh: true });
  assert.equal(s2.ok, true);
  assert.equal(s2.notify, false);
  assert.equal(s2.speak, false);
  assert.equal(s2.newly_raised.length, 0);
  assert.equal(changes.length, 1);

  // Poll 3: anomaly resolves -> healthy, clears dedupe state
  mode = "healthy";
  clock += 60_000;
  const s3 = await sre.poll({ fresh: true });
  assert.equal(s3.overall, "healthy");
  assert.equal(s3.notify, false);
  assert.equal(changes.length, 2);

  // Poll 4: anomaly recurs after resolution -> treated as newly raised again
  mode = "crash";
  clock += 60_000;
  const s4 = await sre.poll({ fresh: true });
  assert.equal(s4.notify, true);
  assert.equal(s4.newly_raised.length, 1);
});

test("runSelfHeal enforces dry-run default and fail-closed awdecide prod approval guard", async () => {
  const forwarded = [];
  const sre = createFairySre({
    readToken: () => "secret-tok",
    fetchImpl: async (url, init) => {
      forwarded.push({ url, method: init.method, auth: init.headers.Authorization, body: JSON.parse(init.body) });
      return { ok: true, status: 200, json: async () => ({ ok: true, status: "executed" }) };
    },
  });

  // 1. Dry-run default even on prod target is allowed to preview
  const dry = await sre.runSelfHeal({ action: "service_restart", target: "prod-node-01" });
  assert.equal(dry.ok, true);
  assert.equal(dry.dry_run, true);
  assert.equal(forwarded.length, 1);
  assert.equal(forwarded[0].auth, "Bearer secret-tok");
  assert.equal(forwarded[0].body.apply, false);
  assert.equal(forwarded[0].body.dry_run, true);

  // 2. Live prod without approval_card_id fails CLOSED locally without calling fetch!
  const blocked = await sre.runSelfHeal({
    action: "service_restart",
    target: "prod-node-01",
    apply: true,
    include_prod: true,
    prod_approved: true,
    approval_card_id: "",
  });
  assert.equal(blocked.ok, false);
  assert.equal(blocked.status, "awaiting_prod_approval");
  assert.equal(blocked.approval_required, true);
  assert.equal(forwarded.length, 1); // fetch NOT called!

  // 3. Live prod with explicit include_prod + prod_approved + approval_card_id succeeds
  const approved = await sre.runSelfHeal({
    action: "service_restart",
    target: "prod-node-01",
    apply: true,
    include_prod: true,
    prod_approved: true,
    approval_card_id: "d-prod-99",
  });
  assert.equal(approved.ok, true);
  assert.equal(approved.dry_run, false);
  assert.equal(forwarded.length, 2);
  assert.equal(forwarded[1].body.apply, true);
  assert.equal(forwarded[1].body.approval_card_id, "d-prod-99");

  // Direct guard helper check
  assert.equal(checkSelfHealProdGuard({ apply: true, targets: ["production-api"] }).allowed, false);
  assert.equal(checkSelfHealProdGuard({ apply: true, targets: ["local-api"] }).allowed, true);
});

test("bridge-server wires GET /sre/status (read-only) and POST /sre/self-heal (bearer + prod guard)", async () => {
  // Without handler -> 404 (isolation)
  const bare = createBridgeServer({ port: 0, onEvent: () => {}, bridgeToken: "bridge-tok" });
  const bareAddr = await bare.listen();
  try {
    const r404 = await httpReq({ port: bareAddr.port, reqPath: "/sre/status" });
    assert.equal(r404.status, 404);
  } finally {
    await bare.close();
  }

  // With wired fairy-sre handler
  const sre = createFairySre({
    readToken: () => "harness-tok",
    fetchImpl: async (url, init) => {
      if (url.endsWith("/ops/sre/status")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            ok: true,
            bricks: { awstorage: { ok: false, path: "/var", free_percent: 2.5 } },
          }),
        };
      }
      const parsed = JSON.parse(init.body);
      return { ok: true, status: 200, json: async () => ({ ok: true, status: parsed.apply ? "applied" : "dry_run" }) };
    },
  });

  const srv = createBridgeServer({
    port: 0,
    onEvent: () => {},
    bridgeToken: "bridge-tok",
    sreHandler: (op, opts) => (op === "self-heal" ? sre.runSelfHeal(opts) : sre.getStatus(opts)),
  });
  const addr = await srv.listen();
  try {
    // Foreign origin refused
    const badOrigin = await httpReq({
      port: addr.port,
      reqPath: "/sre/status",
      headers: { Origin: "https://evil.example.com" },
    });
    assert.equal(badOrigin.status, 403);

    // GET /sre/status returns translated pills
    const st = await httpReq({ port: addr.port, reqPath: "/sre/status?fresh=1" });
    assert.equal(st.status, 200);
    assert.equal(st.json.ok, true);
    assert.equal(st.json.overall, "critical");
    assert.equal(st.json.pills[0].domain, "awstorage");

    // POST /sre/self-heal without bearer -> 401
    const noAuth = await httpReq({
      port: addr.port,
      method: "POST",
      reqPath: "/sre/self-heal",
      body: { action: "storage_sweep", target: "/var" },
    });
    assert.equal(noAuth.status, 401);

    // POST /sre/self-heal unapproved prod with bearer -> 403
    const prodDenied = await httpReq({
      port: addr.port,
      method: "POST",
      reqPath: "/sre/self-heal",
      headers: { Authorization: "Bearer bridge-tok" },
      body: { action: "storage_sweep", target: "prod-node-01", apply: true },
    });
    assert.equal(prodDenied.status, 403);
    assert.equal(prodDenied.json.status, "awaiting_prod_approval");

    // POST /sre/self-heal dry-run with bearer -> 200
    const okDry = await httpReq({
      port: addr.port,
      method: "POST",
      reqPath: "/sre/self-heal",
      headers: { Authorization: "Bearer bridge-tok" },
      body: { action: "storage_sweep", target: "/var", apply: false },
    });
    assert.equal(okDry.status, 200);
    assert.equal(okDry.json.ok, true);
    assert.equal(okDry.json.dry_run, true);
  } finally {
    await srv.close();
  }
});

test("encasing-shell Rolodex v16 migration adds adminOnly sre-console and dispatches app.sre locally", async () => {
  const { EventEmitter } = require("node:events");
  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), "aither-sre-rolodex-"));
  const aitherDir = path.join(tmpHome, ".aither");
  fs.mkdirSync(aitherDir, { recursive: true });
  const rolodexPath = path.join(aitherDir, "rolodex.json");
  const statePath = path.join(aitherDir, "encasing-shell-state.json");

  // Seed legacy v15 rolodex without sre-console
  fs.writeFileSync(rolodexPath, JSON.stringify({
    version: 15,
    items: [
      { id: "microsec", title: "Aither MicroSec", subtitle: "SOC", kind: "app", target: "microsec", deck: "Ops", favorite: true, openMode: "window", order: 0 },
    ],
  }), "utf8");

  const openedUrls = [];
  const launcherCalls = [];
  const ipcHandlers = new Map();
  class FakeView {
    constructor() {
      this.webContents = {
        loadURL: (u) => { openedUrls.push(u); return Promise.resolve(); },
        on() {},
        setWindowOpenHandler() {},
        send() {},
        isDestroyed: () => false,
        getURL: () => openedUrls[openedUrls.length - 1] || "",
      };
    }
    setBounds() {}
  }
  class FakeWin extends EventEmitter {
    constructor(opts) {
      super();
      this.opts = opts;
      this.contentView = { addChildView() {}, removeChildView() {} };
      this.webContents = {
        executeJavaScript: () => Promise.resolve(),
        loadFile: () => Promise.resolve(),
        loadURL: (u) => { openedUrls.push(u); return Promise.resolve(); },
        on() {},
        send() {},
        isDestroyed: () => false,
        setWindowOpenHandler() {},
      };
    }
    show() {}
    hide() {}
    focus() {}
    setTitle() {}
    loadFile() { return Promise.resolve(); }
    close() { this.emit("closed"); }
    destroy() {}
    setBounds() {}
    getBounds() { return { x: 0, y: 0, width: 1360, height: 880 }; }
    getContentBounds() { return { x: 0, y: 0, width: 1360, height: 880 }; }
    isDestroyed() { return false; }
    isVisible() { return true; }
    isMinimized() { return false; }
    restore() {}
  }

  const sh = createEncasingShell({
    platform: "win32",
    homeDir: tmpHome,
    statePath,
    openUrl: (u) => openedUrls.push(u),
    loadLauncher: (name) => ({
      ensureMissionControlUrl: async ({ route, fallbackUrl } = {}) => {
        launcherCalls.push({ name, route, fallbackUrl });
        return fallbackUrl;
      },
    }),
    electron: {
      BrowserWindow: FakeWin,
      WebContentsView: FakeView,
      ipcMain: { on() {}, handle(ch, fn) { ipcHandlers.set(ch, fn); } },
      screen: {
        getPrimaryDisplay: () => ({ workArea: { x: 0, y: 0, width: 1600, height: 900 } }),
        getDisplayNearestPoint: () => ({ workArea: { x: 0, y: 0, width: 1600, height: 900 } }),
        getCursorScreenPoint: () => ({ x: 800, y: 450 }),
      },
      shell: { openExternal: (u) => openedUrls.push(u) },
    },
  });

  try {
    // Trigger rolodex launch for sre-console (dispatches app.sre)
    sh.dispatchAction("rolodex.launch", { kind: "app", target: "sre" });
    await new Promise((r) => setTimeout(r, 40));

    // Verify local Mission Control ?view=sre launched cleanly
    assert.ok(launcherCalls.some((c) => c.name === "mission-control-desktop.cjs"), "must invoke mission-control-desktop.cjs");
    assert.ok(openedUrls.some((u) => /127\.0\.0\.1:9446\/\?view=sre/.test(u)), `expected local /?view=sre URL, got ${JSON.stringify(openedUrls)}`);

    // Verify v15 -> v16 Rolodex migration adds adminOnly sre-console and persists v16
    const getRolodex = ipcHandlers.get("aither-shell:rolodex-get");
    assert.equal(typeof getRolodex, "function", "aither-shell:rolodex-get IPC handler must exist");
    const res = await getRolodex();
    assert.ok(Array.isArray(res.items));
    const sreItem = res.items.find((it) => it.id === "sre-console");
    assert.ok(sreItem, "migrated rolodex must include sre-console");
    assert.equal(sreItem.adminOnly, true);
    assert.equal(sreItem.target, "sre");
    const persisted = JSON.parse(fs.readFileSync(rolodexPath, "utf8"));
    assert.equal(persisted.version, 16);
    assert.ok(persisted.items.some((it) => it.id === "sre-console"));
  } finally {
    await sh.shutdown();
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
});
