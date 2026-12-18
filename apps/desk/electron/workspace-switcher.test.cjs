"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");

const {
  parseVirtualDesktopsRegistry,
  detectWorkspaceFromText,
  loadAitherWorkspaces,
  saveActiveWorkspace,
} = require("./encasing-shell.cjs");

test("parseVirtualDesktopsRegistry handles multi-desktop registry JSON and falls back cleanly on single/empty", () => {
  const multi = parseVirtualDesktopsRegistry(JSON.stringify({
    desktops: [
      { guid: "{1111}", name: "Main" },
      { guid: "{2222}", name: "" },
      { guid: "{3333}", name: "Ops" },
    ],
    current: "{2222}",
  }));
  assert.equal(multi.count, 3);
  assert.equal(multi.activeIndex, 1);
  assert.deepEqual(multi.desktops.map((d) => d.name), ["Main", "Desktop 2", "Ops"]);

  const empty = parseVirtualDesktopsRegistry('{"desktops":[]}');
  assert.equal(empty.count, 1);
  assert.equal(empty.activeIndex, 0);
  assert.equal(empty.desktops[0].index, 1);
});

test("detectWorkspaceFromText detects Garg, Eusyra, Wesyn, Desk, aitheros-ui, and Aitherium", () => {
  assert.equal(detectWorkspaceFromText("Antigravity — garg-jason"), "Garg");
  assert.equal(detectWorkspaceFromText("Eusyra Studio — Video"), "Eusyra");
  assert.equal(detectWorkspaceFromText("wesyn-platform"), "Wesyn");
  assert.equal(detectWorkspaceFromText("D:\\desk\\electron\\main.cjs"), "Desk");
  assert.equal(detectWorkspaceFromText("aitheros-ui/desktop/linux"), "aitheros-ui");
  assert.equal(detectWorkspaceFromText("AitherOS Console"), "Aitherium");
});

test("loadAitherWorkspaces + saveActiveWorkspace merge auth/defaults/detected and persist active-workspace.json", () => {
  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), "aither-ws-test-"));
  try {
    fs.mkdirSync(path.join(tmpHome, ".aither"), { recursive: true });
    fs.writeFileSync(
      path.join(tmpHome, ".aither", "auth.json"),
      JSON.stringify({
        active_profile: "api.aitherium.com",
        workspaces: [{ id: "ws_custom", name: "CustomLab" }],
        profiles: {
          local: { endpoint: "local", user: { username: "root", display_name: "root" } },
          "api.aitherium.com": { endpoint: "https://api.aitherium.com", user: { username: "david", display_name: "David" } },
        },
      }),
      "utf8",
    );

    const initial = loadAitherWorkspaces({ homeDir: tmpHome, detectedHint: "Antigravity — garg-jason" });
    assert.equal(initial.ok, true);
    assert.equal(initial.detected, "Garg");
    assert.equal(initial.active, "Garg");
    assert.equal(initial.userLabel, "David");
    const names = initial.workspaces.map((w) => w.name);
    assert.ok(names.includes("CustomLab"));
    assert.ok(names.includes("Aitherium"));
    assert.ok(names.includes("Garg"));
    assert.ok(names.includes("Eusyra"));
    assert.ok(names.includes("Wesyn"));

    const saved = saveActiveWorkspace("Eusyra", { homeDir: tmpHome, detectedHint: "Antigravity — garg-jason" });
    assert.equal(saved.active, "Eusyra");
    const onDisk = JSON.parse(fs.readFileSync(path.join(tmpHome, ".aither", "active-workspace.json"), "utf8"));
    assert.equal(onDisk.name, "Eusyra");
  } finally {
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
});

test("topbar and left rail expose live virtual desktops, workspace switcher pill, and Settings button", () => {
  const topHtml = fs.readFileSync(path.join(__dirname, "encasing-shell-topbar.html"), "utf8");
  const leftHtml = fs.readFileSync(path.join(__dirname, "encasing-shell-left.html"), "utf8");
  assert.ok(topHtml.includes('id="vdeskGrp"'), "topbar must have dynamic virtual desktop group");
  assert.ok(topHtml.includes('id="workspacePill"'), "topbar must have workspace switcher pill");
  assert.ok(
    topHtml.includes('id="settingsBtn"') || topHtml.includes('data-cmd="settings.open"'),
    "topbar must have Settings button",
  );
  assert.ok(leftHtml.includes('id="settingsBtn"'), "left rail must have Settings button");
});
