"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");

const business = require("./business-flavor.cjs");
const { businessHandlers, fromBusinessPage } = require("./business-window.cjs");
const internal = require("./browser-internal.cjs");
const { createBridgeServer } = require("./bridge-server.cjs");

function mkTmp() {
  return fs.mkdtempSync(path.join(os.tmpdir(), "awdesk-biz-"));
}

test("aither://business is registered in PANES, has strict CSP, preload fence & page script", () => {
  const route = internal.resolveRequest("aither://business/");
  assert.equal(route.type, "file");
  assert.equal(path.basename(route.file), "business.html");
  assert.equal(internal.preloadForUrl("aither://business/"), "business-preload.cjs");

  const html = fs.readFileSync(route.file, "utf8");
  assert.match(html, /Aither Business Desk/);
  assert.match(html, /script-src file:/);
  assert.match(html, /<script src="business-page\.js"><\/script>/);
  assert.equal(/<script(?![^>]*\bsrc=)[^>]*>/i.test(html), false, "zero inline script tags");

  assert.equal(fromBusinessPage({ getURL: () => "aither://business/" }), true);
  assert.equal(fromBusinessPage({ getURL: () => "https://evil.test/" }), false);
  assert.equal(fromBusinessPage({ getURL: () => "aither://settings/" }), false);
});

test("hardware-adaptive AitherCore ladder, atomic config, and .WORKFORCE twin plans", () => {
  const home = mkTmp();
  try {
    const mid = business.selectLocalModelPosture({ ramGb: 32, vramGb: 12, gpuName: "RTX 5070" });
    assert.equal(mid.can_run_local, true);
    assert.equal(mid.model.id, "aithercore-14b-spine-v2.1");
    assert.equal(mid.lora_cartridge, "aithercore/business-ops");

    const low = business.selectLocalModelPosture({ ramGb: 4, vramGb: 0 });
    assert.equal(low.can_run_local, false);
    assert.equal(low.recommended_hosting, "aitherium_managed_cloud");

    const cfg = business.configureBusiness(
      {
        business_name: "Harbor Accounting",
        privacy_mode: "sovereign",
        hosting_platform: "office_box_awnix",
        team_seats: 10,
      },
      { aitherHome: home },
    );
    assert.equal(cfg.config.workspace_slug, "harbor-accounting");
    assert.equal(cfg.cloud_egress_bytes, 0);
    assert.equal(cfg.workspaces.openaw_org.aitherone_workspace, "https://www.openaw.org/one?project=harbor-accounting");
    assert.equal(cfg.claude_savings.monthly_savings_usd, 151);

    assert.equal(business.isBusinessFlavorActive({ AWDESK_FLAVOR: "business" }, [], home), true);
    assert.equal(business.isBusinessFlavorActive({}, [], home), true);

    const plan = business.buildTwinDeploymentPlan({
      platformId: "self_hosted_cloud",
      businessName: "Harbor Accounting",
      cloudProvider: "hetzner",
    });
    assert.equal(plan.zero_anthropic, true);
    assert.equal(plan.workforce_twins.department_count, 7);
    assert.ok(plan.workforce_twins.required_packs.includes("smb-invoicing"));
  } finally {
    fs.rmSync(home, { recursive: true, force: true });
  }
});

