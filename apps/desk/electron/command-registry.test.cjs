"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");

const {
  COMMANDS,
  GROUPS,
  SURFACES,
  buildMenu,
  byId,
  commandsFor,
  conformance,
  menuText,
  rowsFor,
  shortcuts,
} = require("./command-registry.cjs");
const { ACTIONS: fleetActions } = require("./fleet-control.cjs");
const { BLOG_VERBS } = require("./blog-commands.cjs");

test("the inventory itself is healthy", () => {
  assert.deepEqual(conformance(), []);
});

test("a capability with ONE entry point must say why", () => {
  // The regression this registry exists to prevent: avatar window size reachable
  // only through a right-click that lands on a body. Single-surface is allowed --
  // silently single-surface is not.
  for (const command of COMMANDS) {
    if (command.surfaces.length === 1) {
      assert.ok(
        typeof command.whySingle === "string" && command.whySingle.length > 20,
        `${command.id} is single-surface with no written reason`,
      );
    }
  }
});

test("window size lives on the Stage page, the palette and its hotkeys -- not two menus", () => {
  // Owner, 2026-10-03: too many separate menus for one stage. The "Avatar window"
  // submenu sat on the tray AND on every body's menu; it is the Stage page's
  // "Avatar window" row now (stage-window.cjs STAGE_RUNNABLE), the palette, and the
  // two global keys. A size preset with none of those would be unreachable.
  const { STAGE_RUNNABLE } = require("./stage-window.cjs");
  const sizes = COMMANDS.filter((command) => command.group === "window-size");
  assert.ok(sizes.length >= 4, "the size group lost its presets");
  for (const command of sizes) {
    assert.ok(command.surfaces.includes("palette"), `${command.id} is missing from the palette`);
    assert.ok(STAGE_RUNNABLE.includes(command.id), `${command.id} has no button on the Stage page`);
    assert.ok(!command.surfaces.includes("tray") && !command.surfaces.includes("avatar-menu"),
      `${command.id} crept back onto a menu`);
  }
  assert.equal(byId("window.size.bigger").accel, "Ctrl+Shift+=");
  assert.equal(byId("window.size.smaller").accel, "Ctrl+Shift+-");
  const rows = require("./command-registry.cjs").paletteRows({});
  assert.equal(rows.filter((row) => row.group === "window-size").length, sizes.length);
});

test("U27: configuration is reachable from three surfaces, not one gesture", () => {
  // The regression this unit exists for: a character's cast/voice identity had ONE
  // door. Since 2026-10-03 the door is stage.open -- the Stage pane, whose tabs are
  // On stage / Characters / Voices -- on the tray, every body's menu and the palette.
  const door = byId("stage.open");
  assert.ok(door, "stage.open is missing from the registry");
  assert.deepEqual(door.surfaces, ["tray", "avatar-menu", "palette"]);
  const cast = byId("cast.open");
  assert.ok(cast && cast.surfaces.includes("palette"), "the Voices tab lost its keyboard path");
  const { PANES } = require("./console-window.cjs");
  assert.equal(PANES.find((p) => p.id === "cast").tabOf, "stage", "Voices is a tab of Stage");
  assert.equal(PANES.find((p) => p.id === "characters").tabOf, "stage", "Characters is a tab of Stage");

  const steer = byId("room.steer");
  assert.ok(steer, "room.steer is missing from the registry");
  assert.equal(steer.group, "talk");
  assert.deepEqual(steer.surfaces, ["avatar-menu", "palette"]);
  assert.equal(steer.whySingle, undefined, "room.steer names two surfaces, not one");
});

test("every surface renders, and separators come from groups", () => {
  for (const surface of SURFACES) {
    const ran = [];
    const template = buildMenu(surface, (id) => ran.push(id), {
      ctx: { avatarShown: true, decisionsWaiting: 2, decisionsTotal: 5, slotId: "slot1", removable: true },
      submenus: Object.fromEntries(
        commandsFor(surface).filter((c) => c.dynamic).map((c) => [c.id, [{ label: "x" }]]),
      ),
    });
    assert.ok(template.length > 0, `${surface} rendered nothing`);
    assert.ok(!template[0].type, `${surface} starts with a separator`);
    assert.ok(!template[template.length - 1].type, `${surface} ends with a separator`);
    for (let i = 1; i < template.length; i += 1) {
      assert.ok(
        !(template[i].type === "separator" && template[i - 1].type === "separator"),
        `${surface} has two separators in a row`,
      );
    }
    // Every non-dynamic row must actually do something -- nested ones included.
    const leaves = template.flatMap((row) => (Array.isArray(row.submenu) ? row.submenu : [row]));
    const clickable = leaves.filter((row) => typeof row.click === "function");
    assert.ok(clickable.length > 0, `${surface} has nothing to click`);
    for (const row of clickable) row.click();
    assert.equal(ran.length, clickable.length, "a rendered row did not reach run()");
    assert.ok(ran.every((id) => byId(id)), "a row ran an id the registry does not know");
  }
});

test("a dynamic command with no submenu is DROPPED, never rendered dead", () => {
  // The roster picker left both menus for the Stage pane (2026-10-03), so no menu
  // carries a dynamic row today; buildMenu must still drop one it is not fed.
  const labels = (template) => template.map((row) => row.label).filter(Boolean);
  for (const surface of ["tray", "avatar-menu"]) {
    const bare = labels(buildMenu(surface, () => {}, { submenus: {}, ctx: { slotId: "slot1" } }));
    assert.ok(!bare.includes("Characters"), `${surface}: a roster row came back`);
    assert.ok(bare.includes("Stage && characters…"), `${surface}: the one stage door is missing (an Electron menu draws "&&" as "&")`);
    assert.ok(bare.includes("Open Aither"), `${surface}: static rows must still render`);
  }
  assert.ok(byId("characters.pick").dynamic, "the picker is still dynamic in the palette");
});

// ── 2026-09-20: "the whole tray menu is completely different and disconnected
//    from the console ... and there is a separate right-click menu on the avatars
//    ... and the ability to bring up the AitherOS Online overlay is GONE" ─────────

/** id -> { label, parent } for every leaf a menu renders. */
function leavesOf(surface, ctx) {
  const ids = [];
  const template = buildMenu(surface, (id) => ids.push(id), {
    ctx, submenus: { "characters.pick": [{ label: "x" }] },
  });
  const out = new Map();
  for (const row of template) {
    for (const leaf of Array.isArray(row.submenu) && row.submenu[0] && row.submenu[0].click ? row.submenu : [row]) {
      if (typeof leaf.click !== "function") continue;
      const before = ids.length;
      leaf.click();
      out.set(ids[before], { label: leaf.label, parent: leaf === row ? null : row.label });
    }
  }
  return out;
}

test("a command on BOTH menus reads the same and sits under the same parent", () => {
  // The measured drift: six size rows under "Avatar window size" on the tray and
  // "Avatar window" on a body; "Talk to the agents" (microphone) on the tray and
  // "Talk to <agent>" (chat pane) where the body's menu claimed the same command.
  const ctx = { slotId: "slot1", removable: true, sessionAddress: {}, agent: "Aither" };
  const tray = leavesOf("tray", ctx);
  const body = leavesOf("avatar-menu", ctx);
  let shared = 0;
  for (const [id, onTray] of tray) {
    const onBody = body.get(id);
    if (!onBody) continue;
    shared += 1;
    assert.equal(onBody.label, onTray.label, `${id} is labelled differently on the two menus`);
    assert.equal(onBody.parent, onTray.parent, `${id} sits under a different parent on the two menus`);
  }
  // 2026-10-03 the menus were cut to what each is FOR (tray: where to go; a body:
  // talk to it, place it). What both still carry must read the same.
  assert.ok(shared >= 5, `only ${shared} commands are shared -- the menus have come apart again`);
  // A nested group has ONE name, and it lives in the registry, not at a call site.
  for (const name of Object.keys(GROUPS)) assert.ok(GROUPS[name].menu.length > 2);
});

