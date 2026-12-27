"""Tests for shared AitherOS window controls, workspace sync, app launch logging, and fleet registration."""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
from pathlib import Path
from typing import Any, Dict, List

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_win_controls as wc
import awnix_workspace_sync as ws


class _FakeWM:
    def __init__(
        self,
        *,
        active: Dict[str, Any] | None = None,
        clients: List[Dict[str, Any]] | None = None,
        cursor: str = "100,200",
        close_res: Dict[str, Any] | None = None,
        min_res: Dict[str, Any] | None = None,
        roles: Dict[str, str] | None = None,
    ) -> None:
        self.active = active
        self.clients = list(clients or [])
        self.cursor = cursor
        self.close_res = close_res
        self.min_res = min_res
        self.roles = dict(roles or {})
        self.dispatches: List[tuple[str, str]] = []
        self.closed: List[str] = []
        self.minimized: List[str] = []

    def hypr_json(self, args: List[str]) -> Any:
        if args == ["activewindow"]:
            return self.active or {}
        if args == ["cursorpos"]:
            x, y = self.cursor.split(",", 1)
            return {"x": int(x), "y": int(y)}
        return {}

    def hypr_socket(self, payload: str, timeout: float = 0.8) -> str:
        if payload == "cursorpos":
            return self.cursor
        return ""

    def list_clients(self) -> List[Dict[str, Any]]:
        return list(self.clients)

    def classify_window(self, win: Dict[str, Any]) -> Dict[str, Any]:
        addr = str(win.get("address") or "")
        role = self.roles.get(addr, "app")
        return {"role": role, "manageable": role == "app", "closable": role == "app"}

    def is_special_workspace(self, win: Dict[str, Any]) -> bool:
        return str((win.get("workspace") or {}).get("name") or "").startswith("special:")

    def hypr_dispatch(self, cmd: str, arg: str = "") -> bool:
        self.dispatches.append((cmd, arg))
        return True

    def close_window(self, addr: str, client: Any = None) -> Dict[str, Any]:
        self.closed.append(addr)
        if self.close_res is not None:
            return self.close_res
        return {"ok": True, "address": addr, "closed": True}

    def minimize_window(self, addr: str) -> Dict[str, Any]:
        self.minimized.append(addr)
        if self.min_res is not None:
            return self.min_res
        return {"ok": True, "address": addr}


def _fake_resp(payload: Any, status: int = 200):
    raw = json.dumps(payload).encode("utf-8")

    class _Resp:
        def __init__(self) -> None:
            self.status = status
            self._buf = io.BytesIO(raw)

        def read(self) -> bytes:
            return self._buf.read()

        def __enter__(self):
            return self

        def __exit__(self, *args: Any) -> bool:
            return False

    return _Resp()


# ── awnix_win_controls tests ────────────────────────────────────────────────


