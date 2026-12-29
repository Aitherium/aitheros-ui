"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const hc = require("./host-context.cjs");

test("pure parsers: Windows, macOS, and Linux X11 xprop", () => {
  assert.deepEqual(
    hc.parseWindowsForeground(JSON.stringify({ pid: 4242, app: "Code", title: "app.ts", exe: "C:\\Code.exe" })),
    { pid: 4242, app: "Code", title: "app.ts", exe: "C:\\Code.exe" },
  );
  assert.equal(hc.parseWindowsForeground('{"pid":0}'), null);
  assert.equal(hc.parseWindowsForeground("not json"), null);

  assert.deepEqual(
    hc.parseMacForeground("Acme, Inc. Editor, 9001"),
    { pid: 9001, app: "Acme, Inc. Editor", title: "", exe: "" },
  );
  assert.equal(hc.parseMacForeground("no-pid"), null);

  assert.deepEqual(
    hc.parseLinuxXprop(
      "_NET_ACTIVE_WINDOW(WINDOW): window id # 0x2a00007",
      '_NET_WM_NAME(UTF8_STRING) = "README.md"\nWM_CLASS(STRING) = "code", "Code"\n_NET_WM_PID(CARDINAL) = 1234\n',
    ),
    { pid: 1234, app: "Code", title: "README.md", exe: "", windowId: "0x2a00007", backend: "x11:xprop" },
  );
  assert.equal(hc.parseLinuxXprop("_NET_ACTIVE_WINDOW(WINDOW): window id # 0x0", ""), null);
});

test("Wayland detection and pure parsers (hyprctl, awdive /observe, user.sock)", () => {
  assert.equal(hc.isWaylandSession({ XDG_SESSION_TYPE: "wayland" }), true);
  assert.equal(hc.isWaylandSession({ WAYLAND_DISPLAY: "wayland-1" }), true);
  assert.equal(hc.isWaylandSession({ HYPRLAND_INSTANCE_SIGNATURE: "abc" }), true);
  assert.equal(hc.isWaylandSession({ XDG_SESSION_TYPE: "x11", DISPLAY: ":0" }), false);

  assert.deepEqual(
    hc.parseLinuxHyprctl(JSON.stringify({
      address: "0x55a1",
      class: "foot",
      title: "nvim host-context.cjs",
      pid: 7788,
      workspace: { id: 2, name: "2" },
    })),
    {
      pid: 7788,
      app: "foot",
      title: "nvim host-context.cjs",
      exe: "",
      windowId: "0x55a1",
      workspaceId: "2",
      backend: "wayland:hyprland",
    },
  );
  assert.equal(hc.parseLinuxHyprctl("{}").empty, true);
  assert.equal(hc.parseLinuxHyprctl("bad json"), null);

  assert.deepEqual(
    hc.parseAwdiveObserve(JSON.stringify({
      ok: true,
      active_window: { class: "firefox", title: "AitherOS", pid: 3344, address: "0x99", workspace: { id: 3, name: "web" } },
    })),
    {
      pid: 3344,
      app: "firefox",
      title: "AitherOS",
      exe: "",
      windowId: "0x99",
      workspaceId: "web",
      backend: "wayland:awdive",
    },
  );
  assert.equal(hc.parseAwdiveObserve(JSON.stringify({ ok: false })), null);

  assert.deepEqual(
    hc.parseUserSockContext({
      ok: true,
      desktop: { active_app: "kitty", active_title: "awsh", pid: 5566, workspace: 4 },
    }),
    {
      pid: 5566,
      app: "kitty",
      title: "awsh",
      exe: "",
      windowId: "",
      workspaceId: "4",
      backend: "wayland:user.sock",
    },
  );
  assert.equal(hc.parseUserSockContext({ ok: true, desktop: {} }), null);
});

test("sampleHostContext probes Wayland (hyprctl -> awdive -> user.sock) and preserves X11/Win32/Darwin", async () => {
  const hypr = await hc.sampleHostContext({
    platform: "linux",
    env: { XDG_SESSION_TYPE: "wayland", WAYLAND_DISPLAY: "wayland-1" },
    now: () => 1000,
    run: async (file) => {
      assert.equal(file, "hyprctl");
      return JSON.stringify({ address: "0x1", class: "code", title: "Desk", pid: 400, workspace: { id: 1, name: "dev" } });
    },
  });
  assert.equal(hypr.ok, true);
  assert.equal(hypr.backend, "wayland:hyprland");
  assert.equal(hypr.pid, 400);
  assert.equal(hypr.workspaceId, "dev");

  const awdive = await hc.sampleHostContext({
    platform: "linux",
    env: { WAYLAND_DISPLAY: "wayland-1" },
    now: () => 2000,
    run: async () => { throw new Error("hyprctl not found"); },
    fetchJson: async () => ({
      ok: true,
      active_window: { class: "chromium", title: "Docs", pid: 500, workspace: { id: 2, name: "docs" } },
    }),
  });
  assert.equal(awdive.ok, true);
  assert.equal(awdive.backend, "wayland:awdive");
  assert.equal(awdive.pid, 500);

  const sock = await hc.sampleHostContext({
    platform: "linux",
    env: { XDG_SESSION_TYPE: "wayland", XDG_RUNTIME_DIR: "/run/user/1000" },
    now: () => 3000,
    run: async () => { throw new Error("hyprctl missing"); },
    fetchJson: async () => null,
    queryUnixJson: async (sockPath, reqPath) => {
      assert.match(sockPath, /aither[/\\]user\.sock$/);
      assert.equal(reqPath, "/context/live?compact=1");
      return { ok: true, desktop: { active_app: "ghostty", active_title: "shell", pid: 600, workspace: "ops" } };
    },
  });
  assert.equal(sock.ok, true);
  assert.equal(sock.backend, "wayland:user.sock");
  assert.equal(sock.pid, 600);

  const emptyWs = await hc.sampleHostContext({
    platform: "linux",
    env: { WAYLAND_DISPLAY: "wayland-1" },
    run: async () => "{}",
    fetchJson: async () => null,
    queryUnixJson: async () => null,
  });
  assert.equal(emptyWs.ok, true);
  assert.equal(emptyWs.pid, 0);
  assert.equal(emptyWs.empty, undefined);

  const unavailable = await hc.sampleHostContext({
    platform: "linux",
    env: { WAYLAND_DISPLAY: "wayland-1" },
    run: async () => { throw new Error("nope"); },
    fetchJson: async () => null,
    queryUnixJson: async () => null,
  });
  assert.equal(unavailable.ok, false);
  assert.match(unavailable.reason, /Wayland host-context unavailable/);

  const x11 = await hc.sampleHostContext({
    platform: "linux",
    env: { XDG_SESSION_TYPE: "x11", DISPLAY: ":0" },
    run: async (_file, args) => (
      args[0] === "-root"
        ? "_NET_ACTIVE_WINDOW(WINDOW): window id # 0x123"
        : '_NET_WM_NAME(UTF8_STRING) = "Term"\nWM_CLASS(STRING) = "xterm", "XTerm"\n_NET_WM_PID(CARDINAL) = 888'
    ),
  });
  assert.equal(x11.ok, true);
  assert.equal(x11.backend, "x11:xprop");
  assert.equal(x11.pid, 888);

  assert.match(hc.brief(x11), /^XTerm — Term \(pid 888\)$/);
  assert.match(hc.brief(unavailable), /^host-context unavailable:/);
});