test("local Claude migration redacts Anthropic keys & SSNs with 0 bytes cloud egress", () => {
  const home = mkTmp();
  try {
    const fakeKey = "sk-ant-" + "MigrationSecret123456";
    const fakeSsn = "987-65-4321";
    const res = business.migrateClaudeInline(
      {
        business_name: "Oakridge Clinic",
        projects: [
          {
            name: "Patient Intake",
            description: `Never share ${fakeKey} or SSN ${fakeSsn}.`,
            prompt_template: "Respond warmly and clearly.",
          },
        ],
        desktop_config: {
          mcpServers: {
            billing: { command: "node", args: ["server.js"], env: { BILLING_API_KEY: "raw-secret" } },
          },
        },
        claude_md: "# Clinic Rules\nRequire approval before sending statements.\n",
      },
      { aitherHome: home },
    );

    assert.equal(res.ok, true);
    assert.equal(res.cloud_egress_bytes, 0);
    assert.equal(res.projects_imported, 1);
    assert.equal(res.mcp_connectors_imported, 1);
    assert.ok(res.secrets_redacted >= 3);

    const projMd = fs.readFileSync(
      path.join(home, "company-brain", "imported-from-claude", "proposals_and_sops", "project-patient-intake.md"),
      "utf8",
    );
    assert.equal(projMd.includes(fakeKey), false);
    assert.equal(projMd.includes(fakeSsn), false);
    assert.match(projMd, /\[REDACTED:anthropic_key\]/);
    assert.match(projMd, /\[REDACTED:ssn\]/);

    const mcp = JSON.parse(fs.readFileSync(res.mcp_bridge_path, "utf8"));
    assert.match(mcp.connectors[0].env.BILLING_API_KEY, /^vault:aither-secrets\//);
  } finally {
    fs.rmSync(home, { recursive: true, force: true });
  }
});

test("business-window IPC handlers enforce aither://business origin guard", () => {
  const home = mkTmp();
  try {
    const handlers = businessHandlers({ aitherHome: home });
    assert.throws(
      () => handlers["desk:business-status"]({ sender: { getURL: () => "https://evil.test/" } }),
      /forbidden/,
    );
    const ok = handlers["desk:business-status"]({ sender: { getURL: () => "aither://business/" } });
    assert.equal(ok.ok, true);
    assert.equal(ok.flavor_id, "business-desk");
  } finally {
    fs.rmSync(home, { recursive: true, force: true });
  }
});

test("bridge-server /business/* serves status, enforces bearer on POST, and rejects untrusted origins", async () => {
  const home = mkTmp();
  const token = "test-biz-bearer-1234";
  const bridge = createBridgeServer({ port: 0, bridgeToken: token, businessAitherHome: home });
  const address = await bridge.listen();
  const base = `http://127.0.0.1:${address.port}`;
  try {
    // 1. GET /business/status succeeds on loopback
    const rStatus = await fetch(`${base}/business/status?ram_gb=32&vram_gb=12`);
    assert.equal(rStatus.status, 200);
    const st = await rStatus.json();
    assert.equal(st.ok, true);
    assert.equal(st.local_model_posture.model.id, "aithercore-14b-spine-v2.1");

    // 2. Untrusted origin rejected 403
    const rEvil = await fetch(`${base}/business/status`, { headers: { origin: "https://evil.example" } });
    assert.equal(rEvil.status, 403);

    // 3. POST /business/configure without bearer rejected 401
    const rNoAuth = await fetch(`${base}/business/configure`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ business_name: "Blocked" }),
    });
    assert.equal(rNoAuth.status, 401);

    // 4. POST /business/configure with bearer persists cleanly
    const rCfg = await fetch(`${base}/business/configure`, {
      method: "POST",
      headers: { "content-type": "application/json", authorization: `Bearer ${token}` },
      body: JSON.stringify({ business_name: "Riverbend Roofing", team_seats: 8, hosting_platform: "desktop_self_hosted" }),
    });
    assert.equal(rCfg.status, 200);
    const cfg = await rCfg.json();
    assert.equal(cfg.config.workspace_slug, "riverbend-roofing");
    assert.equal(cfg.claude_savings.annual_savings_usd, 2880);

    // 5. POST /business/migrate-claude works over loopback bridge with bearer
    const rMig = await fetch(`${base}/business/migrate-claude`, {
      method: "POST",
      headers: { "content-type": "application/json", authorization: `Bearer ${token}` },
      body: JSON.stringify({ claude_md: "# Roofing Rules\nAlways attach warranty PDF." }),
    });
    assert.equal(rMig.status, 200);
    const mig = await rMig.json();
    assert.equal(mig.ok, true);
    assert.equal(mig.cloud_egress_bytes, 0);
  } finally {
    await bridge.close();
    fs.rmSync(home, { recursive: true, force: true });
  }
});