def test_win_controls_has_no_raw_hyprctl_and_calm_palette():
    import ast

    src = (LINUX_DIR / "awnix_win_controls.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert "subprocess" not in imported
    # Exclude module docstring from hyprctl token scan
    code_body = src.split('"""', 2)[-1]
    assert "hyprctl" not in code_body
    css_lower = wc.WIN_CONTROLS_CSS.lower()
    for banned in ("#00e5ff", "#8b5cf6", "radial-gradient", "0 0 18px", "0 0 24px"):
        assert banned not in css_lower, f"unexpected neon/glow token: {banned}"


def test_win_controls_html_and_js_contracts(tmp_path: Path):
    for marker in ('id="btn-win-min"', 'id="btn-win-max"', 'id="btn-win-close"', "─", "□", "✕"):
        assert marker in wc.WIN_CONTROLS_HTML
    for marker in ('id="awnix-modal"', 'id="awnix-modal-title"', 'id="awnix-modal-input"', 'id="awnix-modal-ok"', 'id="awnix-modal-cancel"'):
        assert marker in wc.MODAL_HTML
    for marker in ("showInputModal", "showConfirmModal", "closeAppWindow", ".win-controls", 'key === "w"', "Math.hypot", "< 5"):
        assert marker in wc.WIN_CONTROLS_JS

    if shutil.which("node"):
        js_file = tmp_path / "awnix_win_controls.js"
        js_file.write_text(wc.WIN_CONTROLS_JS, encoding="utf-8")
        proc = subprocess.run(
            ["node", "--check", str(js_file)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr


def test_find_app_window_and_protected_filtering():
    panel = {"address": "0xpanel", "class": "awnix-media-panel", "title": "Media Panel"}
    app = {"address": "0xapp1", "class": "chrome-127.0.0.1__media", "title": "Media Viewer", "at": [10, 40], "floating": False}
    wm = _FakeWM(active=panel, clients=[panel, app], roles={"0xpanel": "panel"})

    assert wc.find_app_window(wm_module=wm) is None
    hit = wc.find_app_window(class_hints=("media",), title_hints=("media viewer",), wm_module=wm)
    assert hit is not None and hit["address"] == "0xapp1"


def test_handle_win_control_lifecycle():
    app = {
        "address": "0xabc",
        "class": "awnix-app-chat",
        "title": "AitherChat",
        "at": [100, 120],
        "floating": False,
        "workspace": {"id": 1, "name": "1"},
    }
    wm = _FakeWM(active=app, clients=[app], cursor="300,320")

    # Reset drag state before test
    with wc._WIN_DRAG_LOCK:
        wc._WIN_DRAG.update({"addr": "", "ox": 0, "oy": 0, "cx": 0, "cy": 0})

    code, data = wc.handle_win_control("/api/win/bogus", class_hints=("chat",), wm_module=wm)
    assert code == 400 and data["ok"] is False

    code, data = wc.handle_win_control("/api/win/minimize", class_hints=("nomatch",), wm_module=wm)
    assert code == 404 and data["ok"] is False

    code, data = wc.handle_win_control("/api/win/minimize", class_hints=("chat",), wm_module=wm)
    assert code == 200 and data["ok"] is True and wm.minimized == ["0xabc"]

    code, data = wc.handle_win_control("/api/win/fullscreen", class_hints=("chat",), wm_module=wm)
    assert code == 200 and ("focuswindow", "address:0xabc") in wm.dispatches
    assert ("fullscreen", "1") in wm.dispatches

    code, data = wc.handle_win_control("/api/win/drag_start", class_hints=("chat",), wm_module=wm)
    assert code == 200 and data["ok"] is True
    assert ("setfloating", "address:0xabc") in wm.dispatches

    wm.cursor = "350,20"
    code, data = wc.handle_win_control("/api/win/drag_move", class_hints=("chat",), wm_module=wm)
    assert code == 200 and data["x"] == 150 and data["y"] == 30
    assert ("movewindowpixel", "exact 150 30,address:0xabc") in wm.dispatches

    code, data = wc.handle_win_control("/api/win/close", class_hints=("chat",), wm_module=wm)
    assert code == 200 and data["closed"] is True and wm.closed == ["0xabc"]

    # Protected close returns 403
    wm.close_res = {"ok": False, "closed": False, "reason": "protected_panel"}
    code, data = wc.handle_win_control("/api/win/close", class_hints=("chat",), wm_module=wm)
    assert code == 403 and data["closed"] is False


def test_handle_win_control_wm_unavailable(monkeypatch):
    monkeypatch.setattr(wc, "_awnix_wm", None)
    code, data = wc.handle_win_control("/api/win/close", class_hints=("chat",))
    assert code == 503 and data["ok"] is False


@pytest.mark.parametrize("exc_cls", [BrokenPipeError, ConnectionResetError])
def test_send_bytes_safe_swallows_disconnects(exc_cls):
    class _Handler:
        def send_response(self, code):
            self.code = code

        def send_header(self, k, v):
            pass

        def end_headers(self):
            pass

        class wfile:
            @staticmethod
            def write(data):
                raise exc_cls("client gone")

    assert wc.send_bytes_safe(_Handler(), 200, b"{}") is False


def test_send_json_safe_success():
    buf = io.BytesIO()
    headers: Dict[str, str] = {}

    class _Handler:
        code = 0
        wfile = buf

        def send_response(self, code):
            self.code = code

        def send_header(self, k, v):
            headers[k] = v

        def end_headers(self):
            pass

    h = _Handler()
    assert wc.send_json_safe(h, 200, {"ok": True}) is True
    assert h.code == 200
    assert headers["Content-Type"] == "application/json"
    assert json.loads(buf.getvalue().decode("utf-8")) == {"ok": True}


# ── awnix_workspace_sync tests ──────────────────────────────────────────────


def test_workspace_state_unauthenticated_and_corrupt_json(tmp_path: Path):
    st = ws.get_workspace_state(home=tmp_path)
    assert st["status"] == "unauthenticated"
    assert st["authenticated"] is False
    assert st["active_workspace"]["slug"] == "local"
    assert st["portal_url"] == "https://app.aitherium.com"
    assert st["pending_changes"] is False
    assert st["last_synced_at"] is None
    assert st["error"] is None

    bad = tmp_path / ".aither" / "workspace.json"
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_text("{not-json", encoding="utf-8")
    err_st = ws.get_workspace_state(home=tmp_path)
    assert err_st["status"] == "error"
    assert "workspace.json" in (err_st["error"] or "")


def test_set_active_workspace_updates_both_files_atomically(tmp_path: Path):
    (tmp_path / ".aither").mkdir(parents=True, exist_ok=True)
    secret = "tok_super_secret_1234567890"
    (tmp_path / ".aither" / "auth.json").write_text(
        json.dumps({"access_token": secret, "email": "alice@aitherium.com"}),
        encoding="utf-8",
    )
    settings_path = tmp_path / ".aither" / "settings.json"
    settings_path.write_text(json.dumps({"theme": "dark"}), encoding="utf-8")

    err = ws.set_active_workspace("   ", home=tmp_path)
    assert err["status"] == "error"

    st = ws.set_active_workspace("ws_garg", home=tmp_path, label="GargBot", slug="garg")
    assert st["active_workspace"]["id"] == "ws_garg"
    assert st["active_workspace"]["slug"] == "garg"
    assert st["active_workspace"]["name"] == "GargBot"
    assert st["pending_changes"] is True
    assert st["status"] == "local-only"
    assert secret not in json.dumps(st)

    doc_a = json.loads((tmp_path / ".aither" / "workspace.json").read_text(encoding="utf-8"))
    doc_b = json.loads((tmp_path / ".config" / "awnix" / "workspace.json").read_text(encoding="utf-8"))
    assert doc_a == doc_b
    assert doc_a["slug"] == "garg"
    assert doc_a["portal_url"] == "https://garg.aitherium.com"

    settings_doc = json.loads(settings_path.read_text(encoding="utf-8"))
    assert settings_doc["active_workspace"] == "ws_garg"
    assert settings_doc["theme"] == "dark"


def test_sync_workspace_now_online_offline_and_token_redaction(tmp_path: Path, capsys):
    secret = "jwt_secret_never_leak_999999"
    (tmp_path / ".aither").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".aither" / "auth.json").write_text(
        json.dumps(
            {
                "active_profile": "app.aitherium.com",
                "profiles": {
                    "app.aitherium.com": {
                        "endpoint": "https://app.aitherium.com",
                        "access_token": secret,
                        "user": {"username": "alice"},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    # Diverged workspace pair: config file is newer -> should win reconciliation
    (tmp_path / ".aither" / "workspace.json").write_text(
        json.dumps({"id": "local", "slug": "local", "standalone": True, "updated_at": "2026-01-01T00:00:00Z"}),
        encoding="utf-8",
    )
    (tmp_path / ".config" / "awnix").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".config" / "awnix" / "workspace.json").write_text(
        json.dumps({"id": "ws_aither", "slug": "aitherium", "name": "Aitherium", "updated_at": "2026-12-01T00:00:00Z"}),
        encoding="utf-8",
    )

    seen_auth: List[str] = []

    def _ok_opener(req, timeout=4.0):
        seen_auth.append(req.get_header("Authorization") or "")
        return _fake_resp(
            {
                "workspaces": [
                    {"id": "ws_aither", "slug": "aitherium", "name": "Aitherium HQ", "tenant_id": "tnt_aitherium"},
                    {"id": "ws_uprize", "slug": "uprize", "name": "UprizeOS", "tenant_id": "tnt_uprize"},
                ]
            }
        )

    st = ws.sync_workspace_now(home=tmp_path, opener=_ok_opener)
    assert seen_auth == [f"Bearer {secret}"]
    assert st["status"] == "online"
    assert st["pending_changes"] is False
    assert st["last_synced_at"] is not None
    assert st["error"] is None
    assert {w["slug"] for w in st["workspaces"]} >= {"aitherium", "uprize", "local"}
    assert secret not in json.dumps(st)

    # Network failure containing secret must downgrade honestly to local-only and redact token
    def _fail_opener(req, timeout=4.0):
        raise RuntimeError(f"boom while sending Bearer {secret}")

    st_off = ws.sync_workspace_now(home=tmp_path, opener=_fail_opener)
    assert st_off["status"] == "local-only"
    assert st_off["error"] is not None and "[REDACTED]" in st_off["error"]
    assert secret not in json.dumps(st_off)

    # HTTP 401 -> unauthenticated
    def _401_opener(req, timeout=4.0):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", hdrs=None, fp=None)  # type: ignore[arg-type]

    st_401 = ws.sync_workspace_now(home=tmp_path, opener=_401_opener)
    assert st_401["status"] == "unauthenticated"
    assert secret not in json.dumps(st_401)

    captured = capsys.readouterr()
    assert secret not in captured.out
    assert secret not in captured.err


# ── awnix-open-app & awnix-fleet-checkin tests ──────────────────────────────


def test_open_app_logs_caller_chain_and_caps_at_200(tmp_path: Path):
    launcher = LINUX_DIR / "awnix-open-app"
    txt = launcher.read_text(encoding="utf-8")
    assert "app-launch.log" in txt
    assert "existing[-200:]" in txt
    assert "tmp.replace(log_path)" in txt

    m = re.search(r"python3 - \"\$\$\" \"\$@\" <<'PY' >/dev/null 2>&1 \|\| true\n(.*?)\nPY", txt, re.S)
    assert m is not None, "caller-chain logger snippet not found in awnix-open-app"
    snippet = m.group(1)

    log_path = tmp_path / "awnix" / "app-launch.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text("\n".join(f'{{"seq":{i}}}' for i in range(205)) + "\n", encoding="utf-8")

    env = dict(os.environ, XDG_STATE_HOME=str(tmp_path))
    res = subprocess.run(
        ["python3", "-c", snippet, str(os.getpid()), "https://app.aitherium.com/workspace/chats", "chats"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr

    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 200
    last = json.loads(lines[-1])
    assert last["pid"] == os.getpid()
    assert last["args"] == ["https://app.aitherium.com/workspace/chats", "chats"]
    assert isinstance(last["chain"], list) and len(last["chain"]) >= 1
    assert last["chain"][0]["pid"] == os.getpid()
    assert last["ts"].endswith("Z")


def test_fleet_checkin_registers_shared_primitives():
    txt = (LINUX_DIR / "awnix-fleet-checkin").read_text(encoding="utf-8")
    assert '"awnix_win_controls.py"' in txt
    assert '"awnix_workspace_sync.py"' in txt
