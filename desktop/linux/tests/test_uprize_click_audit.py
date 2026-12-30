"""Exhaustive click-everything & cross-OS parity audit tests for UprizeOS & awnix-uprize-desktop."""

from __future__ import annotations

import ast
import importlib.machinery
import importlib.util
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Tuple
from unittest import mock

import pytest


LINUX_DIR = Path(__file__).resolve().parent.parent


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def _http_req(
    url: str,
    *,
    method: str = "GET",
    body: Dict[str, Any] | None = None,
    headers: Dict[str, str] | None = None,
) -> Tuple[int, Dict[str, str], bytes]:
    hdrs = dict(headers or {})
    data: bytes | None = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            return int(resp.status), {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as he:
        return int(he.code), {k.lower(): v for k, v in he.headers.items()}, he.read()


# ── 1. AST hygiene: zero duplicate dict keys & zero CRLF ────────────────────


def test_awnix_uprize_desktop_has_zero_duplicate_dict_keys_and_lf_only():
    path = LINUX_DIR / "awnix-uprize-desktop"
    raw = path.read_bytes()
    assert b"\r\n" not in raw, "awnix-uprize-desktop must be LF-only"
    tree = ast.parse(raw.decode("utf-8"))
    dups: List[Tuple[int, str, int, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            seen: Dict[str, int] = {}
            for k in node.keys:
                if isinstance(k, ast.Constant) and isinstance(k.value, str):
                    if k.value in seen:
                        dups.append((node.lineno, k.value, seen[k.value], k.lineno))
                    else:
                        seen[k.value] = k.lineno
    assert dups == [], f"Duplicate string keys in dict literals: {dups}"


# ── 2. Native bridge action resolution (Waybar suite, URL browser, 4 tiers) ─


def test_bridge_resolves_all_waybar_suite_apps_and_validated_browser_urls(tmp_path: Path):
    ud = _load("uprize_click_bridge_test", "awnix-uprize-desktop")

    waybar_suite_ids = (
        "aitherone",
        "awdesk",
        "decisions",
        "inbox",
        "aithermail",
        "aitherbrowser",
        "nexus",
        "awsh",
        "awnode",
        "strata",
        "care",
        "swarm",
        "files",
        "terminal",
        "browser",
        "settings",
        "zeroauthy",
        "salescompel",
    )
    for app_id in waybar_suite_ids:
        argv = ud.resolve_bridge_action("app.open", {"app": app_id}, home=tmp_path)
        assert argv is not None and len(argv) >= 1, f"app.open missing handler for {app_id}"
        assert "awnix-inbox" not in " ".join(argv), f"stale nonexistent awnix-inbox mapped for {app_id}"

    # Browser forwards safe http(s) URLs cleanly to awnix-open-browser
    argv_url = ud.resolve_bridge_action(
        "app.open", {"app": "browser", "url": "https://getartcraft.com/"}, home=tmp_path
    )
    assert argv_url is not None
    assert argv_url[0].endswith("awnix-open-browser")
    assert argv_url[1:] == ["https://getartcraft.com/"]

    argv_ab_url = ud.resolve_bridge_action(
        "app.open", {"app": "aitherbrowser", "url": "http://127.0.0.1:12345"}, home=tmp_path
    )
    assert argv_ab_url is not None and argv_ab_url[1:] == ["--aitherbrowser", "http://127.0.0.1:12345"]

    # Unsafe URLs are stripped rather than passed as flags or javascript: schemes
    for bad_url in ("javascript:alert(1)", "--incognito", "file:///etc/passwd", "https://a.test/ bad"):
        argv_bad = ud.resolve_bridge_action("app.open", {"app": "browser", "url": bad_url}, home=tmp_path)
        assert argv_bad is not None and len(argv_bad) == 1, f"unsafe URL leaked into argv: {bad_url} -> {argv_bad}"

    # All 4 OS progression tiers + Zen resolve cleanly
    for stage_in, expected in (
        ("hearth", "hearth"),
        ("home", "hearth"),
        ("aitheros", "aitheros"),
        ("uprizeos", "uprizeos"),
        ("fairies", "fairies"),
        ("zen", "zen"),
    ):
        argv_stage = ud.resolve_bridge_action("shell.switch", {"target": stage_in}, home=tmp_path)
        assert argv_stage is not None and argv_stage[-2:] == ["stage", expected]
    assert ud.resolve_bridge_action("shell.switch", {"target": "evil;rm -rf /"}, home=tmp_path) is None


def test_context_menu_terminal_and_browser_resolution_never_hardcodes_missing_kitty(tmp_path: Path):
    ud = _load("uprize_click_ctx_test", "awnix-uprize-desktop")
    lbin = tmp_path / ".local" / "bin"
    lbin.mkdir(parents=True)

    # Without awnix-terminal, prefers installed foot over missing kitty
    with mock.patch.object(ud.shutil, "which", side_effect=lambda name: "/usr/bin/foot" if name == "foot" else None):
        assert ud._resolve_terminal_cmd(lbin) == ["/usr/bin/foot"]

    # Falls back to another installed terminal (e.g. alacritty) when foot is absent
    with mock.patch.object(
        ud.shutil, "which", side_effect=lambda name: "/usr/bin/alacritty" if name == "alacritty" else None
    ):
        assert ud._resolve_terminal_cmd(lbin) == ["/usr/bin/alacritty"]

    # When awnix-terminal wrapper exists, uses it first
    custom_term = lbin / "awnix-terminal"
    custom_term.write_text("#!/bin/sh\n", encoding="utf-8")
    assert ud._resolve_terminal_cmd(lbin) == [str(custom_term)]

    # Browser resolver prefers awnix-open-browser over legacy awnix-browser
    open_br = lbin / "awnix-open-browser"
    open_br.write_text("#!/bin/sh\n", encoding="utf-8")
    assert ud._resolve_browser_cmd(lbin) == [str(open_br)]

    # Source check: context menus include FAIRIES mode and do not hardcode ["kitty"]
    src = (LINUX_DIR / "awnix-uprize-desktop").read_text(encoding="utf-8")
    assert 'else ["kitty"]' not in src
    assert src.count("Switch Mode: FAIRIES") >= 2


# ── 3. Cross-OS /api/uprize/bootstrap parity (Linux / macOS / Windows) ──────


def test_bootstrap_endpoint_supports_linux_macos_windows_tracks_and_attachment():
    ud = _load("uprize_click_bootstrap_test", "awnix-uprize-desktop")
    srv = ud.UprizeLocalWebServer(web_dir=None, port=0)
    base = srv.start()
    try:
        # Windows PowerShell + track=zeroauthy + github handle + download=1
        st_w, hdr_w, body_w = _http_req(
            f"{base}api/uprize/bootstrap?os=windows&workspace=ws_demo&track=zeroauthy&github=@octocat&download=1"
        )
        txt_w = body_w.decode("utf-8")
        assert st_w == 200
        assert "attachment" in hdr_w.get("content-disposition", "")
        assert 'filename="uprizeos-setup.ps1"' in hdr_w.get("content-disposition", "")
        assert "$ErrorActionPreference" in txt_w
        assert "occupysaas/zeroauthy.git" in txt_w
        assert '$GhHandle = "octocat"' in txt_w
        assert '$Workspace = "ws_demo"' in txt_w

        # macOS POSIX + track=salescompel + inline default
        st_m, hdr_m, body_m = _http_req(
            f"{base}api/uprize/bootstrap?os=macos&track=salescompel&github=bad;rm%20-rf"
        )
        txt_m = body_m.decode("utf-8")
        assert st_m == 200
        assert "inline" in hdr_m.get("content-disposition", "")
        assert 'filename="uprizeos-setup.sh"' in hdr_m.get("content-disposition", "")
        assert "(macOS)" in txt_m
        assert "occupysaas/salescompel.git" in txt_m
        assert 'GH_HANDLE=""' in txt_m  # injection stripped

        # Linux POSIX + track=agents + basePath stripped
        st_l, _hdr_l, body_l = _http_req(f"{base}uprizeos/api/uprize/bootstrap?os=linux&track=agents")
        txt_l = body_l.decode("utf-8")
        assert st_l == 200
        assert "(Linux)" in txt_l
        assert "occupysaas/zeroauthy.git" in txt_l
        assert "occupysaas/salescompel.git" in txt_l
    finally:
        srv.stop()


# ── 4. M8 Backends parity: require_vision/require_audio + Anthropic blocklist ─


def test_backends_route_param_aliases_and_anthropic_blocklist_and_ssrf_guard():
    ud = _load("uprize_click_backends_test", "awnix-uprize-desktop")

    # require_vision / require_audio aliases are accepted alongside needs_vision / needs_audio
    captured: Dict[str, Any] = {}

    def fake_invoke(stem: str, fn_names: Tuple[str, ...], **kwargs: Any) -> Dict[str, Any]:
        if stem == "awnix_model_router":
            captured.update(kwargs.get("named") or {})
            return {"ok": True, "available": True, "result": {"ok": True, "tier": 1, "backend_id": "local-awzeal"}}
        return {"ok": False, "available": False, "error": f"{stem}_unavailable"}

    with mock.patch.object(ud, "platform_invoke", side_effect=fake_invoke):
        code, doc = ud.platform_route(
            "POST",
            "/api/backends/route",
            {},
            {"task_class": "vision_parse", "os_tier": "uprizeos", "require_vision": True, "require_audio": True},
        )
        assert code == 200 and doc["ok"] is True
        assert captured["needs_vision"] is True
        assert captured["needs_audio"] is True

        captured.clear()
        code_g, _ = ud.platform_route(
            "GET",
            "/api/backends/route",
            {"task_class": ["voice_stt"], "require_audio": ["true"]},
            {},
        )
        assert code_g == 200 and captured["needs_audio"] is True

    # Anthropic / Claude permanently blocked across id, base_url, model, and label
    for payload in (
        {"backend_id": "anthropic-custom", "base_url": "https://example.com/v1", "model": "gpt-4o"},
        {"backend_id": "custom1", "base_url": "https://api.anthropic.com/v1", "model": "default"},
        {"backend_id": "custom2", "base_url": "https://openrouter.ai/api/v1", "model": "claude-3-5-sonnet"},
        {"backend_id": "custom3", "base_url": "https://example.com/v1", "label": "Claude Direct", "model": "default"},
    ):
        c_blk, d_blk = ud.platform_route("POST", "/api/backends/configure", {}, payload)
        assert c_blk == 403 and d_blk.get("error") == "provider_blocked", f"expected block for {payload}, got {c_blk} {d_blk}"

    # SSRF metadata URLs blocked
    c_ssrf, d_ssrf = ud.platform_route(
        "POST",
        "/api/backends/configure",
        {},
        {"backend_id": "meta1", "base_url": "http://169.254.169.254/latest/meta-data", "model": "default"},
    )
    assert c_ssrf == 400 and d_ssrf.get("error") == "ssrf_blocked"


# ── 5. CORS OPTIONS basePath stripping & zero-404 full API route matrix ─────


def test_local_server_cors_options_basepath_and_full_api_route_matrix():
    ud = _load("uprize_click_matrix_test", "awnix-uprize-desktop")
    srv = ud.UprizeLocalWebServer(web_dir=None, port=0)
    base = srv.start()
    try:
        # Preflight OPTIONS with /uprizeos basePath allows PATCH & DELETE for loopback origin
        st_opt, hdr_opt, _ = _http_req(
            f"{base}uprizeos/api/workos/authkit/invites",
            method="OPTIONS",
            headers={"Origin": base.rstrip("/")},
        )
        assert st_opt == 204
        assert "PATCH" in hdr_opt.get("access-control-allow-methods", "")
        assert "DELETE" in hdr_opt.get("access-control-allow-methods", "")
        assert hdr_opt.get("access-control-allow-origin") == base.rstrip("/")

        # Untrusted cross-origin OPTIONS rejected 403
        st_bad_opt, _, _ = _http_req(
            f"{base}uprizeos/api/workos/status",
            method="OPTIONS",
            headers={"Origin": "https://evil.example.com"},
        )
        assert st_bad_opt == 403

        # Core GET endpoints return JSON and NEVER 404 (mock slow external subprocess/network probes)
        get_routes = (
            "/health",
            "/api/platform-pulse",
            "/api/agents/graph",
            "/api/beadspace/graph?view=public",
            "/api/activity-rings?mode=create&device=desktop",
            "/api/uprize/integrations",
            "/api/drive/status",
            "/api/tiers",
            "/api/telemetry",
            "/api/spatial/capabilities",
            "/api/skydive/status",
            "/api/extensions?kind=all",
            "/api/posture",
            "/api/brain/status",
            "/api/enterprise/status",
            "/api/enterprise/zeroauthy/session",
            "/api/enterprise/salescompel/deals",
            "/api/enterprise/salescompel/accounts",
            "/api/proton/status",
            "/api/backends",
            "/api/backends/route?task_class=actionbar_intent",
            "/api/workos/status",
            "/api/workos/domains",
            "/api/workos/sso/connections",
            "/api/workos/iam/principals",
            "/api/workos/fga/warrants",
            "/api/workos/permits",
            "/api/workos/audit/tail",
            "/api/workos/audit/verify",
            "/api/workos/trust/status",
            "/api/workos/secrets/metadata",
            "/api/workos/authkit/status",
            "/api/workos/authkit/sessions",
            "/api/workos/authkit/invites",
            "/api/workos/authkit/mfa-policy",
            "/api/workos/radar/policy",
            "/api/workos/radar/events",
            "/api/workos/radar/blocklist",
        )
        with (
            mock.patch.object(ud, "platform_invoke", return_value={"ok": True, "available": True, "result": {"ok": True}}),
            mock.patch.object(ud, "_http_json_request", return_value=(503, {"ok": False, "error": "mock_offline"})),
            mock.patch.object(ud, "_probe_url_health", return_value=(False, 0, "mock_offline")),
            mock.patch.object(ud, "_probe_port", return_value=False),
            mock.patch.object(ud, "collect_uprize_telemetry", return_value={"ok": True, "drive": {"up": False}}),
            mock.patch.object(ud, "collect_os_snapshot", return_value={"services": {}}),
        ):
            for route in get_routes:
                st, hdrs, raw = _http_req(f"{base}{route.lstrip('/')}")
                assert st != 404, f"GET {route} unexpectedly returned 404"
                assert "application/json" in hdrs.get("content-type", ""), f"GET {route} must return JSON, got {hdrs}"
                doc = json.loads(raw.decode("utf-8"))
                assert isinstance(doc, dict), f"GET {route} returned non-object JSON"

            # POST /api/mcp-ui/project synthesizes a valid A2UI v0.9 surface even without a2ui-host
            st_mcp, hdr_mcp, raw_mcp = _http_req(
                f"{base}api/mcp-ui/project",
                method="POST",
                body={"pack": "salescompel", "tool_name": "deals.list"},
            )
            assert st_mcp == 200 and "application/json" in hdr_mcp.get("content-type", "")
            mcp_doc = json.loads(raw_mcp.decode("utf-8"))
            assert mcp_doc.get("ok") is True and "createSurface" in str(mcp_doc.get("a2uiSource") or "")

            # POST /api/stage validates 4-tier stage requests
            st_bad_stage, _, _ = _http_req(f"{base}api/stage", method="POST", body={"stage": "nonexistent_stage"})
            assert st_bad_stage == 400
    finally:
        srv.stop()


# ── 6. Frontend click-audit invariants (runs when sibling uprizeos tree exists) ─


def test_uprizeos_frontend_click_audit_invariants():
    repo_root = LINUX_DIR.parent.parent
    cands = [
        repo_root.parent / "uprizeos" / ".worktrees" / "openaw-exact-themes" / "src",
        repo_root.parent / "uprizeos" / ".worktrees" / "swarm-click-audit-20261228" / "src",
        repo_root.parent / "uprizeos" / "src",
        repo_root.parent.parent.parent / "uprizeos" / ".worktrees" / "openaw-exact-themes" / "src",
        repo_root.parent.parent.parent / "uprizeos" / ".worktrees" / "swarm-click-audit-20261228" / "src",
        repo_root.parent.parent.parent / "uprizeos" / "src",
    ]
    src_dir = next((c for c in cands if c.is_dir()), None)
    if src_dir is None:
        pytest.skip("uprizeos frontend checkout not present alongside aitheros-ui")

    # 1. Zero raw fetch('/api/...') calls in .tsx components (must route via platformFetch / static-client-fallback)
    raw_fetch_hits: List[str] = []
    raw_fetch_re = re.compile(r"\bfetch\s*\(\s*['\"`]/api/")
    for tsx in sorted(src_dir.rglob("*.tsx")):
        text = tsx.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), 1):
            if raw_fetch_re.search(line):
                raw_fetch_hits.append(f"{tsx.relative_to(src_dir)}:{lineno}: {line.strip()}")
    assert raw_fetch_hits == [], f"Raw fetch('/api/...') in .tsx breaks static exports: {raw_fetch_hits}"

    # 2. Both window hosts disable descendant pointer events when swept ("Show Desktop")
    for fname in ("components/uprize/uprize-basic-windows.tsx", "components/uprize/dynamic-ai-windows.tsx"):
        txt = (src_dir / fname).read_text(encoding="utf-8")
        assert "[&_*]:!pointer-events-none" in txt, f"{fname} must block swept window click interception"
        assert "onPointerCancel" in txt and "onLostPointerCapture" in txt, f"{fname} must clear resize state on cancel"

    # 3. Every /api/* endpoint referenced in frontend code is handled by awnix-uprize-desktop
    ud_src = (LINUX_DIR / "awnix-uprize-desktop").read_text(encoding="utf-8")
    api_re = re.compile(r"['\"`](/api/[a-z0-9_/-]+)")
    referenced = set()
    openaw_fetch_re = re.compile(r"openawFetch(?:<[^>]*>)?\s*\(\s*['\"`](/api/[a-z0-9_/-]+)")
    for f in list(src_dir.rglob("*.ts")) + list(src_dir.rglob("*.tsx")):
        if "/app/api/" in str(f) or f.name == "openaw-cloud-bridge.ts":
            continue
        code_only = re.sub(r"/\*[\s\S]*?\*/", "", f.read_text(encoding="utf-8"))
        code_only = re.sub(r"(?m)//.*$", "", code_only)
        # Skip external https://www.openaw.org calls routed through openawFetch(...)
        openaw_spans = [om.span(1) for om in openaw_fetch_re.finditer(code_only)]
        for m in api_re.finditer(code_only):
            if any(s <= m.start(1) <= e for (s, e) in openaw_spans):
                continue
            referenced.add(m.group(1).rstrip("/"))
    missing = sorted(
        ep for ep in referenced
        if ep not in ud_src and not any(ud_src.find(prefix) != -1 and ep.startswith(prefix) for prefix in (
            "/api/enterprise/salescompel/",
            "/api/research/status",
            "/api/backends/",
            "/api/win/",
        ))
    )
    assert missing == [], f"Frontend /api/* endpoints missing from awnix-uprize-desktop: {missing}"