test("every id a body's menu claims is really ON a body's menu", () => {
  // popupAvatarMenu was hand-written, so `surfaces: [... "avatar-menu"]` was a
  // claim nothing checked: cast.open was declared there and absent from it.
  const body = leavesOf("avatar-menu", {
    slotId: "slot1", removable: true, sessionAddress: {}, sessionBody: true, grownFromFairy: true, inStage: true,
    // Both Aither builds on this desk (aither-body.cjs rows): the choice renders.
    aitherBodies: [{ id: "female", checked: true }, { id: "male", checked: false }],
  });
  for (const command of commandsFor("avatar-menu")) {
    if (command.dynamic) continue;
    assert.ok(body.has(command.id), `${command.id} names avatar-menu and does not render there`);
  }
});

test("'talk' means ONE thing per label", () => {
  const speak = byId("voice.talk");
  const chat = byId("chat.open");
  assert.ok(speak && chat, "the microphone and the chat pane are two commands");
  assert.match(speak.label({}), /microphone/i, "the mic row must say it is the mic");
  assert.match(chat.label({ agent: "Atlas" }), /^Chat with Atlas/);
  assert.doesNotMatch(chat.label({}), /talk/i, "'Talk' on the chat row is what made two commands read as one");
  for (const surface of ["tray", "avatar-menu", "palette"]) {
    assert.ok(speak.surfaces.includes(surface) && chat.surfaces.includes(surface),
      `${surface} must offer both, or one impersonates the other again`);
  }
});

