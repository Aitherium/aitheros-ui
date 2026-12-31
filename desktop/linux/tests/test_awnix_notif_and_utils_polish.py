"""Wave 2C-2 tests: Unified Notification Center & DND History + Obsidian DarkGlass polish across biometrics, voice & system utilities."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, List, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
LINUX_DIR = REPO_ROOT / "desktop" / "linux"

ALL_OWNED_UTILS = [
    LINUX_DIR / "awnix-control-center",
    LINUX_DIR / "aither-hello",
    LINUX_DIR / "aither-hellod",
    LINUX_DIR / "awnix-voice",
    LINUX_DIR / "awnix-voice-remote",
    LINUX_DIR / "awnix-dictate",
    LINUX_DIR / "awnix-read-aloud",
    LINUX_DIR / "awnix-nexus",
    LINUX_DIR / "awnix-nexus-server",
    LINUX_DIR / "awnix-console-app",
    LINUX_DIR / "awnix-console-ui",
    LINUX_DIR / "awnix-security",
    LINUX_DIR / "awnix-support",
    LINUX_DIR / "awnix-support-hud",
    LINUX_DIR / "awnix-manual",
]

DISALLOWED_SPRAWL_RADII_PX = {4, 5, 7, 9, 10, 11, 13, 14, 15, 18}


def _load_script(mod_name: str, path: Path) -> Any:
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    loader = importlib.machinery.SourceFileLoader(mod_name, str(path))
    spec = importlib.util.spec_from_loader(mod_name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    loader.exec_module(mod)
    return mod


def _extract_border_radii_px(text: str) -> List[int]:
    vals: List[int] = []
    for match in re.finditer(r"border-radius\s*:\s*([^;}\n]+)", text, flags=re.IGNORECASE):
        for px in re.findall(r"(\d+(?:\.\d+)?)px", match.group(1)):
            vals.append(int(round(float(px))))
    return vals


def _check_html_scripts(html: str, label: str) -> None:
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, flags=re.S | re.I)
    for idx, js in enumerate(scripts):
        if not js.strip():
            continue
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
            tf.write(js)
            tpath = Path(tf.name)
        try:
            res = subprocess.run(["node", "--check", str(tpath)], capture_output=True, text=True, check=False)
            assert res.returncode == 0, f"node --check failed in {label}[{idx}]:\n{res.stderr}"
        finally:
            tpath.unlink(missing_ok=True)


# =============================================================================
# 1. Unified Notification Center & DND History (awnix-control-center)
# =============================================================================


def test_notification_center_push_group_dnd_dismiss_clear_and_permissions(tmp_path):
    cc = _load_script("awnix_cc_notif_mod", LINUX_DIR / "awnix-control-center")

    # Path contract: ~/.aither/state/notifications-center.json
    st_path = cc.notification_center_path(home=tmp_path)
    assert st_path == tmp_path / ".aither" / "state" / "notifications-center.json"

    # Initial empty state
    st0 = cc.read_notification_center(home=tmp_path)
    assert st0["schema"] == 1
    assert st0["unread_count"] == 0
    assert st0["total_count"] == 0
    assert st0["dnd"] is False

    # Toggle DND ON and verify state file syncs atomically
    dnd_res = cc.toggle_dnd_mode(True, home=tmp_path, runner=lambda _c, _t=1.5: (0, ""), notify_daemon=False)
    assert dnd_res["ok"] is True and dnd_res["dnd"] is True
    assert st_path.is_file()
    assert stat.S_IMODE(st_path.stat().st_mode) == 0o600
    assert json.loads(st_path.read_text(encoding="utf-8"))["dnd"] is True

    # Push notifications across multiple apps while DND is ON
    now = 1_750_000_000.0
    p1 = cc.push_notification("Build completed", "All checks green", app="AitherCode", ts=now - 180, notif_id="n1", home=tmp_path)
    p2 = cc.push_notification("Peer connected", "GPU node online", app="AitherMesh", ts=now - 60, notif_id="n2", home=tmp_path)
    p3 = cc.push_notification("PR merged", "Squash merged to main", app="AitherCode", ts=now - 10, notif_id="n3", home=tmp_path)
    assert p1["ok"] and p2["ok"] and p3["ok"]
    assert p3["unread_count"] == 3
    assert p3["item"]["queued_under_dnd"] is True

    # Deduplication by id updates rather than duplicates
    p3_dup = cc.push_notification("PR merged (verified)", "CI green", app="AitherCode", ts=now - 5, notif_id="n3", home=tmp_path)
    assert p3_dup["unread_count"] == 3

    # Grouped history sorts newest group & newest item first
    st_live = cc.read_notification_center(home=tmp_path)
    groups = cc.group_notifications_by_app(st_live["items"])
    assert [g["app"] for g in groups] == ["AitherCode", "AitherMesh"]
    assert groups[0]["count"] == 2 and groups[0]["unread_count"] == 2
    assert groups[0]["items"][0]["id"] == "n3"
    assert groups[1]["count"] == 1

    # Relative age formatting
    assert cc.format_relative_age(now - 10, now) == "Just now"
    assert cc.format_relative_age(now - 180, now) == "3m ago"
    assert cc.format_relative_age(now - 7200, now) == "2h ago"
    assert cc.format_relative_age(now - 90000, now) == "1d ago"

    # Mark read resets unread_count while keeping history
    mr = cc.mark_notifications_read(home=tmp_path)
    assert mr["ok"] is True and mr["unread_count"] == 0
    assert cc.read_notification_center(home=tmp_path)["total_count"] == 3

    # Dismiss single item + dismiss group + clear all
    d1 = cc.dismiss_notification("n2", home=tmp_path)
    assert d1["ok"] is True and d1["removed"] == 1
    assert cc.read_notification_center(home=tmp_path)["total_count"] == 2

    dg = cc.dismiss_notification_group("AitherCode", home=tmp_path)
    assert dg["ok"] is True and dg["removed"] == 2
    assert cc.read_notification_center(home=tmp_path)["total_count"] == 0

    cc.push_notification("New alert", "Check status", app="System", home=tmp_path)
    clr = cc.clear_notifications(home=tmp_path)
    assert clr["ok"] is True and clr["cleared"] == 1 and clr["unread_count"] == 0


def test_notification_center_mako_ingest_and_socket_ipc(tmp_path, monkeypatch):
    cc = _load_script("awnix_cc_notif_mod", LINUX_DIR / "awnix-control-center")

    sample_mako = (
        "Notification 41: Battery Low\n"
        "  App name: Power Manager\n"
        "  Urgency: critical\n"
        "Notification 42: Download Complete\n"
        "  App name: AitherStrata\n"
        "  Urgency: normal\n"
    )
    added1 = cc.ingest_mako_history(runner=lambda _c, _t=1.5: (0, sample_mako), home=tmp_path)
    assert added1 == 2
    # Idempotent re-ingest
    added2 = cc.ingest_mako_history(runner=lambda _c, _t=1.5: (0, sample_mako), home=tmp_path)
    assert added2 == 0
    st = cc.read_notification_center(home=tmp_path)
    assert st["total_count"] == 2
    assert {it["app"] for it in st["items"]} == {"Power Manager", "AitherStrata"}

    # Daemon command parser supports notifications without changing VALID_TABS (6 Android-parity tabs)
    assert cc.VALID_TABS == ("wifi", "bluetooth", "audio", "display", "gaming", "aither")
    assert cc.parse_daemon_command("show notifications") == ("show", "notifications")
    assert cc.parse_daemon_command("toggle alerts") == ("toggle", "notifications")

    # Standalone `--notifications` startup must open on "notifications" (never wiped back to "wifi")
    assert cc.resolve_initial_show_target("wifi", True) == "notifications"
    assert cc.resolve_initial_show_target("audio", True) == "notifications"
    assert cc.resolve_initial_show_target("audio", False) == "audio"
    assert cc.resolve_initial_show_target("invalid", False) == "wifi"
    cc_src = (LINUX_DIR / "awnix-control-center").read_text(encoding="utf-8")
    assert '_show_tab(resolve_initial_show_target(state["active_tab"], bool(state.get("notif_open"))))' in cc_src

    # Live socket IPC round-trip using isolated HOME
    monkeypatch.setenv("HOME", str(tmp_path))
    sock_p = tmp_path / "cc-notif.sock"
    srv = cc.ControlCenterSocketServer(lambda _a, _t, ack: ack.set() if ack else None, sock_path=sock_p)
    srv.start()
    try:
        ok_p, res_p = cc.send_daemon_json(
            {"cmd": "notif_push", "title": "Mesh Sync", "body": "Ready", "app": "AitherMesh", "id": "ipc-1"},
            sock_path=sock_p,
        )
        assert ok_p is True and res_p["unread_count"] >= 1
        ok_l, res_l = cc.send_daemon_json({"cmd": "notif_list"}, sock_path=sock_p)
        assert ok_l is True and any(it["id"] == "ipc-1" for it in res_l["items"])
        ok_c, res_c = cc.send_daemon_json({"cmd": "notif_clear"}, sock_path=sock_p)
        assert ok_c is True and res_c["unread_count"] == 0
    finally:
        srv.stop()


# =============================================================================
# 2. Cross-Utility Obsidian DarkGlass Hygiene, Radii, Memory & Reduced Motion
# =============================================================================


def test_all_owned_utilities_hygiene_malloc_canonical_radii_and_zero_apple_cliches():
    apple_cliches = ("SF Pro Display", "SF Pro Text", "-apple-system", "BlinkMacSystemFont", "SFMono-Regular", "macos-")
    owner_leaks = ("/home/wzns", "/run/user/1000")

    for path in ALL_OWNED_UTILS:
        raw = path.read_bytes()
        assert b"\r\n" not in raw, f"CRLF line ending in {path}"
        txt = raw.decode("utf-8")
        assert "MALLOC_ARENA_MAX" in txt, f"Missing MALLOC_ARENA_MAX=2 arena cap in {path.name}"
        for cliche in apple_cliches:
            assert cliche not in txt, f"Apple cliché {cliche!r} in {path.name}"
        for leak in owner_leaks:
            assert leak not in txt, f"Owner path leak {leak!r} in {path.name}"
        assert "EventSequenceState.CLAIMED" not in txt, f"Forbidden EventSequenceState.CLAIMED in {path.name}"

        # No unintended Aether typos (awnix-dictate retains Whisper phonetic regex rules correcting misheard speech -> Aither)
        if path.name != "awnix-dictate":
            assert not re.search(r"aether", txt, re.I), f"Forbidden 'Aether' spelling in {path.name}"

        # Canonical {0, 2, 3, 6, 8, 12, 16, 999}px radii (zero 4/5/7/9/10/11/13/14/15/18px sprawl)
        bad_radii = [r for r in _extract_border_radii_px(txt) if r in DISALLOWED_SPRAWL_RADII_PX]
        assert not bad_radii, f"Non-canonical border radii in {path.name}: {bad_radii}"


def test_web_utilities_focus_visible_reduced_motion_visibility_polling_and_valid_js():
    vr = _load_script("vr_polish_mod", LINUX_DIR / "awnix-voice-remote")
    nx = _load_script("nx_polish_mod", LINUX_DIR / "awnix-nexus-server")
    cu = _load_script("cu_polish_mod", LINUX_DIR / "awnix-console-ui")

    pair_html = vr.render_pair_page_html(token="tok-abc", node_id="node-1", port=9448, ips=["127.0.0.1"])
    cu_html = cu._render_console_html()
    nx_html = nx._inject_win_controls(nx.OBSIDIAN_UI_HTML)

    for label, html in (
        ("awnix-voice-remote.MOBILE_HTML", vr.MOBILE_HTML),
        ("awnix-voice-remote.WATCH_HTML", vr.WATCH_HTML),
        ("awnix-voice-remote.PAIR_HTML", pair_html),
        ("awnix-nexus-server.OBSIDIAN_UI_HTML", nx_html),
        ("awnix-console-ui.HTML_PAGE", cu_html),
    ):
        assert ":focus-visible" in html, f"{label} missing :focus-visible outline"
        assert "prefers-reduced-motion: reduce" in html, f"{label} missing prefers-reduced-motion guard"
        assert 'data-reduce-motion="true"' in html, f"{label} missing [data-reduce-motion='true'] guard"
        assert "cubic-bezier(0.22" in html, f"{label} missing canonical fluid easing curve"
        _check_html_scripts(html, label)

    # Visibility-gated polling (zero hidden-tab interval burn)
    assert "if (!document.hidden) refreshPeers()" in vr.MOBILE_HTML
    assert "if (!document.hidden) refreshAll(false)" in cu_html

    # Zero raw :port spam in visible headings/buttons/badges
    for bad_port in ("(:8225)", ":8122", ":8171"):
        assert bad_port not in nx.OBSIDIAN_UI_HTML, f"Raw port {bad_port!r} in AitherNexus UI"
    for bad_port in ("(:9443)", "(:9448)", "(:10000)", "STT :10004", "Shim :8195", "RTX 5070"):
        assert bad_port not in cu.HTML_PAGE, f"Raw port/GPU token {bad_port!r} in Console UI"

    # Lean server poll intervals
    for srv_file in ("awnix-voice", "awnix-voice-remote", "awnix-nexus-server", "awnix-console-ui"):
        assert "serve_forever(poll_interval=1.0)" in (LINUX_DIR / srv_file).read_text(encoding="utf-8")

    # Execute Console UI renderSnapshot() in Node on empty/partial offline data -> zero NaN / undefined / ?
    m_fn = re.search(
        r"function escHtml\(s\)\s*\{.*?function renderSnapshot\(d\)\s*\{.*?\n\}\n\nfunction renderPhoneStatus",
        cu_html,
        flags=re.S,
    )
    assert m_fn is not None, "Could not extract renderSnapshot() from awnix-console-ui HTML"
    fn_src = m_fn.group(0).rsplit("\n\nfunction renderPhoneStatus", 1)[0]
    probe_js = (
        "const els = {};\n"
        "const mk = () => ({ innerHTML: '', textContent: '' });\n"
        "globalThis.window = {};\n"
        "globalThis.document = { getElementById: (id) => (els[id] ||= mk()) };\n"
        + fn_src
        + "\nrenderSnapshot({});\n"
        + "const emptyOut = [els['hw-cards'].innerHTML, els['llm-hero'].innerHTML, els['port-cards'].innerHTML].join('\\n');\n"
        + "if (/\\bNaN\\b|\\bundefined\\b|ctx \\?|slots 0\\/\\?/.test(emptyOut)) {\n"
        + "  console.error('OFFLINE_RENDER_LEAK:', emptyOut);\n"
        + "  process.exit(2);\n"
        + "}\n"
        + "if (!emptyOut.includes('Telemetry offline') || !emptyOut.includes('Standby')) {\n"
        + "  console.error('MISSING_CALM_PLACEHOLDER:', emptyOut);\n"
        + "  process.exit(3);\n"
        + "}\n"
        + "renderSnapshot({ hardware: { gpu_name: 'Test GPU', vram_used_mb: 2048, vram_tot_mb: 8192, gpu_util: 18, gpu_temp: 54, ram_used_gb: 12, ram_tot_gb: 32, ram_pct: 37, load: [0.5, 0.4], bat_pct: 84, bat_status: 'Charging', uptime_s: 3600 }, decisions: { waiting: 2 }, llm: { ok: true, health: { n_ctx: 8192, compute: { slots_active: 1, slots_total: 4, batch1_decode_tps_p50: 42.5, batch1_ttft_ms_p50: 95, gguf_bytes: 2147483648 } }, models: [{ id: 'bonsai-2.5' }] } });\n"
        + "const liveOut = [els['hw-cards'].innerHTML, els['llm-hero'].innerHTML].join('\\n');\n"
        + "if (!liveOut.includes('2.0 / 8 GB') || !liveOut.includes('18% util · 54°C') || !liveOut.includes('12 / 32 GB') || !liveOut.includes('ctx 8192 · slots 1/4')) {\n"
        + "  console.error('LIVE_RENDER_MISMATCH:', liveOut);\n"
        + "  process.exit(4);\n"
        + "}\n"
        + "console.log('CONSOLE_RENDER_OK');\n"
    )
    proc = subprocess.run(["node", "-e", probe_js], capture_output=True, text=True, check=False)
    assert proc.returncode == 0 and "CONSOLE_RENDER_OK" in proc.stdout, f"Console render probe failed:\n{proc.stderr}\n{proc.stdout}"


def test_idle_backoff_helpers_and_support_hud_efficiency():
    ra = _load_script("ra_polish_mod", LINUX_DIR / "awnix-read-aloud")
    assert ra.compute_watch_sleep_s(has_pending=True, idle_seconds=0.0) == pytest.approx(0.35)
    assert ra.compute_watch_sleep_s(has_pending=False, idle_seconds=2.0) == pytest.approx(0.75)
    assert ra.compute_watch_sleep_s(has_pending=False, idle_seconds=20.0) == pytest.approx(1.50)

    hud = _load_script("hud_polish_mod", LINUX_DIR / "awnix-support-hud")
    assert hud.compute_hud_poll_interval_s(True) == 1
    assert hud.compute_hud_poll_interval_s(False) == 5
    hud_src = (LINUX_DIR / "awnix-support-hud").read_text(encoding="utf-8")
    assert "GLib.timeout_add_seconds(1, _apply_snapshot)" not in hud_src
    assert "monitor_directory(" in hud_src

    sup_src = (LINUX_DIR / "awnix-support").read_text(encoding="utf-8")
    assert "(:9449)" not in sup_src[sup_src.index("def _launch_ui"):]
    assert ":focus-visible" in sup_src
    assert "#64748B" not in sup_src

    man_src = (LINUX_DIR / "awnix-manual").read_text(encoding="utf-8")
    assert ":focus-visible" in man_src
    assert "#64748B" not in man_src


def test_all_gtk4_utility_stylesheets_parse_with_zero_errors():
    gi = pytest.importorskip("gi")
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    cc = _load_script("awnix_cc_notif_mod", LINUX_DIR / "awnix-control-center")
    dic = _load_script("dic_polish_mod", LINUX_DIR / "awnix-dictate")
    sup = _load_script("sup_polish_mod", LINUX_DIR / "awnix-support")
    hud = _load_script("hud_polish_mod", LINUX_DIR / "awnix-support-hud")

    # Extract awnix-voice reply card CSS block
    voice_src = (LINUX_DIR / "awnix-voice").read_text(encoding="utf-8")
    m_v = re.search(r'css = b"""(.*?)"""', voice_src, flags=re.S)
    assert m_v is not None, "Could not locate awnix-voice GTK4 CSS block"

    # Extract awnix-manual CSS template rendered with canonical Obsidian accent
    man_src = (LINUX_DIR / "awnix-manual").read_text(encoding="utf-8")
    m_m = re.search(r'css = f"""(.*?)"""\.encode\("utf-8"\)', man_src, flags=re.S)
    assert m_m is not None, "Could not locate awnix-manual GTK4 CSS block"
    man_css = (
        m_m.group(1)
        .replace("{{", "{")
        .replace("}}", "}")
        .replace("{acc}", "#38BDF8")
        .replace("{ar}", "56")
        .replace("{ag}", "189")
        .replace("{ab}", "248")
    )

    sheets: List[Tuple[str, bytes]] = [
        ("awnix-control-center", cc.build_css(cc.resolve_theme_and_brand(home=Path("/nonexistent-empty-home")))),
        ("awnix-dictate", dic.PILL_CSS),
        ("awnix-support", sup.CSS.encode("utf-8")),
        ("awnix-support-hud", hud.build_hud_css(hud.resolve_theme_tokens(home=Path("/nonexistent-empty-home")))),
        ("awnix-voice", m_v.group(1).encode("utf-8")),
        ("awnix-manual", man_css.encode("utf-8")),
    ]
    for label, css_bytes in sheets:
        errs: List[str] = []
        prov = Gtk.CssProvider()
        prov.connect("parsing-error", lambda _p, sec, err: errs.append(f"{sec.to_string()}: {err.message}"))
        if hasattr(prov, "load_from_string"):
            prov.load_from_string(css_bytes.decode("utf-8"))
        else:
            prov.load_from_data(css_bytes)
        assert not errs, f"GTK4 CSS parse errors in {label}: {errs}"
