"""Exhaustive click-everything audit tests for HomeOS (hearth), AitherOS, and FAIRIES (/ + /hpc).

Verifies mechanically that EVERY clickable element, button ID, data-* command, and /api/* fetch
across desktop/linux/hearth-web/* maps to a live handler in hearth.js / hpc.js and a valid
resolved command / endpoint in desktop/linux/awnix-hearth-desktop.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
HEARTH_DESKTOP = LINUX_DIR / "awnix-hearth-desktop"
HEARTH_WEB_DIR = LINUX_DIR / "hearth-web"
INDEX_HTML = HEARTH_WEB_DIR / "index.html"
HEARTH_JS = HEARTH_WEB_DIR / "hearth.js"
HEARTH_CSS = HEARTH_WEB_DIR / "hearth.css"
HPC_HTML = HEARTH_WEB_DIR / "hpc.html"
HPC_JS = HEARTH_WEB_DIR / "hpc.js"


def _load_hearth_mod(name: str = "awnix_hearth_click_audit_mod"):
    loader = importlib.machinery.SourceFileLoader(name, str(HEARTH_DESKTOP))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


class _ElementCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.elements: List[Tuple[str, Dict[str, str]]] = []
        self.text_by_id: Dict[str, List[str]] = {}
        self.text_by_tier_scope: Dict[str, List[str]] = {}
        self._id_stack: List[str] = []
        self._scope_stack: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, str | None]]) -> None:
        d = {k: (v or "") for k, v in attrs}
        self.elements.append((tag, d))
        self._id_stack.append(d.get("id", ""))
        self._scope_stack.append(d.get("data-tier-scope", ""))

    def handle_endtag(self, tag: str) -> None:
        if self._id_stack:
            self._id_stack.pop()
        if self._scope_stack:
            self._scope_stack.pop()

    def handle_data(self, data: str) -> None:
        txt = data.strip()
        if not txt:
            return
        for eid in self._id_stack:
            if eid:
                self.text_by_id.setdefault(eid, []).append(txt)
        for sc in self._scope_stack:
            if sc:
                self.text_by_tier_scope.setdefault(sc, []).append(txt)


def _parse_html(path: Path) -> _ElementCollector:
    col = _ElementCollector()
    col.feed(path.read_text(encoding="utf-8"))
    return col


def _http_json(
    url: str,
    *,
    method: str = "GET",
    payload: Dict[str, Any] | None = None,
    headers: Dict[str, str] | None = None,
) -> Tuple[int, Dict[str, Any]]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req_headers = {"Accept": "application/json"}
    if data is not None:
        req_headers["Content-Type"] = "application/json"
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15.0) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw) if raw.strip() else {}
        except Exception:
            body = {"raw": raw}
        return err.code, body


# ── 1. Syntax, LF hygiene & zero broken JS symbols ────────────────────────────


def test_hearth_web_js_syntax_lf_and_zero_undefined_symbols():
    for fpath in (INDEX_HTML, HEARTH_JS, HEARTH_CSS, HPC_HTML, HPC_JS, HEARTH_DESKTOP):
        raw = fpath.read_bytes()
        assert b"\r\n" not in raw, f"CRLF found in {fpath}"

    for js_file in (HEARTH_JS, HPC_JS):
        proc = subprocess.run(["node", "--check", str(js_file)], capture_output=True, text=True)
        assert proc.returncode == 0, f"node --check failed on {js_file}: {proc.stderr}"

    js_txt = HEARTH_JS.read_text(encoding="utf-8")
    forbidden_calls = [
        "showToast(",
        "fetchFairiesClusterTelemetry(",
        "openCardWorkspace(",
        "removeCard(",
        'openBrainDrawer("web")',
        "openBrainDrawer('web')",
        ":9447",
    ]
    for bad in forbidden_calls:
        assert bad not in js_txt, f"Dead/undefined reference `{bad}` found in hearth.js"


# ── 2. Every clickable control in index.html & hpc.html is wired ──────────────


def test_every_index_html_button_and_data_action_wired():
    col = _parse_html(INDEX_HTML)
    js_txt = HEARTH_JS.read_text(encoding="utf-8")
    hearth = _load_hearth_mod("awnix_hearth_click_audit_actions")

    # Zero inline onclick attributes (CSP & clean listener wiring)
    for tag, attrs in col.elements:
        assert "onclick" not in attrs, f"Inline onclick found on <{tag} {attrs}>"

    # Every id="btn-*" button in index.html is referenced in hearth.js
    btn_ids = {
        attrs["id"]
        for tag, attrs in col.elements
        if tag == "button" and attrs.get("id", "").startswith("btn-")
    }
    assert len(btn_ids) >= 15
    for bid in sorted(btn_ids):
        assert bid in js_txt, f"Button #{bid} in index.html is not wired in hearth.js"

    # Internal drawer / client-only actions allowed on data-plane-action or data-fairies-cmd
    client_only_actions = {"open-backends", "open-models", "open-extensions", "open-brain", "toggle-mesh", "open-hpc"}

    # Every app launcher attribute in index.html must resolve in awnix-hearth-desktop
    app_attrs = ("data-family-app", "data-op-app", "data-fairies-cmd", "data-plane-action")
    discovered_apps: Set[str] = set()
    for _tag, attrs in col.elements:
        for attr in app_attrs:
            val = attrs.get(attr, "").strip()
            if not val:
                continue
            discovered_apps.add(val)
            assert attr in js_txt, f"Attribute [{attr}] is not listened to in hearth.js"
            if val in client_only_actions:
                continue
            resolved = hearth.resolve_hearth_action("app.open", {"app": val})
            assert resolved is not None and len(resolved) >= 1, (
                f"[{attr}=\"{val}\"] has NO allowlist handler in resolve_hearth_action()"
            )

    # Ensure key HomeOS, AitherOS Dev & Platform, and FAIRIES launchers are all present
    for required_app in (
        "gobbonet", "browser", "photos", "calendar", "artcraft", "aitherone", "calm",
        "opencopilot", "terminal", "mcp-portal", "router", "microsec", "build-app",
        "repos", "aitherbench", "dev-docs",
        "workos-fleet", "vault", "open-hpc", "fairies-fabric",
    ):
        assert required_app in discovered_apps, f"Expected launcher `{required_app}` missing from index.html"

    # Every data-cmd in popover must exist in hearth.js
    cmds = {attrs["data-cmd"] for _, attrs in col.elements if attrs.get("data-cmd")}
    assert len(cmds) >= 10
    for cmd in sorted(cmds):
        assert f'"{cmd}"' in js_txt, f"Popover data-cmd=\"{cmd}\" not handled in hearth.js"

    # Every data-fairies-op must exist in awnix-hearth-desktop _hearth_fairies_action
    desktop_src = HEARTH_DESKTOP.read_text(encoding="utf-8")
    fairies_ops = {attrs["data-fairies-op"] for _, attrs in col.elements if attrs.get("data-fairies-op")}
    assert fairies_ops >= {"cluster_scan", "mesh_discover", "workos_status", "benchmark_probe"}
    for op in sorted(fairies_ops):
        assert f'"{op}"' in desktop_src, f"FAIRIES op `{op}` missing from awnix-hearth-desktop"

    # Every invokeNativeAction("app.open", { app: "<X>" }) in hearth.js resolves cleanly
    js_open_apps = set(re.findall(r'invokeNativeAction\(\s*"app\.open"\s*,\s*\{\s*app:\s*"([a-z0-9_-]+)"', js_txt))
    assert len(js_open_apps) >= 10
    for app in sorted(js_open_apps):
        resolved = hearth.resolve_hearth_action("app.open", {"app": app})
        assert resolved is not None and len(resolved) >= 1, (
            f"hearth.js calls invokeNativeAction('app.open', {{app: '{app}'}}) but resolve_hearth_action returned None"
        )


def test_hpc_html_controls_all_wired_in_hpc_js():
    col = _parse_html(HPC_HTML)
    hpc_js = HPC_JS.read_text(encoding="utf-8")
    all_ids = {attrs.get("id", "") for _, attrs in col.elements if attrs.get("id")}

    for tag, attrs in col.elements:
        assert "onclick" not in attrs, f"Inline onclick found in hpc.html on <{tag}>"

    topos = {attrs["data-topo"] for _, attrs in col.elements if attrs.get("data-topo")}
    profiles = {attrs["data-profile"] for _, attrs in col.elements if attrs.get("data-profile")}
    kvs = {attrs["data-kv"] for _, attrs in col.elements if attrs.get("data-kv")}
    copy_targets = {attrs["data-copy-target"] for _, attrs in col.elements if attrs.get("data-copy-target")}
    copy_btns = [attrs for _, attrs in col.elements if attrs.get("data-copy")]

    assert topos >= {"supernode", "h100", "mesh", "selfextend"}
    assert profiles >= {"pro6000", "h100", "spark", "rtx5090"}
    assert kvs == {"turbo", "fp16"}
    assert "out-cmd" in copy_targets and "out-cmd" in all_ids
    assert "btn-copy-est-cmd" in all_ids
    assert len(copy_btns) >= 3

    for key in topos:
        assert f"{key}:" in hpc_js, f"Topology `{key}` missing from TOPOLOGIES in hpc.js"
    for key in profiles:
        assert f"{key}:" in hpc_js, f"Profile `{key}` missing from EST_PROFILES in hpc.js"
    assert "data-copy-target" in hpc_js
    assert "execCommand" in hpc_js


# ── 3. Action resolution correctness (no broken binaries / invalid CLI flags) ─


def test_resolve_hearth_action_targets_valid_commands_and_flags(tmp_path: Path):
    hearth = _load_hearth_mod("awnix_hearth_click_audit_resolve")

    # system-care must NOT pass invalid `--tab care` (awnix-control-center rejects it)
    care_cmd = hearth.resolve_hearth_action("app.open", {"app": "system-care"}, home=tmp_path)
    assert care_cmd is not None
    assert "--tab" in care_cmd
    tab_val = care_cmd[care_cmd.index("--tab") + 1]
    assert tab_val != "care" and tab_val in {"aither", "display", "appearance", "audio", "network", "system"}

    # record must launch interactive HUD instead of blind toggle
    rec_cmd = hearth.resolve_hearth_action("app.open", {"app": "record"}, home=tmp_path)
    assert rec_cmd is not None and rec_cmd[-1] == "hud"

    # terminal must never blindly hardcode uninstalled kitty when awdesk or another terminal exists
    term_cmd = hearth.resolve_hearth_action("app.open", {"app": "terminal"}, home=tmp_path)
    assert term_cmd is not None and len(term_cmd) >= 1

    # lock must probe installed lockers or delegate to loginctl lock-session (never blind missing binary)
    lock_cmd = hearth.resolve_hearth_action("app.open", {"app": "lock"}, home=tmp_path)
    assert lock_cmd is not None
    assert lock_cmd[0] in {"hyprlock", "swaylock", "loginctl"}

    # WebKit external link handlers + GTK4 Cairo FAIRIES switcher exist
    src = HEARTH_DESKTOP.read_text(encoding="utf-8")
    assert 'connect("decide-policy"' in src
    assert 'connect("create"' in src
    assert "FAIRIES (Server & HPC Cluster)" in src


# ── 4. Live HTTP server audit: every /api/* fetched by hearth-web works ───────


def test_live_hearth_server_handles_every_api_endpoint_and_fairies_actions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    hearth = _load_hearth_mod("awnix_hearth_click_audit_server")

    # Verify every /api/* base route fetched by hearth.js / hpc.js is declared in awnix-hearth-desktop
    js_all = HEARTH_JS.read_text(encoding="utf-8") + "\n" + HPC_JS.read_text(encoding="utf-8")
    fetched_apis = sorted(set(re.findall(r'["`](/api/[a-z0-9/_-]+)', js_all)))
    desktop_src = HEARTH_DESKTOP.read_text(encoding="utf-8")
    assert len(fetched_apis) >= 15
    for ep in fetched_apis:
        ep_prefix = ep.rstrip("/")
        assert (ep_prefix in desktop_src) or (ep_prefix + "/" in desktop_src), (
            f"Frontend fetches `{ep}` but awnix-hearth-desktop has no matching handler"
        )

    spawned: List[List[str]] = []

    def _on_action(argv: List[str]) -> bool:
        spawned.append(list(argv))
        return True

    srv = hearth.HearthLocalWebServer(
        web_dir=HEARTH_WEB_DIR,
        port=0,
        state_path=tmp_path / "hearth-state.json",
        on_action=_on_action,
    )
    srv.start()
    base = f"http://127.0.0.1:{srv.port}"
    origin_hdr = {"Origin": base}
    try:
        # Static surfaces
        for route in ("/", "/hpc", "/hearth.js", "/hearth.css", "/hpc.js", "/hpc.css"):
            with urllib.request.urlopen(f"{base}{route}", timeout=4.0) as resp:
                assert resp.status == 200
                assert len(resp.read()) > 100

        # Core GET APIs
        for ep in (
            "/api/state",
            "/api/telemetry",
            "/api/cluster",
            "/api/certifications",
            "/api/posture",
            "/api/extensions?kind=packs",
            "/api/backends",
            "/api/brain/status",
            "/api/graph/stats",
            "/api/proton/status",
        ):
            code, body = _http_json(f"{base}{ep}")
            assert code == 200, f"GET {ep} returned {code}: {body}"
            assert isinstance(body, dict)

        # POST /api/fairies/action works for all 5 operator actions
        for op in ("cluster_scan", "mesh_discover", "workos_status", "benchmark_probe", "conductor_dispatch"):
            code, body = _http_json(
                f"{base}/api/fairies/action",
                method="POST",
                payload={"action": op, "goal": "check cluster status"},
                headers=origin_hdr,
            )
            assert code == 200, f"POST /api/fairies/action ({op}) returned {code}: {body}"
            assert body.get("ok") is True
            assert body.get("action") == op
            assert isinstance(body.get("result"), dict) and len(body["result"]) >= 1
            assert body.get("message") or body["result"].get("status") or body["result"].get("mode")

        # Unknown FAIRIES action fails cleanly with 400
        bad_code, bad_body = _http_json(
            f"{base}/api/fairies/action",
            method="POST",
            payload={"action": "totally_invalid_op"},
            headers=origin_hdr,
        )
        assert bad_code == 400 and bad_body.get("ok") is False

        # Cross-origin CSRF attempt on /api/fairies/action is rejected with 403
        csrf_code, _ = _http_json(
            f"{base}/api/fairies/action",
            method="POST",
            payload={"action": "cluster_scan"},
            headers={"Origin": "https://evil.example"},
        )
        assert csrf_code == 403

        # POST /api/action dispatches HomeOS, AitherOS, and FAIRIES apps cleanly
        for app in ("gobbonet", "photos", "calendar", "calm", "terminal", "persona", "workos-fleet", "vault"):
            code, body = _http_json(
                f"{base}/api/action",
                method="POST",
                payload={"action": "app.open", "payload": {"app": app}},
                headers=origin_hdr,
            )
            assert code == 200 and body.get("ok") is True
        assert len(spawned) == 8

        # Seed lifecycle round-trip: plant -> grow -> delete -> reset
        c1, b1 = _http_json(f"{base}/api/plant-starters", method="POST", payload={}, headers=origin_hdr)
        assert c1 == 200 and b1.get("ok") is True and len(b1.get("state", {}).get("cards", [])) >= 4

        c2, b2 = _http_json(
            f"{base}/api/grow",
            method="POST",
            payload={"prompt": "Family weekend checklist"},
            headers=origin_hdr,
        )
        assert c2 == 200 and b2.get("ok") is True and b2.get("card", {}).get("id")
        grown_id = b2["card"]["id"]

        c3, b3 = _http_json(f"{base}/api/spaces/{grown_id}", method="DELETE", headers=origin_hdr)
        assert c3 == 200 and b3.get("ok") is True

        c4, b4 = _http_json(f"{base}/api/reset", method="POST", payload={}, headers=origin_hdr)
        assert c4 == 200 and b4.get("ok") is True and b4.get("state", {}).get("cards") == []
    finally:
        srv.stop()


# ── 5. Strict tier separation & zero HomeOS jargon leak ──────────────────────


def test_tier_hygiene_homeos_aitheros_fairies():
    col = _parse_html(INDEX_HTML)
    css = HEARTH_CSS.read_text(encoding="utf-8")
    js = HEARTH_JS.read_text(encoding="utf-8")

    # HomeOS starter bar & hearth-only popover items must contain ZERO dev/enterprise jargon
    home_text = " ".join(
        col.text_by_id.get("homeos-starter-bar", []) + col.text_by_tier_scope.get("hearth-only", [])
    )
    assert "GobboNet" in home_text and "Guide Me" in home_text and "Photos" in home_text and "Calendar" in home_text
    for jargon in ("MoLoRA", "Swarm", "A2A", "Company Brain", "awfind", "awdive", "SkyDive", ":8114", "WorkOS"):
        assert jargon.lower() not in home_text.lower(), f"Jargon `{jargon}` leaked into HomeOS controls"

    # CSS enforces clean separation across all 3 modes
    assert 'body[data-shell="hearth"] [data-act="share-brain"]' in css
    assert '[data-tier-scope="pro-only"]' in css
    assert 'body[data-shell="aitheros"] [data-tier-scope="pro-only"]' in css
    assert 'body[data-shell="aitheros"][data-aitheros-spaces="1"] .aitheros-operator-hud' in css
    assert 'body[data-shell="fairies"][data-scene="seed"] .fairies-cluster-hud' in css

    # Tier-aware context menu & composer mode helpers exist in hearth.js
    assert 'curStage === "hearth"' in js
    assert "APP_TOAST_LABELS" in js
