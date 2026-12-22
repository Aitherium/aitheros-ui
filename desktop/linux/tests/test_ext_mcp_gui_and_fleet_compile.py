"""Tests for G3 + G5: OS Extension MCP server, GUI surfaces (Palette + Control Center),
and Fleet auto-compilation of Hyprland extension rules."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
FLEET_CHECKIN_BIN = LINUX_DIR / "awnix-fleet-checkin"
PALETTE_BIN = LINUX_DIR / "awnix-palette"
CC_BIN = LINUX_DIR / "awnix-control-center"
EXT_MCP_BIN = LINUX_DIR / "awnix-ext-mcp"
EXT_LIB = LINUX_DIR / "awnix_extensions.py"


def _load_mod(name: str, path: Path) -> Any:
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def _sample_manifest(
    ext_id: str = "sketch-pad",
    *,
    name: str = "Sketch Pad",
    role: str = "utility",
    runtime: str = "web-host",
    entry: str = "awnix-media-viewer",
    capabilities: List[str] | None = None,
    smoke_cmd: List[str] | None = None,
) -> Dict[str, Any]:
    return {
        "schema": 1,
        "id": ext_id,
        "name": name,
        "role": role,
        "runtime": runtime,
        "entry": entry,
        "app_id": f"chrome-127.0.0.1__ext_{ext_id}-Default",
        "alt_classes": [f"awnix-ext-{ext_id}"],
        "window": {
            "floating": True,
            "width": 980,
            "height": 680,
            "min_width": 480,
            "min_height": 320,
            "center": True,
            "opacity": 1.0,
            "bordersize": 1,
        },
        "single_instance": True,
        "capabilities": capabilities if capabilities is not None else ["theme", "clipboard", "canvas-draw"],
        "requires": [{"cmd": "python3"}],
        "smoke_cmd": smoke_cmd if smoke_cmd is not None else [sys.executable, "-c", "print('ok')"],
        "desktop_entry": {
            "generic_name": "Vector Scratchpad",
            "comment": "Fast spatial drawing utility",
            "categories": ["Utility", "Graphics"],
            "terminal": False,
            "icon": "applications-graphics",
            "mime_types": [],
        },
    }


def test_hygiene_permissions_and_layershell_ordering():
    assert EXT_MCP_BIN.is_file()
    assert os.access(EXT_MCP_BIN, os.X_OK), "awnix-ext-mcp must be executable (0755)"

    for path in (FLEET_CHECKIN_BIN, PALETTE_BIN, CC_BIN, EXT_MCP_BIN, Path(__file__).resolve()):
        raw = path.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {path}"
        txt = raw.decode("utf-8")
        assert "/home/" + "wzns" not in txt, f"Hardcoded user home in {path}"
        assert "/run/user/" + "1000" not in txt, f"Hardcoded runtime UID dir in {path}"
        assert "Ae" + "ther" not in txt, f"Disallowed spelling in {path}"

    # Verify Gtk4LayerShell preload stays strictly before `import gi` in both GTK4 apps
    for gtk_bin in (PALETTE_BIN, CC_BIN):
        src = gtk_bin.read_text(encoding="utf-8")
        cdll_pos = src.find('ctypes.CDLL("libgtk4-layer-shell.so.0"')
        assert cdll_pos > 0, f"Missing libgtk4-layer-shell preload in {gtk_bin.name}"
        gi_gtk_pos = src.find('gi.require_version("Gtk", "4.0")')
        assert gi_gtk_pos > cdll_pos, f"LayerShell preload must precede Gtk4 gi import in {gtk_bin.name}"


def test_fleet_checkin_auto_compiles_extension_hypr_rules_and_discovers_mcp(tmp_path: Path):
    fc = _load_mod("awnix_fc_g5_test", FLEET_CHECKIN_BIN)
    assert "awnix-ext-mcp" in fc.BIN_FILES

    # Build isolated synthetic repo containing an executable awnix-ext-mcp + valid extension manifest
    repo_root = tmp_path / "repo"
    src_linux = repo_root / "desktop" / "linux"
    ext_dir = src_linux / "extensions"
    ext_dir.mkdir(parents=True)

    mcp_stub = src_linux / "awnix-ext-mcp"
    mcp_stub.write_text("#!/usr/bin/env python3\nprint('mcp')\n", encoding="utf-8")
    os.chmod(mcp_stub, 0o755)

    manifest = _sample_manifest("fleet-notes", name="Fleet Notes", role="app", capabilities=["theme", "notes"])
    (ext_dir / "fleet-notes.extension.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    discovered = fc._discover_managed_bins(src_linux)
    assert "awnix-ext-mcp" in discovered

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    hypr_cmds: List[List[str]] = []

    def _fake_run_cmd(argv, timeout=45, env=None):
        if argv and argv[0] == "hyprctl":
            hypr_cmds.append(list(argv))
        return (0, "", "")

    # 1. Dry-run must NOT write 95-awnix-extensions.conf or call hyprctl reload
    rc_dry, rec_dry = fc.run_checkin(
        trigger="manual",
        source_dir=repo_root,
        dry_run=True,
        home=fake_home,
        run_cmd=_fake_run_cmd,
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc_dry == 0
    conf_path = fake_home / ".config" / "hypr" / "conf.d" / "95-awnix-extensions.conf"
    assert not conf_path.exists()
    assert rec_dry["extension_rules"]["status"] == "would_compile"
    assert hypr_cmds == []

    # 2. Live checkin into isolated tmp_path home syncs manifest & auto-compiles 95-awnix-extensions.conf
    #    while skipping live hyprctl reload (home != Path.home()).
    rc1, rec1 = fc.run_checkin(
        trigger="manual",
        source_dir=repo_root,
        home=fake_home,
        run_cmd=_fake_run_cmd,
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc1 == 0 and rec1["status"] == "converged"
    assert (fake_home / ".local" / "bin" / "awnix-ext-mcp").is_file()
    assert (fake_home / ".local" / "share" / "awnix" / "extensions" / "fleet-notes" / "extension.json").is_file()
    assert conf_path.is_file(), "95-awnix-extensions.conf must be auto-compiled after syncing extensions"

    conf_bytes = conf_path.read_bytes()
    assert b"\r\n" not in conf_bytes
    conf_text = conf_bytes.decode("utf-8")
    assert "chrome-127\\.0\\.0\\.1__ext_fleet-notes-Default" in conf_text
    assert "windowrulev2 = float," in conf_text
    assert rec1["extension_rules"]["ok"] is True
    assert rec1["extension_rules"]["compiled"] is True
    assert rec1["extension_rules"]["reloaded"] is False
    assert "hypr-conf.d/95-awnix-extensions.conf" in rec1["changed_files"]

    # 3. Second checkin is strictly idempotent (zero changes, up_to_date)
    rc2, rec2 = fc.run_checkin(
        trigger="manual",
        source_dir=repo_root,
        home=fake_home,
        run_cmd=_fake_run_cmd,
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc2 == 0 and rec2["status"] == "up_to_date"
    assert rec2["changed_files"] == []

    # 4. CLI fallback path works when awnix_extensions module import returns None
    cli_calls: List[List[str]] = []
    orig_loader = fc._load_extensions_module
    try:
        fc._load_extensions_module = lambda source_linux=None, home=None: None
        fb = fc.compile_extension_hypr_rules(
            fake_home,
            source_linux=LINUX_DIR,
            dry_run=False,
            reload_hypr=True,
            run_cmd=lambda argv, timeout=15, env=None: (cli_calls.append(list(argv)) or (0, "{}", "")),
        )
        assert fb["ok"] is True and fb["method"] == "cli" and fb["reloaded"] is False
        assert cli_calls and "compile-rules" in cli_calls[0] and "--no-reload" in cli_calls[0]
    finally:
        fc._load_extensions_module = orig_loader


def test_palette_loads_indexes_verifies_extensions_and_routes_wm(tmp_path: Path):
    pal = _load_mod("awnix_palette_ext_test", PALETTE_BIN)
    ext_reg = _load_mod("awnix_ext_for_pal_test", EXT_LIB)

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    mf = _sample_manifest(
        "sketch-pad",
        name="Spatial Sketch Pad",
        role="utility",
        runtime="web-host",
        entry=str(tmp_path / "www"),
        capabilities=["theme", "pin-canvas", "stylus-ink"],
    )
    (tmp_path / "www").mkdir()
    (tmp_path / "www" / "index.html").write_text("<h1>Sketch</h1>", encoding="utf-8")

    reg = ext_reg.register_extension(
        mf,
        verify=True,
        live_wm_smoke=False,
        home=fake_home,
        reload_hypr=False,
        include_bundled=False,
    )
    assert reg["ok"] is True

    # Load extension items from isolated home
    ext_items = pal.load_extension_items(home=fake_home, include_bundled=False)
    launch_item = next(i for i in ext_items if i["id"] == "ext:sketch-pad")
    verify_item = next(i for i in ext_items if i["id"] == "ext-verify:sketch-pad")
    assert launch_item["group"] == "Extensions"
    assert launch_item["badge"] == "EXT"
    assert "awnix-host" in launch_item["cmd"] and "--id sketch-pad" in launch_item["cmd"]
    assert verify_item["kind"] == "extension-verify"
    assert "awnix-ext verify sketch-pad" in verify_item["cmd"]

    # Searchable in build_catalog + search_grouped by name, id, role, AND capability!
    cat = pal.build_catalog(
        rolodex_cfg_dir=tmp_path / "rolodex",
        app_dirs=[],
        extensions_home=fake_home,
        include_bundled_extensions=False,
    )
    for query in ("Spatial Sketch", "sketch-pad", "utility", "stylus-ink", "verify sketch"):
        _mode, _term, groups = pal.search_grouped(query, cat)
        found_ids = {it["id"] for g in groups for it in g["items"]}
        if query.startswith("verify"):
            assert "ext-verify:sketch-pad" in found_ids, f"Query {query!r} missed verify action"
        else:
            assert "ext:sketch-pad" in found_ids, f"Query {query!r} missed extension item"

    # Quick verify helper runs preflight accurately
    vres = pal.verify_extension_preflight("sketch-pad", home=fake_home, include_bundled=False)
    assert vres["ok"] is True and "[PASS]" in vres["summary"]

    # Palette minimize & special:minimized restore route cleanly through awnix_wm without settiled
    wm_calls: List[tuple] = []

    class _FakeWM:
        def list_clients(self):
            return [{"address": "0xabc123", "pid": 4242, "class": "com.aitherium.awnix.palette"}]

        def minimize_window(self, addr, **kwargs):
            wm_calls.append(("minimize", addr, kwargs))
            return {"ok": True, "address": addr, "parked": True}

        def restore_window(self, addr, **kwargs):
            wm_calls.append(("restore", addr, kwargs))
            return {"ok": True, "address": addr}

        def hypr_batch(self, cmds):
            wm_calls.append(("batch", list(cmds)))
            return True

    fake_wm = _FakeWM()
    assert pal._minimize_palette_window(pid=4242, wm_mod=fake_wm) is True
    assert wm_calls[0][0] == "minimize" and wm_calls[0][1] == "0xabc123"
    assert wm_calls[0][2]["target_special"] == "special:minimized"

    # Restore via toggle_existing_palette routes through awnix_wm.restore_window when dispatch_fn is None
    pf = tmp_path / "palette.pid"
    fake_proc = tmp_path / "proc"
    (fake_proc / "4242").mkdir(parents=True)
    (fake_proc / "4242" / "cmdline").write_bytes(b"python3\x00/usr/bin/awnix-palette\x00")
    pf.write_text("4242\n", encoding="utf-8")
    min_clients = json.dumps([
        {"address": "0xabc123", "pid": 4242, "class": "com.aitherium.awnix.palette", "workspace": {"name": "special:minimized"}}
    ])
    assert pal.toggle_existing_palette(
        pf,
        proc_root=fake_proc,
        clients_json=min_clients,
        active_ws_json='{"id": 2}',
        wm_mod=fake_wm,
    ) is True
    assert any(c[0] == "restore" and c[1] == "0xabc123" and c[2]["target_ws"] == 2 and c[2]["retile_if_tile_mode"] is False for c in wm_calls)


def test_control_center_extensions_helpers_preserve_valid_tabs(tmp_path: Path):
    cc = _load_mod("awnix_cc_ext_test", CC_BIN)
    ext_reg = _load_mod("awnix_ext_for_cc_test", EXT_LIB)

    # Must NOT alter VALID_TABS or ANDROID_DOMAINS!
    assert cc.VALID_TABS == ("wifi", "bluetooth", "audio", "display", "gaming", "aither")
    assert cc.ANDROID_DOMAINS == ("fleet", "fairies", "local_ai", "system", "gaming", "aither")
    assert cc.DOMAIN_TAB_MAP["extensions"] == "aither"
    assert cc.DOMAIN_TAB_MAP["ext"] == "aither"
    assert cc.parse_daemon_command("show extensions") == ("show", "aither")

    # Control Center UI source embeds OS Extensions panel buttons cleanly inside `aither` tab
    cc_src = CC_BIN.read_text(encoding="utf-8")
    for marker in ("OS EXTENSIONS", "Compile Rules", "Live Smoke", "list_os_extensions", "remove_os_extension"):
        assert marker in cc_src

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    mf = _sample_manifest("cc-demo", name="CC Demo Tool", role="app", capabilities=["theme", "notify"])
    reg = ext_reg.register_extension(mf, verify=True, home=fake_home, reload_hypr=False, include_bundled=False)
    assert reg["ok"] is True

    # 1. List shows user extension with role & capability badges
    listed = cc.list_os_extensions(home=fake_home, include_bundled=False)
    assert len(listed) == 1
    assert listed[0]["id"] == "cc-demo"
    assert listed[0]["role"] == "app"
    assert listed[0]["capabilities"] == ["theme", "notify"]
    assert listed[0]["source"] == "user" and listed[0]["removable"] is True

    # 2. Launch builds argv and invokes spawner
    spawned: List[List[str]] = []
    lres = cc.launch_os_extension("cc-demo", home=fake_home, include_bundled=False, spawner=spawned.append)
    assert lres["ok"] is True and len(spawned) == 1 and "awnix-media-viewer" in spawned[0][0]

    # 3. Verify preflight passes cleanly
    vres = cc.verify_os_extension("cc-demo", live_smoke=False, home=fake_home, include_bundled=False)
    assert vres["ok"] is True and "PASS" in vres["summary"]

    # 4. Compile rules writes 95-awnix-extensions.conf into isolated home without live Hyprland reload
    cres = cc.compile_os_extension_rules(home=fake_home, include_bundled=False)
    assert cres["ok"] is True and cres["reloaded"] is False and cres["extension_count"] == 1
    assert Path(cres["hypr_conf_path"]).is_file()

    # 5. Remove deletes user manifest + .desktop and recompiles rules
    rres = cc.remove_os_extension("cc-demo", home=fake_home, include_bundled=False)
    assert rres["ok"] is True and rres["removed_manifest"] is True
    assert cc.list_os_extensions(home=fake_home, include_bundled=False) == []


def test_awnix_ext_mcp_jsonrpc_stdio_all_six_tools_and_selftest(tmp_path: Path):
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    scaffold_dir = tmp_path / "mcp-pad"

    # Exercise JSON-RPC 2.0 stdio server end-to-end across initialize, tools/list, all 6 tools, and error handling
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "ext_init",
                "arguments": {"id": "mcp-pad", "name": "MCP Pad", "runtime": "web-host", "out_dir": str(scaffold_dir)},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "ext_register",
                "arguments": {
                    "manifest_path": str(scaffold_dir / "extension.json"),
                    "verify": True,
                    "live_smoke": False,
                    "reload_hypr": False,
                    "include_bundled": False,
                    "home": str(fake_home),
                },
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "ext_list", "arguments": {"user_only": True, "home": str(fake_home)}},
        },
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {"name": "ext_inspect", "arguments": {"id": "mcp-pad", "home": str(fake_home)}},
        },
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {"name": "ext_verify", "arguments": {"id": "mcp-pad", "live_smoke": False, "home": str(fake_home)}},
        },
        {
            "jsonrpc": "2.0",
            "id": 8,
            "method": "tools/call",
            "params": {
                "name": "ext_remove",
                "arguments": {"id": "mcp-pad", "reload_hypr": False, "include_bundled": False, "home": str(fake_home)},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {"name": "no_such_tool", "arguments": {}},
        },
    ]

    proc = subprocess.run(
        [sys.executable, str(EXT_MCP_BIN)],
        input="".join(json.dumps(r) + "\n" for r in requests),
        capture_output=True,
        text=True,
        timeout=20.0,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    resps = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    by_id = {r["id"]: r for r in resps}
    assert len(by_id) == 9

    assert by_id[1]["result"]["serverInfo"]["name"] == "awnix-ext-mcp"
    tool_names = [t["name"] for t in by_id[2]["result"]["tools"]]
    assert tool_names == ["ext_list", "ext_inspect", "ext_init", "ext_register", "ext_verify", "ext_remove"]

    def _parsed(rid: int) -> Dict[str, Any]:
        res = by_id[rid]["result"]
        assert res["isError"] is False, res
        return json.loads(res["content"][0]["text"])

    assert _parsed(3)["ok"] is True
    assert _parsed(4)["ok"] is True and _parsed(4)["rolled_back"] is False
    listed = _parsed(5)
    assert listed["ok"] is True and listed["count"] == 1 and listed["extensions"][0]["id"] == "mcp-pad"
    insp = _parsed(6)
    assert insp["ok"] is True and insp["source"] == "user" and any("mcp-pad" in r for r in insp["hypr_rules"])
    ver = _parsed(7)
    assert ver["ok"] is True and ver["preflight"]["ok"] is True
    rem = _parsed(8)
    assert rem["ok"] is True and rem["removed_manifest"] is True
    assert "error" in by_id[9] and by_id[9]["error"]["code"] == -32602

    # Verify live_smoke path invokes awnix_extensions._run_live_wm_smoke cleanly
    mcp_mod = _load_mod("awnix_ext_mcp_unit_test", EXT_MCP_BIN)
    mf = _sample_manifest("smoke-demo", name="Smoke Demo")
    assert mcp_mod.dispatch_tool(
        "ext_register",
        {"manifest": mf, "verify": True, "reload_hypr": False, "include_bundled": False, "home": str(fake_home)},
    )["ok"] is True
    smoke_calls: List[str] = []
    orig_smoke = mcp_mod.ext_reg._run_live_wm_smoke
    try:
        mcp_mod.ext_reg._run_live_wm_smoke = lambda eid, home=None: (
            smoke_calls.append(eid) or {"ok": True, "ext": eid, "steps": ["launch", "minimize", "restore", "close"]}
        )
        v_live = mcp_mod.dispatch_tool("ext_verify", {"id": "smoke-demo", "live_smoke": True, "home": str(fake_home)})
        assert v_live["ok"] is True and smoke_calls == ["smoke-demo"] and v_live["live_wm_smoke"]["ok"] is True
    finally:
        mcp_mod.ext_reg._run_live_wm_smoke = orig_smoke

    # Verify --self-test CLI succeeds cleanly
    st = subprocess.run(
        [sys.executable, str(EXT_MCP_BIN), "--self-test"],
        capture_output=True,
        text=True,
        timeout=20.0,
        check=False,
    )
    assert st.returncode == 0, st.stderr
    st_json = json.loads(st.stdout)
    assert st_json["ok"] is True and st_json["tools"] == 6
