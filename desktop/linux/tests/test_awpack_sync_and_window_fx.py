"""Regression tests for Wave 4 Track A1:
  - P0-1: `awnix-awpack-sync` global flags (--quiet/--json/--config/--state-dir/--tier)
          accepted both before and after subcommands {sync,check,status,apply}, plus
          systemd `ExecStart` contract and `awnix_awpack_manager.py` deployment check.
  - P0-2: `awnix-window-fx` `EpoxyGLRenderer.render` properly bound on `EpoxyGLRenderer`
          (fixing the 60 FPS AttributeError crash spam) plus one-shot `safe_gl_render`
          automatic Cairo fallback on render errors.
"""
from __future__ import annotations

import ast
import importlib.machinery
import importlib.util
import json
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

AWPACK_SYNC_PATH = LINUX_DIR / "awnix-awpack-sync"
AWPACK_SERVICE_PATH = LINUX_DIR / "awnix-awpack-sync.service"
WINDOW_FX_PATH = LINUX_DIR / "awnix-window-fx"
FLEET_CHECKIN_PATH = LINUX_DIR / "awnix-fleet-checkin"


def _load_script(mod_name: str, path: Path) -> Any:
    loader = importlib.machinery.SourceFileLoader(mod_name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    loader.exec_module(mod)
    return mod


# =============================================================================
# P0-1: awnix-awpack-sync CLI flag parsing & systemd ExecStart contract
# =============================================================================


@pytest.mark.parametrize(
    "argv,expected_cmd,expected_quiet,expected_json,expected_tier",
    [
        (["sync", "--quiet"], "sync", True, False, None),
        (["--quiet", "sync"], "sync", True, False, None),
        (["sync", "--json"], "sync", False, True, None),
        (["--json", "sync"], "sync", False, True, None),
        (["check", "--json"], "check", False, True, None),
        (["--json", "check"], "check", False, True, None),
        (["check", "--quiet", "--sync"], "check", True, False, None),
        (["--quiet", "check", "--sync"], "check", True, False, None),
        (["status", "--json"], "status", False, True, None),
        (["--json", "status"], "status", False, True, None),
        (["status", "--quiet"], "status", True, False, None),
        (["apply", "--dry-run", "--json"], "apply", False, True, None),
        (["--json", "apply", "--dry-run"], "apply", False, True, None),
        (["apply", "aitheros-ui", "--quiet"], "apply", True, False, None),
        (["--tier", "hearth", "status", "--json"], "status", False, True, "hearth"),
        (["status", "--tier", "fairies", "--json"], "status", False, True, "fairies"),
        (["--quiet", "sync", "--tier", "aitheros"], "sync", True, False, "aitheros"),
    ],
)
def test_awpack_sync_global_flags_work_before_and_after_all_subcommands(
    argv: List[str],
    expected_cmd: str,
    expected_quiet: bool,
    expected_json: bool,
    expected_tier: str | None,
):
    cli = _load_script("awnix_awpack_sync_p0_1_mod", AWPACK_SYNC_PATH)
    ap = cli.build_parser()
    args = ap.parse_args(argv)
    assert args.subcommand == expected_cmd
    assert args.quiet is expected_quiet
    assert args.as_json is expected_json
    assert args.tier == expected_tier


def test_awpack_sync_mixed_root_and_subparser_paths_do_not_clobber(tmp_path: Path):
    cli = _load_script("awnix_awpack_sync_p0_1_paths_mod", AWPACK_SYNC_PATH)
    ap = cli.build_parser()
    cfg = tmp_path / "awpack.yaml"
    st_dir = tmp_path / "state"

    # Root --config preserved when subcommand also supplies --json & --state-dir
    a1 = ap.parse_args(["--config", str(cfg), "check", "--json", "--state-dir", str(st_dir)])
    assert a1.subcommand == "check"
    assert a1.config == cfg
    assert a1.state_dir == st_dir
    assert a1.as_json is True
    assert a1.quiet is False

    # Root --quiet preserved when subcommand supplies --config
    a2 = ap.parse_args(["--quiet", "sync", "--config", str(cfg)])
    assert a2.subcommand == "sync"
    assert a2.quiet is True
    assert a2.config == cfg

    # Post-subcommand --config and --state-dir work on apply with positional package names
    a3 = ap.parse_args(["apply", "awcode", "aitheros-ui", "--dry-run", "--json", "--config", str(cfg)])
    assert a3.subcommand == "apply"
    assert a3.packages == ["awcode", "aitheros-ui"]
    assert a3.dry_run is True
    assert a3.as_json is True
    assert a3.config == cfg


def test_awpack_sync_main_executes_sync_quiet_check_json_and_status_json(capsys: pytest.CaptureFixture[str]):
    cli = _load_script("awnix_awpack_sync_p0_1_main_mod", AWPACK_SYNC_PATH)
    sample_payload: Dict[str, Any] = {
        "ok": True,
        "awpack_available": True,
        "repo_signed_verified": True,
        "total_packages": 45,
        "installed_count": 12,
        "updates_count": 0,
        "held_count": 0,
        "updates": [],
        "packages": [],
    }

    # 1. `awnix-awpack-sync sync --quiet` exits 0 with zero stdout
    with mock.patch.object(cli.awm, "check_updates", return_value=dict(sample_payload)) as m_chk:
        rc = cli.main(["sync", "--quiet"])
        assert rc == 0
        m_chk.assert_called_once()
        assert m_chk.call_args.kwargs["sync"] is True
        assert capsys.readouterr().out == ""

    # 2. `awnix-awpack-sync check --json` exits 0 and prints valid JSON
    with mock.patch.object(cli.awm, "check_updates", return_value=dict(sample_payload)) as m_chk:
        rc = cli.main(["check", "--json"])
        assert rc == 0
        m_chk.assert_called_once()
        assert m_chk.call_args.kwargs["sync"] is False
        parsed = json.loads(capsys.readouterr().out)
        assert parsed["ok"] is True and parsed["total_packages"] == 45

    # 3. `awnix-awpack-sync status --json` exits 0 and prints valid JSON
    with mock.patch.object(cli.awm, "get_awpack_status", return_value=dict(sample_payload)) as m_st:
        rc = cli.main(["status", "--json"])
        assert rc == 0
        m_st.assert_called_once()
        parsed = json.loads(capsys.readouterr().out)
        assert parsed["ok"] is True and parsed["repo_signed_verified"] is True


def test_awpack_sync_service_execstart_parses_cleanly_and_deploy_map_present():
    cli = _load_script("awnix_awpack_sync_p0_1_svc_mod", AWPACK_SYNC_PATH)
    svc_text = AWPACK_SERVICE_PATH.read_text(encoding="utf-8")
    exec_lines = [ln.split("=", 1)[1].strip() for ln in svc_text.splitlines() if ln.startswith("ExecStart=")]
    assert len(exec_lines) == 1
    tokens = shlex.split(exec_lines[0])
    assert tokens[0].endswith("awnix-awpack-sync")
    args = cli.build_parser().parse_args(tokens[1:])
    assert args.subcommand == "sync"
    assert args.quiet is True

    # Confirm awnix-awpack-sync searches sibling, ~/.local/bin, and ~/.local/share/awnix
    sync_src = AWPACK_SYNC_PATH.read_text(encoding="utf-8")
    assert '".local" / "bin"' in sync_src
    assert '".local" / "share" / "awnix"' in sync_src

    # Confirm fleet-checkin deploys awnix_awpack_manager.py and awnix-awpack-sync + units
    fc = _load_script("awnix_fc_p0_1_deploy_mod", FLEET_CHECKIN_PATH)
    assert "awnix_awpack_manager.py" in fc.BIN_FILES
    assert "awnix-awpack-sync" in fc.BIN_FILES
    assert "awnix-awpack-sync.service" in fc.SYSTEMD_USER_FILES
    assert "awnix-awpack-sync.timer" in fc.SYSTEMD_USER_FILES

    # Live subprocess self-test + `status --json`
    r_self = subprocess.run(
        [sys.executable, str(AWPACK_SYNC_PATH), "--self-test"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert r_self.returncode == 0, r_self.stderr
    assert "PASS" in r_self.stdout

    r_status = subprocess.run(
        [sys.executable, str(AWPACK_SYNC_PATH), "status", "--json"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert r_status.returncode == 0, r_status.stderr
    parsed_status = json.loads(r_status.stdout)
    assert isinstance(parsed_status, dict)
    assert "updates_count" in parsed_status


# =============================================================================
# P0-2: awnix-window-fx EpoxyGLRenderer.render & one-shot Cairo fallback
# =============================================================================


def test_epoxy_gl_renderer_has_bound_render_method_and_executes_draw_calls():
    fx = _load_script("awnix_window_fx_p0_2_mod", WINDOW_FX_PATH)

    # AST + runtime check: render MUST be a direct method of EpoxyGLRenderer (not nested in release_idle_memory)
    assert callable(getattr(fx.EpoxyGLRenderer, "render", None))
    tree = ast.parse(WINDOW_FX_PATH.read_text(encoding="utf-8"))
    cls_node = next(
        n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "EpoxyGLRenderer"
    )
    cls_methods = {n.name for n in cls_node.body if isinstance(n, ast.FunctionDef)}
    assert "render" in cls_methods
    assert "release_idle_resources" in cls_methods

    rel_node = next(
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "release_idle_memory"
    )
    nested_defs = [n.name for n in ast.walk(rel_node) if isinstance(n, ast.FunctionDef) and n is not rel_node]
    assert "render" not in nested_defs

    # Exercise EpoxyGLRenderer.render with a mock GL state (headless, zero libGLES dependency)
    r = fx.EpoxyGLRenderer.__new__(fx.EpoxyGLRenderer)
    calls: List[tuple] = []
    r.ready = True
    r.program = 7
    r.vao = 3
    r.dummy_tex = 1
    r.uniforms = {
        "u_resolution": 1,
        "u_rect": 2,
        "u_progress": 3,
        "u_kind": 4,
        "u_seed": 5,
        "u_has_tex": 6,
        "u_accent": 7,
        "u_tex": 8,
    }
    r.delete_textures = lambda ids: calls.append(("delete_textures", list(ids)))
    r.load_burst_texture = lambda b: setattr(b, "tex_loaded", True)
    r.glViewport = lambda x, y, w, h: calls.append(("glViewport", x, y, w, h))
    r.glClearColor = lambda *a: calls.append(("glClearColor", a))
    r.glClear = lambda mask: calls.append(("glClear", mask))
    r.glEnable = lambda cap: calls.append(("glEnable", cap))
    r.glBlendFunc = lambda s, d: calls.append(("glBlendFunc", s, d))
    r.glUseProgram = lambda p: calls.append(("glUseProgram", p))
    r.glBindVertexArray = lambda v: calls.append(("glBindVertexArray", v))
    r.glUniform1f = lambda loc, val: calls.append(("glUniform1f", loc, val))
    r.glUniform1i = lambda loc, val: calls.append(("glUniform1i", loc, val))
    r.glUniform2f = lambda loc, a, b: calls.append(("glUniform2f", loc, a, b))
    r.glUniform3f = lambda loc, a, b, c: calls.append(("glUniform3f", loc, a, b, c))
    r.glUniform4f = lambda loc, a, b, c, d: calls.append(("glUniform4f", loc, a, b, c, d))
    r.glActiveTexture = lambda u: calls.append(("glActiveTexture", u))
    r.glBindTexture = lambda tgt, tid: calls.append(("glBindTexture", tgt, tid))
    r.glDrawArrays = lambda mode, first, count: calls.append(("glDrawArrays", mode, first, count))

    eng = fx.BurstEngine()
    eng.spawn_in(100, 120, 640, 480, now_t=time.monotonic() - 0.05)

    ok = fx.safe_gl_render(r, 1920, 1080, 2, eng)
    assert ok is True
    assert ("glViewport", 0, 0, 3840, 2160) in calls
    assert ("glDrawArrays", fx.GL_TRIANGLES, 0, 6) in calls


def test_safe_gl_render_trips_fallback_once_on_missing_or_crashing_render():
    fx = _load_script("awnix_window_fx_p0_2_fallback_mod", WINDOW_FX_PATH)
    eng = fx.BurstEngine()

    # Case 1: Renderer missing .render (reproduces exact P0-2 AttributeError condition)
    class _BrokenNoRender:
        ready = True

    broken = _BrokenNoRender()
    errors: List[str] = []
    assert fx.safe_gl_render(broken, 1920, 1080, 1, eng, on_error=errors.append) is False
    assert broken.ready is False
    assert len(errors) == 1
    assert "render" in errors[0]

    # Subsequent 60 FPS frames must be silent no-ops (zero error spam)
    for _ in range(10):
        assert fx.safe_gl_render(broken, 1920, 1080, 1, eng, on_error=errors.append) is False
    assert len(errors) == 1

    # Case 2: Renderer whose render() raises RuntimeError mid-frame
    class _CrashingRenderer:
        ready = True
        calls = 0

        def render(self, *_a: Any) -> None:
            self.calls += 1
            raise RuntimeError("GL context lost")

    crasher = _CrashingRenderer()
    errors2: List[str] = []
    assert fx.safe_gl_render(crasher, 1280, 720, 1, eng, on_error=errors2.append) is False
    assert crasher.ready is False
    assert crasher.calls == 1
    assert len(errors2) == 1
    assert "GL context lost" in errors2[0]

    # Subsequent ticks never re-invoke crashing render or spam fallback
    for _ in range(10):
        assert fx.safe_gl_render(crasher, 1280, 720, 1, eng, on_error=errors2.append) is False
    assert crasher.calls == 1
    assert len(errors2) == 1

    # Live subprocess self-test of awnix-window-fx
    r_fx = subprocess.run(
        [sys.executable, str(WINDOW_FX_PATH), "--self-test"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert r_fx.returncode == 0, r_fx.stderr
    assert "PASS" in r_fx.stdout


def test_wave4_track_a1_touched_files_hygiene():
    owner_home = "/home/" + "wz" + "ns"
    for fp in (AWPACK_SYNC_PATH, AWPACK_SERVICE_PATH, WINDOW_FX_PATH, Path(__file__)):
        raw = fp.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {fp.name}"
        txt = raw.decode("utf-8")
        assert owner_home not in txt, f"Hardcoded owner path detected in {fp.name}"
        assert ("Ae" + "ther") not in txt and ("ae" + "ther") not in txt.lower(), f"Brand typo in {fp.name}"
