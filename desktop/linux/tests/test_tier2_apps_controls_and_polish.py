"""Tests for Tier-2 web app window controls, modal replacements, flat palette polish, and workspace sync."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Tuple
from unittest import mock

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

WIN_PATHS = (
    "/api/win/close",
    "/api/win/minimize",
    "/api/win/fullscreen",
    "/api/win/drag_start",
    "/api/win/drag_move",
)

ALL_APPS: Tuple[Tuple[str, str], ...] = (
    ("awnix-aitherone-server", "UNIFIED_HTML"),
    ("awnix-media-viewer", "VIEWER_HTML"),
    ("awnix-nexus-server", "OBSIDIAN_UI_HTML"),
    ("awnix-chat", "CHAT_HTML"),
    ("awnix-decisions", "DECISIONS_HTML"),
    ("awnix-voice-remote", "MOBILE_HTML"),
    ("awnix-remote", "REMOTE_HTML"),
    ("awnix-aac", ""),
)


def _load(filename: str):
    mod_name = f"t2_{filename.replace('-', '_')}"
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(mod_name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    loader.exec_module(mod)
    return mod


def _check_scripts_node(html: str, label: str) -> None:
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S | re.I)
    for idx, js in enumerate(scripts):
        if not js.strip():
            continue
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
            tf.write(js)
            tpath = Path(tf.name)
        try:
            res = subprocess.run(["node", "--check", str(tpath)], capture_output=True, text=True, check=False)
            assert res.returncode == 0, f"node --check failed for {label}[{idx}]:\n{res.stderr}"
        finally:
            tpath.unlink(missing_ok=True)


@pytest.mark.parametrize("filename,html_attr", ALL_APPS)
def test_win_controls_delegation_and_standalone_fallback(filename: str, html_attr: str):
    mod = _load(filename)
    assert mod.WIN_CONTROLS_PATHS == WIN_PATHS

    calls: List[Tuple[str, Any, Any]] = []

    class _FakeWC:
        @staticmethod
        def handle_win_control(path, *, class_hints=(), title_hints=()):
            calls.append((path, tuple(class_hints), tuple(title_hints)))
            return 200, {"ok": True, "path": path}

        @staticmethod
        def send_bytes_safe(handler, code, body, ctype="application/json", **_kw):
            return True

    with mock.patch.object(mod, "_wc", _FakeWC):
        for p in WIN_PATHS:
            code, res = mod._win_handle(p)
            assert code == 200 and res["ok"] is True
    assert len(calls) == len(WIN_PATHS)
    assert all(c[1] or c[2] for c in calls), f"{filename} must pass class_hints or title_hints"

    with mock.patch.object(mod, "_wc", None):
        code, res = mod._win_handle("/api/win/close")
        assert code == 503 and res["ok"] is False

    if html_attr:
        rendered = mod._inject_win_controls(getattr(mod, html_attr))
    else:
        rendered = mod._inject_win_controls(
            mod.build_pair_page("http://192.168.1.2:9470/", "http://127.0.0.1:9470/"),
            floating_bar=True,
        )
    for marker in ("btn-win-min", "btn-win-max", "btn-win-close"):
        assert marker in rendered, f"{filename} missing {marker}"
    _check_scripts_node(rendered, filename)


def test_voice_remote_watch_html_modals_and_js():
    vr = _load("awnix-voice-remote")
    rendered = vr._inject_win_controls(vr.WATCH_HTML)
    assert "showInputModal" in rendered
    assert "awnix-modal" in rendered
    assert "mediaStream" not in vr.WATCH_HTML
    _check_scripts_node(rendered, "awnix-voice-remote.WATCH_HTML")


@pytest.mark.parametrize("filename", ("awnix-aitherone-server", "awnix-chat", "awnix-voice-remote"))
def test_no_blocking_native_prompt_or_confirm(filename: str):
    src = (LINUX_DIR / filename).read_text(encoding="utf-8")
    hits: List[str] = []
    for m in re.finditer(r"(?<![A-Za-z0-9_.])(?:window\.)?(prompt|confirm)\(", src):
        ln = src.count("\n", 0, m.start()) + 1
        line = src.splitlines()[ln - 1].strip()
        if line.startswith("#") or line.startswith("//"):
            continue
        hits.append(f"{filename}:{ln}: {line}")
    assert not hits, f"Blocking native modal calls found:\n" + "\n".join(hits)


def test_media_viewer_flat_dark_neutral_and_no_raw_hyprctl():
    src = (LINUX_DIR / "awnix-media-viewer").read_text(encoding="utf-8")
    for banned in ("radial-gradient", "linear-gradient", "#00e5ff", "#8b5cf6", "#a78bfa", "box-shadow: 0 0"):
        assert banned not in src.lower(), f"Found banned clutter token {banned!r} in awnix-media-viewer"
    assert '["hyprctl", "dispatch"' not in src
    assert "hyprctl dispatch" not in src


def test_aitherone_workspace_sync_helpers_and_header_pill():
    a1 = _load("awnix-aitherone-server")
    assert 'id="ws-sync-pill"' in a1.UNIFIED_HTML
    assert "/api/workspace/status" in a1.UNIFIED_HTML
    assert "/api/workspace/select" in a1.UNIFIED_HTML
    assert "/api/workspace/sync" in a1.UNIFIED_HTML

    with mock.patch.object(a1, "_ws_sync", None):
        st = a1._workspace_sync_status()
        assert st["status"] == "local-only"
        code, sel = a1._workspace_sync_select({"workspace_id": "ws_abc"})
        assert code == 503 and sel["ok"] is False

    class _FakeWS:
        @staticmethod
        def get_workspace_state():
            return {
                "status": "online",
                "authenticated": True,
                "active_workspace": {"id": "ws_1", "label": "Aither"},
                "workspaces": [{"id": "ws_1", "label": "Aither"}],
                "portal_url": "https://app.aitherium.com",
                "last_synced_at": "2026-12-25T00:00:00Z",
                "pending_changes": 0,
                "error": None,
            }

        @staticmethod
        def set_active_workspace(ws_id, *, label=None, slug=None):
            return {"status": "online", "active_workspace": {"id": ws_id, "label": label or ws_id}}

        @staticmethod
        def sync_workspace_now():
            return {"status": "online", "synced": True}

    with mock.patch.object(a1, "_ws_sync", _FakeWS):
        st = a1._workspace_sync_status()
        assert st["ok"] is True and st["status"] == "online"
        assert "token" not in json.dumps(st).lower()
        code, sel = a1._workspace_sync_select({"workspace_id": "ws_2", "label": "Ops"})
        assert code == 200 and sel["active_workspace"]["id"] == "ws_2"
        code, synced = a1._workspace_sync_now()
        assert code == 200 and synced["synced"] is True


def test_send_bytes_fallback_swallows_broken_pipe():
    for filename in ("awnix-chat", "awnix-decisions", "awnix-nexus-server", "awnix-voice-remote"):
        mod = _load(filename)

        class _BrokenHandler:
            def send_response(self, _c): pass
            def send_header(self, _k, _v): pass
            def end_headers(self): pass
            @property
            def wfile(self):
                class _W:
                    def write(self, _b):
                        raise BrokenPipeError("client disconnected")
                return _W()

        with mock.patch.object(mod, "_wc", None):
            assert mod._win_send_bytes(_BrokenHandler(), 200, b"{}", "application/json") is False