test("the AitherOS Online overlay is reachable BY HAND, from every menu", () => {
  // 09-13's consolidation deleted its two tray rows; this registry was written
  // from what was left; for a week the overlay was reachable by protocol URL, CLI
  // flag and MCP tool -- by an agent, not by the owner.
  const toggle = byId("desktop.overlay.toggle");
  assert.ok(toggle, "the overlay has no command");
  for (const surface of ["tray", "avatar-menu", "palette", "beads", "jumplist"]) {
    assert.ok(toggle.surfaces.includes(surface), `the overlay is missing from ${surface}`);
  }
  assert.equal(toggle.accel, "Ctrl+Shift+D", "the overlay never had a hotkey; it has one now");
  assert.equal(toggle.label({ overlayVisible: true }), "Hide AitherOS Online overlay");
  // The shell picker mirrors the overlay module's own list: a shell it offers and
  // the menu does not is a shell nobody can pick.
  // (Read as text: that module requires electron, which `node --test` has not got.)
  const overlaySrc = fs.readFileSync(path.join(__dirname, "living-desktop-window.cjs"), "utf8");
  const block = overlaySrc.slice(overlaySrc.indexOf("const SHELL_CHOICES = ["), overlaySrc.indexOf("];", overlaySrc.indexOf("const SHELL_CHOICES = [")));
  const theirs = [...block.matchAll(/\{ id: (null|"[^"]+")/g)].map((m) => (m[1] === "null" ? null : m[1].slice(1, -1)));
  assert.ok(theirs.length >= 2, "could not read SHELL_CHOICES -- this arm would pass on nothing");
  const offered = COMMANDS.filter((c) => "shell" in c).map((c) => c.shell);
  assert.deepEqual(offered, theirs);
  // Exactly one radio is checked for any state.
  for (const shell of [null, "aither-shell", "gobbonet"]) {
    const checked = COMMANDS.filter((c) => "shell" in c && c.checked({ overlayShell: shell }));
    assert.equal(checked.length, 1, `shell=${shell} checks ${checked.length} radios`);
  }
});

// Garg, 2026-10-16: the only Quit was a tray row, and Windows 11 hides tray icons under
// the overflow arrow -- the customer killed Desk from Task Manager. Quit is now on the
// taskbar's own right-click (jump list) too, by name, and that row starts Desk with
// --quit, which ends a running Desk even when its main thread is stuck.
test("Quit Aither is on the tray AND the taskbar jump list", () => {
  const quit = byId("quit");
  assert.ok(quit);
  assert.equal(quit.label, "Quit AitherOS");
  assert.ok(quit.surfaces.includes("tray"));
  assert.ok(quit.surfaces.includes("jumplist"));
  assert.ok(!quit.surfaces.includes("avatar-menu") && !quit.surfaces.includes("palette"), "still not a misclick on a body");
  assert.deepEqual(conformance(), []);
  const main = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  const jl = main.slice(main.indexOf("function refreshJumpList("), main.indexOf("function trayTemplateNow("));
  assert.match(jl, /row\.id === "quit" \? "--quit"/, "the jump-list Quit row must use --quit, which works on a hung Desk");
  assert.match(jl, /isCustomerTenant/, "refreshJumpList must pass isCustomerTenant so customer jump lists never leak consumer Aitherium apps");
});

test("customer-tenant jump list hides consumer/platform Aitherium apps (no Darkmatter/Family/Sprite/Avatar/Image Studio)", () => {
  const customerIds = new Set(rowsFor("jumplist", { isCustomerTenant: true }).map((r) => r.id));
  for (const leaked of ["darkmatter.open", "osapp.family", "osapp.learn", "osapp.sprite", "osapp.academy", "osapp.spaces", "osapp.avatar", "osapp.control", "osapp.image-studio"]) {
    assert.ok(!customerIds.has(leaked), `customer jump list must not include ${leaked}`);
  }
  assert.ok(customerIds.has("inbox.open"), "customer jump list keeps Inbox");
  assert.ok(customerIds.has("localai.open"), "customer jump list keeps Local AI");
  assert.ok(customerIds.has("quit"), "customer jump list keeps Quit");
});

test("main.cjs RENDERS the avatar menu from the registry too", () => {
  const main = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  const at = main.indexOf("function popupAvatarMenu(");
  assert.ok(at > 0, "popupAvatarMenu is gone");
  const body = main.slice(at, main.indexOf("\nipcMain.on(\"desk:avatar-context-menu\"", at));
  assert.match(body, /commandRegistry\.buildMenu\(\s*"avatar-menu"/, "the avatar menu is hand-written again");
  assert.match(body, /slotId/, "the right-clicked body no longer reaches the commands");
  // The only literal rows allowed are the disabled header and its separator.
  const literals = body.match(/\{\s*label:/g) || [];
  assert.ok(literals.length <= 1, `popupAvatarMenu hand-writes ${literals.length} rows; declare them in the registry`);
  // And no caller passes its own parent labels any more.
  assert.doesNotMatch(main, /nest:\s*\{/, "a call site is naming a group again -- GROUPS owns that");
});

test("an exported overlay opener has a caller", () => {
  // buildLivingDesktopMenu sat exported with ZERO callers for a week. An export
  // nothing imports is a feature nobody can reach.
  const overlay = fs.readFileSync(path.join(__dirname, "living-desktop-window.cjs"), "utf8");
  const main = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  for (const name of ["toggleLivingDesktop", "setShell", "setGhostMode", "setSolidBackground", "reloadLivingDesktop", "beginSignIn"]) {
    assert.match(overlay, new RegExp(`\\b${name}\\b`), `${name} left the overlay module`);
    assert.match(main, new RegExp(`\\b${name}\\b`), `${name} is exported and main never calls it`);
  }
  assert.doesNotMatch(overlay, /buildLivingDesktopMenu/, "the hand-built overlay menu is back");
});

test("shortcuts are registered FROM the registry, and a dead key is not advertised", () => {
  const keys = shortcuts();
  assert.deepEqual(keys.map((k) => k.accel).sort(),
    ["Alt+Space", "Ctrl+Alt+/", "Ctrl+Alt+0", "Ctrl+Alt+9", "Ctrl+Alt+B", "Ctrl+Alt+C", "Ctrl+Alt+D", "Ctrl+Alt+Down", "Ctrl+Alt+E", "Ctrl+Alt+F", "Ctrl+Alt+G", "Ctrl+Alt+H", "Ctrl+Alt+I", "Ctrl+Alt+J", "Ctrl+Alt+K", "Ctrl+Alt+L", "Ctrl+Alt+M", "Ctrl+Alt+N", "Ctrl+Alt+O", "Ctrl+Alt+P", "Ctrl+Alt+Q", "Ctrl+Alt+S", "Ctrl+Alt+Shift+M", "Ctrl+Alt+Shift+S", "Ctrl+Alt+T", "Ctrl+Alt+U", "Ctrl+Alt+Up", "Ctrl+Alt+W", "Ctrl+Alt+X", "Ctrl+Alt+Y", "Ctrl+Shift+,", "Ctrl+Shift+-", "Ctrl+Shift+=", "Ctrl+Shift+A", "Ctrl+Shift+D", "Ctrl+Shift+Escape", "Ctrl+Shift+M", "Ctrl+Shift+Space", "PrintScreen", "Scrolllock", "Shift+PrintScreen"]);
  // Every Ctrl chord maps to CommandOrControl; a bare key (PrintScreen, the snip) passes through.
  assert.ok(keys.every((k) => (k.accel.startsWith("Ctrl+") ? k.electron.startsWith("CommandOrControl+") : k.electron === k.accel)));
  const main = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  // Plan: configurable hotkeys -- main now passes cast.json overrides through,
  // so the call is no longer bare (); the guarantee this test protects (main
  // asks the REGISTRY, never hand-writes its own key list) still holds.
  assert.match(main, /commandRegistry\.shortcuts\(/, "main keeps its own shortcut list again");
  assert.match(main, /deadAccels\.add\(accel\)/, "a refused shortcut is not recorded");
  const live = buildMenu("tray", () => {}, { ctx: {} }).find((r) => r.label && r.label.startsWith("AitherOS Online"));
  assert.match(live.submenu[0].label, /Ctrl\+Shift\+D/);
  const dead = buildMenu("tray", () => {}, { ctx: { deadAccels: ["Ctrl+Shift+D"] } })
    .find((r) => r.label && r.label.startsWith("AitherOS Online"));
  assert.doesNotMatch(dead.submenu[0].label, /Ctrl/, "a key another app holds is still promised");
});

test("the floating bead rail is empty while the desktop overlay's dock is on screen", () => {
  assert.ok(rowsFor("beads", { overlayVisible: false }).length > 0, "no overlay: the rail is there");
  assert.deepEqual(rowsFor("beads", { overlayVisible: true }), [], "overlay up: its dock owns the doors");
  assert.ok(rowsFor("tray", { overlayVisible: true }).length > 0, "only the bead rail steps aside");
  const beads = fs.readFileSync(path.join(__dirname, "..", "src", "components", "Beads.tsx"), "utf8");
  assert.match(beads, /if \(rows\.length === 0\) return null;/, "an empty list draws nothing, not the fallback");
  const main = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  assert.match(main, /onVisibilityChange\([\s\S]{0,600}type: "beads-changed"/, "a visibility change re-pulls the rail");
});

test("the beads are registry rows, and the deck-action door accepts an id", () => {
  const rows = rowsFor("beads", { decisionsWaiting: 3 });
  assert.deepEqual(rows.map((r) => r.id), ["inbox.open", "console.open", "browser.open", "chat.open", "desktop.overlay.toggle"]);
  assert.ok(rows.every((r) => r.icon), "a bead with no icon is a blank circle");
  const beads = fs.readFileSync(path.join(__dirname, "..", "src", "components", "Beads.tsx"), "utf8");
  assert.match(beads, /commands\?\.\('beads'\)/, "the bead rail is a typed list again");
  assert.doesNotMatch(beads, /action\('talk'\)|action\('console'\)/, "a bead is sending a deck verb, not a command id");
  const main = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  assert.match(main, /if \(commandRegistry\.byId\(name\)\)/, "deck-action no longer accepts a registry id");
  // slot-scoped rows never leak onto a surface with no body in hand
  assert.ok(!conformance().length);
  assert.ok(conformance([{ id: "x", label: "X", group: "x", scope: "slot", surfaces: ["tray", "avatar-menu"] }])
    .some((p) => /needs a body/.test(p)));
});

test("counting labels say what is actually waiting", () => {
  const label = (ctx) => byId("inbox.open").label(ctx);
  assert.equal(label({ decisionsWaiting: 1, decisionsTotal: 3 }), "Inbox — 1 decision waiting");
  assert.equal(label({ decisionsWaiting: 0, decisionsTotal: 3 }), "Inbox — 3 cards");
  assert.equal(label({}), "Inbox");
});

test("every command either has a handler or a dynamic submenu", () => {
  // A row that renders and does nothing is the failure mode a registry invites:
  // the inventory is easy to extend, the switch is easy to forget.
  const main = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  const at = main.indexOf("function runCommand(");
  assert.ok(at > 0, "runCommand is gone -- the registry has no HOW");
  const body = main.slice(at, main.indexOf("\nfunction ", at + 10));
  const trayAt = main.indexOf("buildMenu(\"tray\"");
  const traySubmenus = main.slice(trayAt, trayAt + 600);
  for (const command of COMMANDS) {
    if (command.dynamic) {
      assert.match(
        traySubmenus,
        new RegExp(`"${command.id.replace(".", "\\.")}":`),
        `${command.id} is dynamic but nothing supplies its submenu`,
      );
      continue;
    }
    // A command is answerable three ways: a case in the switch, a dynamic submenu,
    // or DATA on its own record -- the size presets and the stage arrangements --
    // which the default branch applies without a case per entry.
    if (command.size) {
      assert.match(body, /command\.size/, "the size branch is gone");
      continue;
    }
    if (command.arrangement) {
      assert.match(body, /command\.arrangement/, "the arrangement branch is gone");
      assert.match(body, /stage-arrange/, "nothing sends the arrangement to the renderer");
      continue;
    }
    if (command.fleet) {
      // Fleet/ARC verbs are data too: the verb must be one the runner knows (or
      // the panel opener), and the default branch must hand it over.
      assert.match(body, /command\.fleet/, "the fleet branch is gone");
      assert.match(body, /runFleetCommand/, "nothing routes a fleet verb to fleetAction");
      const known = command.fleet === "open_panel" || Object.prototype.hasOwnProperty.call(fleetActions, command.fleet);
      assert.ok(known, `${command.id} names fleet verb "${command.fleet}" that fleet-control.cjs does not know`);
      continue;
    }
    if (command.blog) {
      // Blog verbs: the default branch hands the record (and the palette's typed
      // argument) to runBlogMenuCommand, and the verb is one blog-commands.cjs runs.
      assert.match(body, /command\.blog/, "the blog branch is gone");
      assert.match(body, /runBlogMenuCommand\(command, arg/, "nothing routes a blog verb with its argument");
      assert.ok(BLOG_VERBS.includes(command.blog),
        `${command.id} names blog verb "${command.blog}" that blog-commands.cjs does not know`);
      continue;
    }
    if (command.layout) {
      // The browser's layout + canvas verbs: the default branch hands the verb (and the
      // palette's typed argument) to browser-window.layoutCommand, which must run it.
      assert.match(body, /command\.layout/, "the layout branch is gone");
      assert.match(body, /browserWindow\.layoutCommand\(command\.layout, arg\)/, "nothing routes a layout verb");
      const bw = fs.readFileSync(path.join(__dirname, "browser-window.cjs"), "utf8");
      const runs = command.layout.startsWith("preset:") ? bw.includes('v.startsWith("preset:")')
        : bw.includes(`case "${command.layout}":`);
      assert.ok(runs, `${command.id} names layout verb "${command.layout}" that layoutCommand does not run`);
      continue;
    }
    if (command.browser) {
      // The Aither Browser's verbs: the default branch hands the verb, the typed argument
      // and the SURFACE to browser-window.browserCommand, which must run it.
      assert.match(body, /command\.browser/, "the browser branch is gone");
      assert.match(body, /browserWindow\.browserCommand\(command\.browser, arg, \{ askAgent: browserAskAgent, surface \}\)/,
        "nothing routes a browser verb with its argument and surface");
      const bw = fs.readFileSync(path.join(__dirname, "browser-window.cjs"), "utf8");
      const fn = bw.slice(bw.indexOf("function browserCommand("), bw.indexOf("\nfunction ", bw.indexOf("function browserCommand(") + 10));
      assert.ok(fn.includes(`case "${command.browser}":`), `${command.id} names browser verb "${command.browser}" that browserCommand does not run`);
      continue;
    }
    if (command.orb) {
      // The floating ask orb: the default branch hands the verb to orb-window.run,
      // so a new orb row is one record and no case.
      assert.match(body, /command\.orb/, "the orb branch is gone");
      assert.match(body, /orbWindow\.run\(command\.orb/, "nothing routes an orb verb");
      continue;
    }
    if (command.assist) {
      // Aither at the caret: the default branch hands the verb to assist-main.run, so a
      // new assist row is one record and no case. The verb must be one the engine knows.
      assert.match(body, /command\.assist/, "the assist branch is gone");
      assert.match(body, /assistMain\(\)\.run\(command\.assist/, "nothing routes an assist verb");
      assert.ok(command.assist === "open" || /^file:(summarize|ask|rename|convert|pipeline|pack)$/.test(command.assist) || require("./assist-core.cjs").verbById(command.assist),
        `${command.id} names assist verb "${command.assist}" that assist-core.cjs does not know`);
      continue;
    }
    if (command.osApp) {
      // The Aither apps are data too: the default branch opens the record's OS app in
      // its per-app launch mode (launch-modes.cjs; aither-apps.test.cjs pins the set).
      assert.match(body, /browserWindow\.openOnlineApp\(command\.osApp\)/, "the osApp branch is gone");
      continue;
    }
    if ("shell" in command) {
      // The overlay's shells are data too: the default branch hands the id to the
      // overlay module, so a new shell is one record and no case.
      assert.match(body, /"shell" in command/, "the shell branch is gone");
      assert.match(body, /setDesktopShell\(command\.shell\)/, "nothing hands a shell to the overlay");
      continue;
    }
    assert.ok(body.includes(`"${command.id}"`), `${command.id} has no case in runCommand`);
  }
  // The palette hands the argument through: run(id, arg) in main, (id, arg) on
  // the console IPC and the preload, so a `prompt` record is not a dead row.
  assert.match(body, /function runCommand\(id, arg/, "runCommand takes no argument -- prompt rows cannot work");
  assert.match(main, /run: \(id, arg\) => runCommand\(id, arg/, "the palette runner drops the argument");
  const consoleWindow = fs.readFileSync(path.join(__dirname, "console-window.cjs"), "utf8");
  assert.match(consoleWindow, /"desk:console-command-run", async \(_event, id, arg\)/);
  assert.match(consoleWindow, /commandsImpl\.run\(command, arg/);
  const preload = fs.readFileSync(path.join(__dirname, "console-preload.cjs"), "utf8");
  assert.match(preload, /runCommand: \(id, arg\)/);
  const html = fs.readFileSync(path.join(__dirname, "console.html"), "utf8");
  assert.match(html, /row\.prompt/, "the palette never asks for a prompt row's argument");
  assert.match(html, /runCommand\(id, arg\)/, "the palette does not send the argument");
});

test("blog: drafts everywhere, publishing nowhere (owner ruling 2026-09-19)", () => {
  // The four records exist, in one group, and the ones that need typing say so
  // in DATA the palette reads -- not in a label a human must decode.
  const blog = COMMANDS.filter((command) => command.group === "blog");
  assert.deepEqual(blog.map((c) => c.id), ["blog.list", "blog.draft", "blog.show", "blog.publish"]);
  for (const command of blog) assert.ok(BLOG_VERBS.includes(command.blog), `${command.id} has no blog verb`);
  // Off the tray since 2026-10-03 (one-line menus); the palette lists without typing.
  assert.deepEqual(byId("blog.list").surfaces, ["palette"], "listing lives in the palette");
  assert.ok(byId("blog.list").whySingle, "blog.list is single-surface and says why");
  for (const id of ["blog.draft", "blog.show", "blog.publish"]) {
    const command = byId(id);
    assert.ok(command.prompt && command.prompt.placeholder.length > 5, `${id} needs an argument and declares none`);
    assert.deepEqual(command.surfaces, ["palette"], `${id} prompts for text; only the palette can type`);
    assert.ok(command.whySingle, `${id} is single-surface and says nothing`);
  }
  // blog.publish is the door to the editor, not a publish: its label says so and
  // blog-commands.test.cjs pins that the verb never calls blog_publish_post.
  assert.match(byId("blog.publish").label, /editor/i);
  // The palette rows carry the prompt so the shell can ask before it runs.
  const rows = require("./command-registry.cjs").paletteRows({});
  const asking = rows.filter((row) => row.prompt).map((row) => row.id);
  // spirit.go is the second prompt row (the spirit lane, 2026-11-02): a trip
  // argument is typed as JSON or a sentence, exactly the palette's job.
  // The browser-layout rows (2026-11-07) prompt for a layout name, a pane, a rail row or
  // an address -- the typed twins of the Customize panel, edit-layout mode and right-clicks.
  const layoutPrompts = ["layout.save", "layout.load", "layout.move-pane", "layout.detach-pane", "layout.attach-pane",
    "rail.pin", "rail.remove", "rail.move", "canvas.pin-url"];
  // The browser's typed rows (2026-11-13): a tab to switch to, an address, search words,
  // an extension's store address -- each also an Alt+Space verb (browser-verbs.cjs).
  const browserPrompts = ["browser.tab.switch", "browser.go", "browser.search", "browser.extension.add"];
  assert.deepEqual(asking, ["card-answer", ...browserPrompts, ...layoutPrompts, "spirit.go", "gif.pin", "pins.add",
    // The intent bar's timer (2026-11-16): a duration typed, e.g. `10m tea`.
    "timer.start", "blog.draft", "blog.show", "blog.publish"]);
  assert.equal(rows.find((row) => row.id === "blog.list").prompt, undefined);
  // And a prompt row on a surface with no text field is a conformance problem.
  const stray = [{
    id: "x.typed", label: "Typed", group: "x", surfaces: ["tray", "palette"],
    prompt: { placeholder: "type here" },
  }];
  assert.ok(conformance(stray).some((p) => /sits on tray/.test(p)), "a prompt on the tray must be refused");
  assert.ok(conformance([{ id: "x", label: "X", group: "x", surfaces: ["palette"], whySingle: "twenty-one characters ok", prompt: {} }])
    .some((p) => /no placeholder/.test(p)));
});

test("main.cjs RENDERS the tray from the registry, it does not hand-write it", () => {
  // The whole point: three menus drifted because each was a literal template.
  const main = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  const built = main.indexOf("commandRegistry.buildMenu(\"tray\"");
  const set = main.indexOf("tray?.setContextMenu(");
  assert.ok(built > 0, "the tray is no longer rendered from the registry");
  assert.ok(set > built, "the tray menu is set before it is rendered");
  // and what it sets is that template, not a second hand-written one: the ONE
  // builder (trayTemplateNow) that the browser rail's Aither button pops too.
  assert.match(main.slice(set, set + 200), /Menu\.buildFromTemplate\(trayTemplateNow\(\)\)/);
  const builder = main.indexOf("function trayTemplateNow()");
  assert.ok(builder > 0 && builder < built && built < set, "trayTemplateNow is not the registry render");
  assert.match(main, /popupMenu: \(win\) => Menu\.buildFromTemplate\(trayTemplateNow\(\)\)/,
    "the browser's Aither button pops a menu other than the tray's");
});

test("voice.talk names what the hotkey does in the current talk mode", () => {
  const reg = require("./command-registry.cjs");
  const talk = reg.byId("voice.talk");
  const says = (ctx, text) => assert.ok(reg.labelOf(talk, ctx).startsWith(text), reg.labelOf(talk, ctx));
  says({ talkMode: "open", openMic: false }, "Turn open mic on");
  says({ talkMode: "open", openMic: true }, "Turn open mic off");
  says({ talkMode: "hold", listening: true }, "Stop listening");
  says({}, "Speak to the agents (microphone)");
});

test("voices can be unmuted from a body and the tray (owner 2026-10-04: no way to unmute)", () => {
  const body = buildMenu("avatar-menu", () => {}, { submenus: {}, ctx: { slotId: "slot1", agent: "atlas", agentMuted: true, voiceMuted: true } });
  const rows = body.map((r) => r.label).filter(Boolean);
  assert.ok(rows.includes("Unmute atlas's voice"), rows.join(" | "));
  assert.ok(rows.some((l) => l.startsWith("Unmute all voices")), rows.join(" | "));
  const live = buildMenu("avatar-menu", () => {}, { submenus: {}, ctx: { slotId: "slot1", agent: "atlas" } }).map((r) => r.label);
  assert.ok(live.includes("Mute atlas's voice"));
  const tray = buildMenu("tray", () => {}, { ctx: { voiceMuted: true } }).map((r) => r.label);
  assert.ok(tray.some((l) => l && l.startsWith("Unmute all voices")), tray.join(" | "));
  const main = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  assert.match(main, /case "voice\.mute-all"/);
  assert.match(main, /case "voice\.mute-agent"/);
});

test("the family osApp opens as a browser TAB, other apps stay on the desktop shell", () => {
  // Owner, 2026-10-05: the Family app must not force the full Aitheros Online overlay.
  const { osAppTabUrl } = require("./command-registry.cjs");
  assert.equal(osAppTabUrl("family"), "https://app.aitherium.com/family");
  // Cinema is a LOCAL page (127.0.0.1:8765, no sign-in): never a hosted URL.
  assert.equal(osAppTabUrl("cinema"), "http://127.0.0.1:8765/");
  // Passkeys must open on the real aitherium.com origin: a passkey is bound to it.
  assert.equal(osAppTabUrl("passkeys"), "https://app.aitherium.com/settings/passkeys");
  assert.equal(osAppTabUrl("learn"), null);
  assert.equal(osAppTabUrl(""), null);
  const main = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  assert.match(main, /commandRegistry\.osAppTabUrl\(command\.osApp\)/);
});

test("Restart Aither is a tray row wired to app.relaunch", () => {
  // Owner, 2026-10-05: "there isn't a restart button... I closed it and can't start it again."
  const { byId } = require("./command-registry.cjs");
  const row = byId("desk.restart");
  assert.ok(row, "no desk.restart row in the registry");
  assert.ok(row.surfaces.includes("tray") && row.surfaces.includes("palette"), row.surfaces);
  const main = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  assert.match(main, /case "desk\.restart": return void restartDesk\(\)/);
  assert.match(main, /function restartDesk\(\)/);
  // With --relaunched, so the new process waits out the old one's lock (relaunch-lock.cjs).
  assert.match(main, /app\.relaunch\(\{ args: \[.*RELAUNCH_FLAG\] \}\)/);
});

test("Mission Control has a palette/tray door that opens the page in a browser tab", () => {
  // Owner, 2026-10-05: "why is mission control so buried???"
  const { byId } = require("./command-registry.cjs");
  const row = byId("missioncontrol.open");
  assert.ok(row, "no missioncontrol.open row in the registry");
  assert.ok(row.surfaces.includes("palette") && row.surfaces.includes("tray"), row.surfaces);
  const main = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  assert.match(main, /case "missioncontrol\.open"/);
  assert.match(main, /app\.aitherium\.com\/mission-control/);
});

// ── accelFallback (2026-11-01: PowerToys Run holds Alt+Space on the owner's box) ──

test("search.universal carries a fallback key, and an owner override never gets one", () => {
  const reg = require("./command-registry.cjs");
  const s = reg.shortcuts({}).find((x) => x.id === "search.universal");
  assert.deepEqual(s.fallback, { accel: "Ctrl+Alt+Space", electron: "CommandOrControl+Alt+Space" });
  const o = reg.shortcuts({ "search.universal": "Ctrl+Shift+F" }).find((x) => x.id === "search.universal");
  assert.equal(o.accel, "Ctrl+Shift+F");
  assert.equal(o.fallback, null);
  const other = reg.shortcuts({}).find((x) => x.id === "desktop.overlay.toggle");
  assert.equal(other.fallback, null);
});

test("a label advertises the LIVE fallback key, not the dead default", () => {
  const reg = require("./command-registry.cjs");
  const rows = reg.rowsFor("palette", { deadAccels: ["Alt+Space"], liveAccels: { "search.universal": "Ctrl+Alt+Space" } });
  const flat = [];
  const walk = (list) => { for (const r of list || []) { if (r.label) flat.push(r.label); walk(r.submenu); } };
  walk(rows);
  assert.ok(flat.some((l) => /^Search this PC… {2}\(Ctrl\+Alt\+Space\)$/.test(l)), flat.filter((l) => /Search/.test(l)).join(" | "));
  assert.ok(!flat.some((l) => /Search this PC….*Alt\+Space\)$/.test(l) && !/Ctrl\+Alt/.test(l)));
});

test("accelFor names only a key that is really held (the bar's pause hint)", () => {
  const reg = require("./command-registry.cjs");
  // Not dead: the default is advertised.
  assert.equal(reg.accelFor("record.pause", {}), "Ctrl+Alt+P");
  // The default is held by another app and the fallback went live: the fallback.
  assert.equal(reg.accelFor("record.pause", { deadAccels: ["Ctrl+Alt+P"], liveAccels: { "record.pause": "Ctrl+Alt+Shift+P" } }), "Ctrl+Alt+Shift+P");
  // Dead with no live fallback: nothing is promised (the bar hides its hint).
  assert.equal(reg.accelFor("record.pause", { deadAccels: ["Ctrl+Alt+P"] }), null);
  // A command with no accel, or an unknown id: null.
  assert.equal(reg.accelFor("search.universal", { deadAccels: ["Alt+Space"] }), null);
  assert.equal(reg.accelFor("no.such.command", {}), null);
});

test("main tries the fallback when register() refuses the default", () => {
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "main.cjs"), "utf8");
  const body = src.slice(src.indexOf("function applyHotkeys()"), src.indexOf("app.whenReady().then(async () => {"));
  assert.match(body, /fallback && globalShortcut\.register\(fallback\.electron, onPress\)/);
  assert.match(body, /liveAccels\[id\] = fallback\.accel/);
});

// ── Now mode (ADHD gap 3, 2026-11-01): one card at a time ──

test("inbox.now reaches the tray and the palette, and main opens the one-card stage", () => {
  const reg = require("./command-registry.cjs");
  const now = reg.byId("inbox.now");
  assert.ok(now, "inbox.now is declared");
  assert.deepEqual(now.surfaces, ["tray", "palette"]);
  assert.equal(now.group, "go");
  assert.equal(now.label({ decisionsWaiting: 12 }), "Now — one card at a time (12)");
  assert.equal(now.label({}), "Now — one card at a time");
  for (const surface of ["tray", "palette"]) {
    const flat = [];
    const walk = (list) => { for (const r of list || []) { if (r.id) flat.push(r.id); walk(r.submenu); } };
    walk(reg.rowsFor(surface, {}));
    assert.ok(flat.includes("inbox.now"), `${surface} lists inbox.now`);
  }
  assert.ok(!reg.rowsFor("beads", {}).some((r) => r.id === "inbox.now"), "not a bead: the bell opens the Inbox");
  const main = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  assert.match(main, /case "inbox\.now": return void openInboxNow\(\);/);
  const opener = /function openInboxNow\(\) \{([\s\S]*?)\n\}/.exec(main);
  assert.ok(opener, "openInboxNow found");
  assert.match(opener[1], /type: "deck:now-mode"/, "an open deck / Inbox tab hears deck:now-mode");
  assert.match(opener[1], /\{ mode: "now" \}/, "a new Inbox tab loads with ?mode=now");
  assert.doesNotMatch(opener[1], /spaceHomeTarget/, "Now is never redirected to the Space home");
});

test("now-mode hides the needs-you chip and the balloon, and lapses on its own", () => {
  const main = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  assert.match(main, /case "now-mode":\s*nowModeUntil = arg === "on" \? Date\.now\(\) \+ NOW_MODE_TTL_MS : 0;/);
  assert.match(main, /hidden: overlaySettings\(\)\.doNotDisturb \|\| nowModeActive\(\)/);
  // Now mode still silences the automatic surface: the card arrival is an
  // actionable toast (A1, 2026-11-18) and it stays down in now-mode and under
  // Do not disturb -- the chip, not a popup, is what remains. The quiet doors are
  // asked in one place (card-toast.cardToastAllowed), which includes now-mode.
  assert.match(main, /cardToast\.cardToastAllowed\(\{[\s\S]*?nowMode: nowModeActive\(\)/);
  assert.match(main, /cardToast\.announceCards\(list, \{/);
  const internal = require("./browser-internal.cjs");
  const link = internal.deepLinkOf(internal.parseInternalUrl("aither://cards/?mode=now"));
  assert.deepEqual(link, { mode: "now" });
  assert.equal(internal.deepLinkOf(internal.parseInternalUrl("aither://cards/?mode=evil")), null);
});

// ── the sprite + the aw* CLIs (2026-11-02) ─────────────────────────────────

test("sprite.* and aw.* rows reach the tray, the palette (Alt+Space) and the right-click menu", () => {
  const reg = require("./command-registry.cjs");
  const want = {
    "sprite.teach": "sprite-teach", "sprite.status": "sprite-status", "sprite.open": "sprite-open",
    "aw.memory.recall": "aw-recall", "aw.graph.query": "aw-graph", "aw.git.status": "aw-git",
    "aw.recover": "aw-recover", "aw.recover.restore": "aw-recover-restore", "aw.settings.sync": "aw-settings",
  };
  const palette = reg.paletteRows({}).map((r) => r.id);
  for (const [id, verb] of Object.entries(want)) {
    const c = reg.byId(id);
    assert.ok(c, `${id} exists`);
    assert.equal(c.orb, verb, `${id} routes to orb-window.run("${verb}")`);
    assert.deepEqual(c.surfaces, ["tray", "palette", "avatar-menu"]);
    assert.equal(c.prompt, undefined, `${id} has no prompt, so Alt+Space lists it`);
    assert.equal(c.accel, undefined, `${id} claims no global key`);
    assert.ok(palette.includes(id), `${id} is a palette row`);
  }
  assert.deepEqual(reg.conformance(), []);
  // Every orb verb a row names is one orb-window.run() and aw-cli know.
  const awVerbs = new Set(Object.keys(require("./aw-cli.cjs").AW_VERBS));
  for (const v of Object.values(want).filter((x) => x.startsWith("aw-"))) {
    assert.ok(awVerbs.has(v), `${v} is registered in aw-cli.cjs AW_VERBS`);
  }
  const orbSrc = require("node:fs").readFileSync(require("node:path").join(__dirname, "orb-window.cjs"), "utf8");
  for (const v of ["sprite-status", "sprite-teach", "sprite-open"]) assert.match(orbSrc, new RegExp(`what === "${v}"`));
});

test("the sprite and aw groups nest under one parent label on the tray", () => {
  const reg = require("./command-registry.cjs");
  assert.equal(reg.GROUPS.sprite.menu, "Sprite");
  assert.equal(reg.GROUPS.aw.menu, "aw tools");
  assert.ok(reg.LAYOUT.tray.includes("sprite") && reg.LAYOUT.tray.includes("aw"));
  assert.ok(reg.LAYOUT["avatar-menu"].includes("sprite") && reg.LAYOUT["avatar-menu"].includes("aw"));
});

// ── the Aither Browser's own capabilities (owner 2026-11-13: "and integrate with the
// Alt+Space hot key and whatnot?") ────────────────────────────────────────────────────

test("every browser capability is a registry row: the palette and Alt+Space reach all of them", () => {
  const reg = require("./command-registry.cjs");
  // id -> the browser-window.browserCommand verb it runs.
  const want = {
    "browser.tab.new": "new-tab", "browser.tab.private": "inprivate", "browser.tab.reopen": "reopen-closed",
    "browser.history": "history", "browser.bookmarks": "bookmarks", "browser.downloads": "downloads",
    "browser.permissions": "permissions", "browser.clear-data": "clear-data", "browser.passwords": "passwords",
    "browser.import.edge": "import-edge", "browser.import.passwords": "import-passwords", "browser.default": "default",
    "browser.sync": "sync", "browser.ads.site": "ads-site", "browser.ads.all": "ads-all",
    "browser.translate": "translate", "browser.find": "find", "browser.print": "print", "browser.open-edge": "open-edge",
    "browser.bookmark-page": "bookmark", "browser.extension.add": "extension",
    "browser.go": "go", "browser.search": "search", "browser.tab.switch": "tab",
    "pages.save": "save-to-page",
  };
  const palette = reg.paletteRows({});
  for (const [id, verb] of Object.entries(want)) {
    const c = reg.byId(id);
    assert.ok(c, `${id} exists`);
    assert.equal(c.browser, verb, `${id} runs browserCommand("${verb}")`);
    assert.equal(c.group, "browser");
    assert.ok(c.surfaces.includes("palette"), `${id} is on the palette`);
    assert.ok(palette.some((r) => r.id === id), `${id} is a palette row with no context in hand`);
    assert.equal(c.accel, undefined, `${id} claims no global key (the browser's own keys stay the browser's)`);
  }
  assert.deepEqual(reg.COMMANDS.filter((c) => c.browser).map((c) => c.id).sort(), Object.keys(want).sort(),
    "a browser row was added or dropped without this list");
  // Alt+Space lists every row that needs no typing (universal-search actionsProvider drops
  // `prompt` rows); the four that need text have a typed verb there instead.
  const { actionsProvider } = require("./universal-search.cjs");
  const listed = actionsProvider().search().map((r) => r.target);
  const typed = ["browser.go", "browser.search", "browser.tab.switch", "browser.extension.add"];
  for (const id of Object.keys(want)) {
    assert.equal(listed.includes(id), !typed.includes(id), `${id} ${typed.includes(id) ? "prompts, so it is typed" : "is listed in Alt+Space"}`);
  }
  assert.deepEqual(reg.COMMANDS.filter((c) => c.browser && c.prompt).map((c) => c.id).sort(), [...typed].sort());
  assert.deepEqual(reg.conformance(), []);
});

test("the browser rows nest under ONE tray parent, and the page tools stay off the tray", () => {
  const reg = require("./command-registry.cjs");
  assert.equal(reg.GROUPS.browser.menu, "Browser");
  const ran = [];
  const tray = buildMenu("tray", (id) => ran.push(id), { ctx: { platform: "win32" } });
  const parent = tray.filter((row) => row.label === "Browser");
  assert.equal(parent.length, 1, "one Browser parent");
  const labels = parent[0].submenu.map((row) => row.label);
  for (const label of ["New tab", "New InPrivate tab", "Reopen closed tab", "History", "Bookmarks", "Downloads", "Site permissions",
    "Clear browsing data…", "Saved passwords…", "Import from Edge…", "Import passwords from a CSV…", "Make Aither the default browser…"]) {
    assert.ok(labels.includes(label), `tray Browser menu has "${label}"`);
  }
  parent[0].submenu[0].click();
  assert.deepEqual(ran, ["browser.tab.new"]);
  // A page tool acts on the tab on screen: its menu is the browser's own, never the tray.
  for (const id of ["browser.find", "browser.print", "browser.translate", "browser.open-edge", "browser.bookmark-page", "browser.ads.site"]) {
    assert.deepEqual(reg.byId(id).surfaces, ["palette"], id);
    assert.match(reg.byId(id).whySingle, /owner's active tab/, `${id} says whose tab it acts on`);
  }
  // Windows-only: absent elsewhere, present when the caller has no platform in hand.
  assert.equal(buildMenu("tray", () => {}, { ctx: { platform: "darwin" } }).find((row) => row.label === "Browser")
    .submenu.some((row) => /default browser/.test(row.label)), false);
});

test("the sync, ad-blocking and bookmark labels say which way the click goes", () => {
  const reg = require("./command-registry.cjs");
  const label = (id, browser) => reg.labelOf(reg.byId(id), browser === undefined ? {} : { browser });
  assert.equal(label("browser.sync", { syncOn: true }), "Browser sync: turn off");
  assert.equal(label("browser.sync", { syncOn: false }), "Browser sync: turn on");
  assert.equal(label("browser.sync"), "Browser sync: turn on or off");
  assert.equal(label("browser.sync", { syncOn: null }), "Browser sync: turn on or off");
  assert.equal(label("browser.ads.all", { adsOn: true }), "Ad blocking: pause everywhere");
  assert.equal(label("browser.ads.all", { adsOn: false }), "Ad blocking: resume everywhere");
  assert.equal(label("browser.ads.all"), "Ad blocking: pause or resume everywhere");
  assert.equal(label("browser.ads.site", { siteAllowed: false, host: "news.example" }), "Ad blocking: pause on news.example");
  assert.equal(label("browser.ads.site", { siteAllowed: true, host: "news.example" }), "Ad blocking: resume on news.example");
  assert.equal(label("browser.ads.site"), "Ad blocking: pause or resume on this site");
  assert.equal(label("browser.bookmark-page", { bookmarked: true }), "Browser: remove this page's bookmark");
  assert.equal(label("browser.bookmark-page", { bookmarked: false }), "Browser: bookmark this page");
  const nested = (id, browser) => reg.labelOf(reg.byId(id), { browser }, { nested: true });
  assert.equal(nested("browser.sync", { syncOn: true }), "Turn sync off");
  assert.equal(nested("browser.ads.all", { adsOn: false }), "Resume ad blocking everywhere");
  // Greyed, not absent, when there is nothing to reopen; live before the browser was read.
  const reopen = reg.byId("browser.tab.reopen");
  assert.equal(reopen.enabled({ browser: { closedTabs: 0 } }), false);
  assert.equal(reopen.enabled({ browser: { closedTabs: 2 } }), true);
  assert.equal(reopen.enabled({}), true);
  // main feeds those facts from the browser itself.
  const main = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  assert.match(main, /browser: browserWindow\.commandFacts\(\),/);
});

test("a browser command opens the browser and acts for the OWNER, never on an agent's tab", () => {
  const bw = fs.readFileSync(path.join(__dirname, "browser-window.cjs"), "utf8");
  const start = bw.indexOf("function browserCommand(");
  const fn = bw.slice(start, bw.indexOf("\nfunction ", start + 10));
  // The owner's tab is the active tab only when the owner opened it.
  assert.match(bw, /function ownerActiveTab\(\) \{\s+const tab = tabs\.get\(tabs\.active\);\s+return tab && tab\.by === "you" \? tab : null;/);
  assert.match(fn, /if \(!tab\) return \{ error: "1 tab on screen is the agent's/);
  // Every page verb goes through ownerPage(); none reads tabs.active for its target.
  for (const verb of ["ads-site", "translate", "find", "print", "open-edge", "bookmark"]) {
    const at = fn.indexOf(`case "${verb}": {`);
    assert.ok(at > 0, `${verb} has a case`);
    const body = fn.slice(at, fn.indexOf("\n    case ", at + 10));
    assert.match(body, /const p = ownerPage\(\);\s+if \(p\.error\) return \{ ok: false, error: p\.error \};/, `${verb} takes the owner's page or refuses`);
    assert.doesNotMatch(body, /tabs\.active/, `${verb} never falls back to whatever tab is on screen`);
  }
  // Every tab a command opens is the owner's.
  assert.doesNotMatch(fn, /openTab\("agent"/);
  assert.ok((fn.match(/openTab\("you"/g) || []).length >= 4);
  // Closed -> it opens; open -> it comes forward. Every case reaches createBrowserWindow
  // itself or through a door that does (openInternal -> showInternal, openSearch).
  assert.match(fn, /const raise = \(\{ home = true \} = \{\}\) => createBrowserWindow\(\{ askAgent: ask, url: null, home \}\);/);
  const cases = fn.split(/\n {4}case "/).slice(1);
  const blocks = [];
  for (const chunk of cases) {
    // Stacked labels (history / bookmarks / ...) share the last one's body.
    if (/^[a-z-]+":\s*$/.test(chunk.trim())) continue;
    blocks.push(chunk);
  }
  assert.ok(blocks.length >= 18, `browserCommand has its cases (${blocks.length})`);
  for (const block of blocks) {
    const name = block.slice(0, block.indexOf('"'));
    assert.match(block, /raise\(|ownerPage\(\)|openInternal\(|createBrowserWindow\(/, `${name} opens or raises the browser`);
  }
  // Another program (POST /commands/run) may not flip sync or ad blocking, or pull Edge's data in.
  assert.match(bw, /const OWNER_HAND_ONLY = new Set\(\["sync", "ads-all", "ads-site", "import-edge"\]\);/);
  assert.match(fn, /if \(surface === "bridge" && OWNER_HAND_ONLY\.has\(v\)\) \{\s+return \{ ok: false,/);
  // Alt+Space's lists are the owner's: no agent visit, no agent tab, no InPrivate tab.
  assert.match(bw, /historyPage\(\{ q: first, by: "you", limit: 1000, offset \}\)/);
  assert.match(bw, /tabList\(\)\.filter\(\(t\) => t\.by === "you" && !t\.private\)/);
  const main = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  assert.match(main, /history: \(words, limit\) => browserWindow\.ownerHistory\(words, limit\),/);
  assert.match(main, /tabs: \(\) => browserWindow\.ownerTabs\(\),/);
});

test("Back to the fairy is on a body's menu only while Aither is grown from the fairy", () => {
  assert.ok(leavesOf("avatar-menu", { slotId: "slot0", grownFromFairy: true }).has("avatar.to-fairy"));
  assert.ok(!leavesOf("avatar-menu", { slotId: "slot0" }).has("avatar.to-fairy"), "never a dead row");
});

// ── 2026-11-16: "Reset position  size" and "Stage  characters..." lost their "&" ──
// A single "&" in a native menu label is the keyboard-mnemonic marker and is not drawn.
test("menuText doubles a lone ampersand and keeps an already-doubled one", () => {
  assert.equal(menuText("Reset position & size"), "Reset position && size");
  assert.equal(menuText("Stage && characters"), "Stage && characters");
  assert.equal(menuText("A & B & C"), "A && B && C");
  assert.equal(menuText("no ampersand"), "no ampersand");
  assert.equal(menuText(null), "");
});

test("every native menu row that carries an ampersand escapes it; the palette keeps the plain text", () => {
  const walk = (rows, out = []) => {
    for (const row of rows) {
      if (typeof row.label === "string") out.push(row.label);
      if (Array.isArray(row.submenu)) walk(row.submenu, out);
    }
    return out;
  };
  let sawAmpersand = 0;
  for (const surface of ["tray", "avatar-menu"]) {
    const labels = walk(buildMenu(surface, () => {}, { ctx: { slotId: "slot1" }, submenus: {} }));
    for (const label of labels) {
      // After removing every escaped pair, no lone ampersand may remain.
      assert.ok(!/&/.test(label.replace(/&&/g, "")), `${surface}: "${label}" has an unescaped &`);
      if (label.includes("&&")) sawAmpersand += 1;
    }
  }
  assert.ok(sawAmpersand >= 2, "the registry no longer has the labels this guards (Reset position & size, Stage & characters)");
  const reset = buildMenu("avatar-menu", () => {}, { ctx: { slotId: "slot1" } }).flatMap((r) => (r.submenu ? r.submenu : [r]))
    .find((r) => r.label && r.label.startsWith("Reset position"));
  assert.equal(reset && reset.label, "Reset position && size");
  // The registry's own text is untouched, so the palette / rail / jump list read "&".
  assert.equal(byId("avatar.reset").label, "Reset position & size");
  assert.ok(rowsFor("palette", { slotId: "slot1" }).every((r) => !r.label.includes("&&")));
});

test("Back to the fairy reaches POST /commands/run (palette) only while Aither is grown", () => {
  const rows = (ctx) => new Set(require("./command-registry.cjs").paletteRows(ctx).map((r) => r.id));
  assert.ok(rows({ grownFromFairy: true }).has("avatar.to-fairy"), "the bridge can send her back");
  assert.ok(!rows({}).has("avatar.to-fairy"), "never a dead row");
});

test("Wave 2 router, hotkey, singular-fairy, hand-gesture, and voice-transcribe preservation contracts hold", () => {
  const main = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  const reg = require("./command-registry.cjs");
  for (const id of [
    "app.flamegraph", "app.neurons", "app.tasks", "app.calendar.web",
    "app.skills", "app.fusion", "app.pillars", "app.aitherone", "app.strata",
    "app.mediaforge", "app.iris", "app.eusyra", "app.artcraft",
    "brain.warm_kv", "brain.compact", "brain.prune_stale",
    "explorer.open", "terminal.pwsh", "shell.user-hub", "record.stop",
  ]) {
    assert.ok(reg.byId(id), `${id} missing from command-registry.cjs`);
    assert.ok(main.includes(`"${id}"`), `${id} missing from main.cjs`);
  }
  // Tray uses canonical voice.talk, and hotkeys bind C+A+S+2 -> app.pillars and C+A+S+4 -> app.cmdctr
  assert.match(main, /runCommand\("voice\.talk",\s*undefined,\s*\{\s*surface:\s*"tray"\s*\}/);
  assert.match(main, /\["CommandOrControl\+Alt\+Shift\+2",\s*\(\)\s*=>\s*\{\s*encasingShell\.dispatchAction\?\.\("app\.pillars"\);/);
  assert.match(main, /\["CommandOrControl\+Alt\+Shift\+4",\s*\(\)\s*=>\s*\{\s*encasingShell\.dispatchAction\?\.\("app\.cmdctr"\);/);
  // applyDisplayMode delegates swarm state to displayMode.isSwarmMode / singularDefaults (never hardcoding swarm: true)
  const applyStart = main.indexOf("async function applyDisplayMode(");
  const applySlice = main.slice(applyStart, applyStart + 2600);
  assert.match(applySlice, /displayMode\.isSwarmMode\(next\.mode\)/);
  assert.match(applySlice, /displayMode\.singularDefaults\(next\.mode\)/);
  assert.doesNotMatch(applySlice, /summonFairies\(\s*\{[^}]*swarm:\s*true/);
  // Hand gestures 4f_dl, 4f_dr, 4f_ul/ur, 4f_up -> app.cmdctr, 4f_left/right, 3f_wheel
  assert.match(main, /g === "4f_dl"[\s\S]*?toggleAutoHideLeft/);
  assert.match(main, /g === "4f_dr"[\s\S]*?toggleRight\("connect"\)/);
  assert.match(main, /g === "4f_ul" \|\| g === "4f_ur"[\s\S]*?!ev \|\| !ev\.handled[\s\S]*?snapWindow/);
  assert.match(main, /g === "4f_up"[\s\S]*?dispatchAction\("app\.cmdctr"\)/);
  assert.match(main, /g === "4f_left" \|\| g === "4f_right"[\s\S]*?switchVirtualDesktop/);
  // Caller's desk:voice-transcribe hotfix preserved intact
  assert.match(main, /if\s*\(\s*shimText\s*!==\s*null\s*\)/);
  assert.match(main, /hostSttFailed/);
  assert.match(main, /\/app\/AitherOS\/Library[\s\S]*?local speech recognizer timed out \(https:\/\/127\.0\.0\.1:8084\)/);
});
