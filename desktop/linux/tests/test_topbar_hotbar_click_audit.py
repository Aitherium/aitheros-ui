"""Exhaustive click-everything audit tests for Waybar, Topbars, Hotbar, Palette, Agent-Do, Decisions, A2UI & awkit-shell."""
from __future__ import annotations

import http.server
import importlib.machinery
import importlib.util
import json
import re
import socketserver
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parents[3]
LINUX_DIR = REPO_ROOT / "desktop" / "linux"
AWKIT_DIR = REPO_ROOT / "packages" / "awkit-shell"
DESK_ELEC = REPO_ROOT / "apps" / "desk" / "electron"

if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))


def _load_script(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def _start_http_stub(handler_cls):
    class _Srv(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    srv = _Srv(("127.0.0.1", 0), handler_cls)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


# ── 1. Waybar Dual & Unified Topbar Click Audit ──────────────────────────────

def test_waybar_all_click_handlers_exist_and_pango_safe():
    dual = json.loads((LINUX_DIR / "waybar.jsonc").read_text(encoding="utf-8"))
    uni = json.loads((LINUX_DIR / "waybar-unified.jsonc").read_text(encoding="utf-8"))
    taskbar = json.loads((LINUX_DIR / "waybar-taskbar.jsonc").read_text(encoding="utf-8"))

    # Parity on sysops (left=toggle, middle=calm, right=sysops pulldown) and workspace middle-click
    assert dual["custom/sysops"]["on-click"] == uni["custom/sysops"]["on-click"]
    assert dual["custom/sysops"]["on-click-middle"] == uni["custom/sysops"]["on-click-middle"]
    assert dual["custom/sysops"]["on-click-right"] == uni["custom/sysops"]["on-click-right"]
    assert "awnix-radial" in dual["custom/workspace"]["on-click-middle"]
    assert "awnix-radial" in uni["custom/workspace"]["on-click-middle"]

    # Zero unescaped '&' in custom/pulse Pango tooltip
    assert "Mission Control & Fleet Pulse" not in dual["custom/pulse"]["exec"]
    assert "Mission Control &amp; Fleet Pulse" in dual["custom/pulse"]["exec"]
    assert "Mission Control &amp; Fleet Pulse" in uni["custom/pulse"]["exec"]

    # Every $HOME/.local/bin/<tool> invoked by any on-click* or exec exists in desktop/linux/ or known external CLI
    known_external = {"awdesk", "awdive", "adk", "awsh"}
    bin_re = re.compile(r"\$HOME/\.local/bin/([a-zA-Z0-9_.-]+)")
    for fname, cfg in (("waybar.jsonc", dual), ("waybar-unified.jsonc", uni), ("waybar-taskbar.jsonc", taskbar)):
        for mod_name, mod_cfg in cfg.items():
            if not isinstance(mod_cfg, dict):
                continue
            for key in ("exec", "on-click", "on-click-right", "on-click-middle", "on-scroll-up", "on-scroll-down"):
                val = mod_cfg.get(key)
                if not isinstance(val, str):
                    continue
                for m in bin_re.finditer(val):
                    tool = m.group(1)
                    if tool in known_external:
                        continue
                    assert (LINUX_DIR / tool).is_file(), f"{fname} [{mod_name}.{key}] invokes missing binary {tool!r}"


# ── 2. awnix-shell-mode Subcommands, Popups & Guards ─────────────────────────

def test_shell_mode_hud_subcommand_taskbar_and_standalone_guards(monkeypatch):
    sm = _load_script("awnix_shell_mode_click_audit", LINUX_DIR / "awnix-shell-mode")
    launched: List[str] = []
    spawned: List[str] = []

    monkeypatch.setattr(sm, "_launch", lambda cmd: launched.append(str(cmd)))
    monkeypatch.setattr(sm, "_pid_alive", lambda _p: 0)
    monkeypatch.setattr(sm, "_spawn_self", lambda *a: spawned.append(" ".join(a)))

    # _dispatch_taskbar_cmd routes calendar/clock -> :9446/calendar and hud/models/gpu -> awnix-shell-mode hud
    assert sm._dispatch_taskbar_cmd({"action": "calendar"})["ok"] is True
    assert any("127.0.0.1:9446/calendar" in c for c in launched)
    launched.clear()
    assert sm._dispatch_taskbar_cmd({"action": "hud"})["ok"] is True
    assert any("awnix-shell-mode" in c and "hud" in c for c in launched)

    # main(["awnix-shell-mode", "hud"]) MUST succeed and spawn --hud=system instead of exiting 2!
    rc = sm.main(["awnix-shell-mode", "hud"])
    assert rc == 0
    assert "--hud=system" in spawned

    # Static guards for standalone workspace settings, optional binaries, and Clear Stale fallback
    src = (LINUX_DIR / "awnix-shell-mode").read_text(encoding="utf-8")
    assert 'if ws_url' in src, "Workspace Settings must guard empty standalone ws_url"
    assert 'shutil.which("pavucontrol")' in src
    assert 'shutil.which("nm-connection-editor")' in src
    assert 'shutil.which("blueman-manager")' in src
    assert '_record_local_resolution' in src
    assert 'if not cleared_remote:' in src
    assert '_contextd_neg_cached' in src


# ── 3. awnix-mmo-hotbar Fork-Bomb Fix & 4-Tier Decks ─────────────────────────

def test_hotbar_toggle_left_no_fork_bomb_and_four_tier_decks(monkeypatch):
    hb = _load_script("awnix_hotbar_click_audit", LINUX_DIR / "awnix-mmo-hotbar")
    launched: List[str] = []
    monkeypatch.setattr(hb, "_launch", lambda cmd, **_kw: launched.append(str(cmd)))

    rc = hb.main(["awnix-mmo-hotbar", "--toggle-left"])
    assert rc == 0
    assert len(launched) == 1
    assert "awnix-mmo-hotbar" not in launched[0], f"Fork bomb regression: {launched[0]}"
    assert "awnix-shell-mode" in launched[0] and "left-mode toggle" in launched[0]

    # All 4 tiers produce valid 10-slot decks with zero silent --context dead clicks
    for tier in ("hearth", "aitheros", "uprizeos", "fairies"):
        deck = hb.get_tier_adaptive_deck(tier)
        slots = deck.get("slots") or []
        assert len(slots) == 10, f"Tier {tier} deck expected 10 slots, got {len(slots)}"
        for sl in slots:
            cmd = str(sl.get("cmd") or "").strip()
            assert cmd, f"Empty command in tier {tier} slot {sl}"
            assert not cmd.endswith("awnix-palette --context"), f"Silent dead click in {tier}: {cmd}"
        if tier == "hearth":
            labels = " ".join(f"{s.get('label', '')} {s.get('desc', '')}".lower() for s in slots)
            for banned in ("molora", "swarm", "a2a", "osint", "workos", "company brain"):
                assert banned not in labels, f"HomeOS deck leaked jargon {banned!r}"


# ── 4. awnix-palette Catalog, Radial Snaps, Dedup & HomeOS Filter ────────────

def test_palette_radial_snaps_dedup_context_ui_and_homeos_filter(tmp_path: Path):
    pal = _load_script("awnix_palette_click_audit", LINUX_DIR / "awnix-palette")

    # Zero duplicate QUICK_CONTROLS IDs
    ids = [q["id"] for q in pal.QUICK_CONTROLS]
    assert len(ids) == len(set(ids)), f"Duplicate QUICK_CONTROLS ids: {[i for i in ids if ids.count(i) > 1]}"

    # Radial slices use valid `awnix-stage --snap` flag and `~/.local/bin/awnix-artcraft`
    radial_cmds = {s["id"]: s["cmd"] for s in pal.RADIAL_SLICES}
    assert radial_cmds["snap-left"] == "awnix-stage --snap left"
    assert radial_cmds["snap-right"] == "awnix-stage --snap right"
    assert radial_cmds["snap-max"] == "awnix-stage --snap max"
    assert radial_cmds["artcraft"] == "~/.local/bin/awnix-artcraft"

    # Context inspector launches visible --context-ui (not silent --context)
    ctx_ctrl = next(q for q in pal.QUICK_CONTROLS if q["id"] == "ctrl-context-inspect")
    assert "--context-ui" in ctx_ctrl["cmd"]

    # HomeOS hides developer/enterprise .desktop apps too
    fake_apps = tmp_path / "apps"
    fake_apps.mkdir()
    for fname, name, comment in (
        ("aither-swarm.desktop", "Aither Swarm", "Multi-agent swarm orchestrator"),
        ("awnix-awsh.desktop", "AitherShell (awsh)", "Terminal harness"),
        ("aither-code.desktop", "Aither Code", "Coding CLI"),
        ("awnix-doctor.desktop", "Aither Doctor", "Diagnostics"),
        ("family-photos.desktop", "Family Photos", "Browse local family pictures"),
    ):
        (fake_apps / fname).write_text(
            f"[Desktop Entry]\nType=Application\nName={name}\nComment={comment}\nExec=true\n",
            encoding="utf-8",
        )
    home_cat = pal.build_catalog(os_tier="hearth", app_dirs=[fake_apps], rolodex_cfg_dir=tmp_path / "r", include_bundled_extensions=False)
    home_titles = " | ".join(i["title"].lower() for i in home_cat)
    assert "family photos" in home_titles
    for leaked in ("aither swarm", "awsh", "aither code", "aither doctor"):
        assert leaked not in home_titles, f"HomeOS leaked desktop app {leaked!r}"

    # All prefixes parse cleanly
    assert pal.parse_query("? how does calm mode work") == ("ask", "how does calm mode work")
    assert pal.parse_query("! click save") == ("drive", "click save")
    assert pal.parse_query("= 2 + 2") == ("calc", "2 + 2")


# ── 5. awnix-agent-do, awnix-decisions & awnix-a2ui-host Click Audits ────────

def test_agent_do_decisions_and_a2ui_click_fixes(tmp_path: Path):
    ado_src = (LINUX_DIR / "awnix-agent-do").read_text(encoding="utf-8")
    assert "Ask GobboNet" in ado_src
    assert "No active app window detected to pin" in ado_src
    assert 'shutil.which("awnix-dictate")' in ado_src

    dec = _load_script("awnix_decisions_click_audit", LINUX_DIR / "awnix-decisions")
    dec_src = (LINUX_DIR / "awnix-decisions").read_text(encoding="utf-8")
    assert 'if (e.key === "Enter")' in dec_src
    assert "answer failed:" in dec_src

    # Verify answer_local_decision forwards to Mission Control (:9446) when awdesk is offline
    mc_hits: List[str] = []

    class _McH(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            return

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or "0")
            self.rfile.read(n)
            mc_hits.append(self.path)
            raw = json.dumps({"ok": True}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv, base = _start_http_stub(_McH)
    orig_mc = dec.MC_BASE
    try:
        dec.MC_BASE = base
        res = dec.answer_local_decision("card-test-1", "approve", awdesk_base="http://127.0.0.1:1", home=tmp_path)
        assert res["ok"] is True
        assert res["awdesk_synced"] is True
        assert "/api/decisions/card-test-1/answer" in mc_hits
    finally:
        dec.MC_BASE = orig_mc
        srv.shutdown()
        srv.server_close()

    # Verify awnix-a2ui-host dispatches mcp-invoke: buttons via invoke_mcp_tool (not /bin/sh -c)
    a2ui_src = (LINUX_DIR / "awnix-a2ui-host").read_text(encoding="utf-8")
    assert 'if c_str.startswith("mcp-invoke:"):' in a2ui_src
    assert "invoke_mcp_tool(tname" in a2ui_src


# ── 6. Cross-OS awkit-shell & encasing-shell.cjs Exhaustive Click Audit ──────

def test_awkit_shell_all_surfaces_commands_preload_and_cross_os_handlers():
    manifest = json.loads((AWKIT_DIR / "shared" / "hotbar-manifest.json").read_text(encoding="utf-8"))
    manifest_raw = json.dumps(manifest)
    assert "foot --title=" not in manifest_raw, "Retired foot terminal found in hotbar-manifest.json"
    assert "~/.local/bin/artcraft\"" not in manifest_raw, "Legacy bare artcraft path found in hotbar-manifest.json"
    assert "pavucontrol" not in manifest_raw, "Unchecked pavucontrol found in hotbar-manifest.json"

    enc = (DESK_ELEC / "encasing-shell.cjs").read_text(encoding="utf-8")
    preload = (DESK_ELEC / "encasing-shell-preload.cjs").read_text(encoding="utf-8")
    main_cjs = (DESK_ELEC / "main.cjs").read_text(encoding="utf-8")
    cmd_reg = (DESK_ELEC / "command-registry.cjs").read_text(encoding="utf-8") if (DESK_ELEC / "command-registry.cjs").exists() else ""
    combined = enc + "\n" + main_cjs + "\n" + cmd_reg

    # Zero hardcoded owner paths / tunnels
    assert "garg-company-brain" not in enc
    assert "E%3A%5CAither-Media" not in enc
    beadspace = (AWKIT_DIR / "surfaces" / "aither-beadspace.html").read_text(encoding="utf-8")
    assert "bold-ridge-b150" not in beadspace

    # Cross-OS (win32 / darwin / linux) handlers present in encasing-shell.cjs
    assert 'process.platform === "darwin"' in enc
    assert '["-c", "1", "-W", "2000", ip]' in enc
    assert 'audioSpawner("afplay"' in enc
    assert '"get volume settings"' in enc
    assert 'x-apple.systempreferences:com.apple.BluetoothSettings' in enc
    assert 'x-apple.systempreferences:com.apple.Network-Settings.extension' in enc
    assert 'x-apple.systempreferences:com.apple.Accessibility-Settings.extension?Zoom' in enc
    assert '"aither-shell:widgets-get"' in enc
    assert '"aither-shell:widgets-undo"' in enc

    # Every command across ALL awkit-shell surfaces resolves to a real handler
    for p in sorted((AWKIT_DIR / "surfaces").glob("*.html")):
        txt = p.read_text(encoding="utf-8")
        cmds = set()
        for rx in (
            r'data-cmd="([^"]+)"',
            r'api\.run\??\.\(\s*["\']([^"\']+)["\']',
            r'aitherShell\.run\??\.\(\s*["\']([^"\']+)["\']',
            r'runDeskCmd\(\s*["\']([^"\']+)["\']',
            r'\bcmd:\s*["\']([^"\']+)["\']',
            r'\bact:\s*["\']([^"\']+)["\']',
        ):
            for m in re.finditer(rx, txt):
                c = m.group(1).strip()
                if c in ("__rolodex", "gpu", "adk doctor", "fleet", "clear") or c.startswith(("blade:", "awsh ")):
                    continue
                cmds.add(c)
        for c in sorted(cmds):
            ok = (
                f'"{c}"' in combined
                or f"'{c}'" in combined
                or (c.startswith("fusion.preset:") and "fusion.preset:" in enc)
                or (c.startswith("aw.") and 'cmd.startsWith("aw.")' in enc)
                or (c.startswith("input.key.") and "input.key." in combined)
                or (c.startswith("app.openaw:") and 'cmd.startsWith("app.openaw:")' in enc)
            )
            assert ok, f"Dead command {c!r} in {p.name} has no handler in encasing-shell.cjs / main.cjs"

    # Every window.aitherShell method called by topbar/workspace-menu/hotbar/launcher/uprizeos/beadspace/tenant is exposed
    exposed = set(re.findall(r"^\s*([a-zA-Z0-9_]+)\s*:\s*\(", preload, re.M))
    for fname in (
        "encasing-shell-topbar.html",
        "encasing-shell-hotbar.html",
        "encasing-shell-launcher.html",
        "encasing-shell-workspace-menu.html",
        "uprizeos-shell.html",
        "aither-beadspace.html",
        "tenant-shell.html",
    ):
        txt = (AWKIT_DIR / "surfaces" / fname).read_text(encoding="utf-8")
        used = set(re.findall(r"\b(?:api|aitherShell)\.([a-zA-Z0-9_]+)\s*(?:\?\.)?\(", txt))
        missing = sorted(used - exposed)
        assert not missing, f"{fname} calls unexposed preload methods: {missing}"

    # Verify topbar termBtn right-click matches tooltip ("awsh") and uprizeos F1-F10 are wired
    topbar = (AWKIT_DIR / "surfaces" / "encasing-shell-topbar.html").read_text(encoding="utf-8")
    assert 'harness: "awsh"' in topbar
    uprize = (AWKIT_DIR / "surfaces" / "uprizeos-shell.html").read_text(encoding="utf-8")
    assert "const FKEY_COMMANDS =" in uprize
    assert 'api.run(mappedCmd)' in uprize
