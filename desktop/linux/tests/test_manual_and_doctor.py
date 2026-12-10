"""Tests for awnix-manual (Living Manual + awm sync) and awnix-doctor (checks + --fix + Fix with Aither)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

LINUX_DIR = Path(__file__).resolve().parent.parent
MANUAL_BIN = LINUX_DIR / "awnix-manual"
MANUAL_DESKTOP = LINUX_DIR / "awnix-manual.desktop"
DOCTOR_BIN = LINUX_DIR / "awnix-doctor"
DOCTOR_DESKTOP = LINUX_DIR / "awnix-doctor.desktop"


def _load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_manual_topics_search_and_awm_sync(capsys):
    mod = _load("awnix_manual_test_mod", MANUAL_BIN)
    assert mod.self_test() == 0
    capsys.readouterr()

    ids = {t["id"] for t in mod.MANUAL_TOPICS}
    for req in ("keybindings", "voice", "snapshots", "power", "aithermesh", "control-center", "installer", "doctor"):
        assert req in ids

    assert mod.main(["--search", "aithermesh", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload and payload[0]["id"] == "aithermesh"

    with tempfile.TemporaryDirectory(prefix="awnix-man-awm-") as td:
        fake_awm = Path(td) / "awm"
        log_f = Path(td) / "calls.txt"
        fake_awm.write_text(
            f"#!/bin/sh\necho \"$@\" >> {log_f!s}\nif [ \"$1\" = \"recall\" ]; then echo \"keybindings: Super+Space\"; fi\n",
            encoding="utf-8",
        )
        fake_awm.chmod(0o755)
        res = mod.sync_to_awm(awm_bin=str(fake_awm))
        assert res["ok"] is True and res["synced"] == len(mod.MANUAL_TOPICS)
        assert "aitherium:awnix:manual" in log_f.read_text(encoding="utf-8")


def test_doctor_checks_fix_and_ask_aither(capsys):
    mod = _load("awnix_doctor_test_mod", DOCTOR_BIN)
    with mock.patch("shutil.which", return_value="/usr/bin/tailscale"):
        assert mod.self_test() == 0

    # Hyprland duplicate left-rail detection
    def _fake_hypr(argv, timeout=1.5):
        if argv == ["hyprctl", "configerrors"]:
            return (0, "")
        if argv == ["hyprctl", "layers", "-j"]:
            return (0, json.dumps({
                "eDP-1": {"levels": {"2": [
                    {"namespace": "awnix-shell-left"},
                    {"namespace": "awnix-shell-left"},
                ]}}
            }))
        if argv == ["hyprctl", "monitors", "-j"]:
            return (0, json.dumps([{"name": "eDP-1", "focused": True, "reserved": [256, 60, 0, 56]}]))
        return (1, "")

    with mock.patch("shutil.which", return_value="/usr/bin/hyprctl"):
        hl = mod.check_hyprland_layers(run_fn=_fake_hypr)
    assert hl["status"] == "fail" and "duplicate awnix-shell-left" in hl["summary"]

    # Fix runs aither-desktop reload (never raw awnix-bars-sync) + systemctl restart
    cmds = []
    with tempfile.TemporaryDirectory(prefix="awnix-doc-fix-") as td:
        home = Path(td)
        lb = home / ".local/bin"
        lb.mkdir(parents=True)
        (lb / "aither-desktop").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (lb / "aither-desktop").chmod(0o755)
        rep = {
            "checks": [
                hl,
                {"id": "chatterbox_voice", "status": "fail", "fix_unit": "aitheros-addon-voice-cloner.service"},
                {"id": "critical_units", "status": "fail", "down_units": ["awnix-palette.service"]},
            ],
            "counts": {"pass": 5, "warn": 0, "fail": 3},
        }
        acts = mod.apply_deterministic_fixes(
            rep,
            home=home,
            run_fn=lambda argv, timeout=4.0: (cmds.append(list(argv)), (0, "ok"))[1],
        )
        joined = [" ".join(c) for c in cmds]
        assert any("aither-desktop reload" in j for j in joined)
        assert not any("awnix-bars-sync" in j for j in joined)
        assert any("aitheros-addon-voice-cloner.service" in j for j in joined)
        assert any("awnix-palette.service" in j for j in joined)
        assert len(acts) >= 3

        (home / ".aither").mkdir()
        (home / ".aither/daemon-token").write_text("secret-tok", encoding="utf-8")
        captured = {}

        def _fake_post(url, body, hdrs):
            captured["url"] = url
            captured["body"] = body
            captured["hdrs"] = hdrs
            return {"reply": "Diagnostics checked."}

        ai = mod.ask_aither_fix(rep, home=home, post_fn=_fake_post)
        assert ai["ok"] is True
        assert captured["url"] == "http://127.0.0.1:10001/chat"
        assert captured["hdrs"]["X-Aither-Local-Token"] == "secret-tok"
        assert "Diagnostics JSON" in captured["body"]["message"]


def test_manual_and_doctor_portability_and_brand():
    legacy_home = "/home/" + "wzns"
    for p in (MANUAL_BIN, MANUAL_DESKTOP, DOCTOR_BIN, DOCTOR_DESKTOP):
        txt = p.read_text(encoding="utf-8")
        assert legacy_home not in txt
        assert "Ae" + "ther" not in txt
        assert "\r\n" not in txt
    assert "Exec=awnix-manual" in MANUAL_DESKTOP.read_text(encoding="utf-8")
    assert "Exec=awnix-doctor --gui" in DOCTOR_DESKTOP.read_text(encoding="utf-8")


def test_doctor_chatterbox_missing_unit_warns_not_fails():
    mod = _load("awnix_doctor_cb_mod", DOCTOR_BIN)
    res_skip = mod.check_chatterbox_voice(
        http_fn=lambda _u, _t: (False, "connection refused"),
        run_fn=lambda argv, timeout=1.5: (1, "No files found for aitheros-addon-voice-cloner.service."),
    )
    assert res_skip["status"] == "warn"
    assert res_skip["fixable"] is False
    assert "not installed" in res_skip["summary"]

    res_fail = mod.check_chatterbox_voice(
        http_fn=lambda _u, _t: (False, "connection refused"),
        run_fn=lambda argv, timeout=1.5: (0, "[Unit]\nDescription=Voice Cloner"),
    )
    assert res_fail["status"] == "fail"
    assert res_fail["fixable"] is True


def test_doctor_ensure_wayland_hypr_env(monkeypatch):
    mod = _load("awnix_doctor_env_mod", DOCTOR_BIN)
    with tempfile.TemporaryDirectory(prefix="awnix-rt-") as td:
        rt = Path(td)
        (rt / "wayland-1").write_text("", encoding="utf-8")
        (rt / "wayland-1.lock").write_text("", encoding="utf-8")
        hdir = rt / "hypr" / "sig-abc123"
        hdir.mkdir(parents=True)
        (hdir / ".socket.sock").write_text("", encoding="utf-8")

        monkeypatch.setenv("XDG_RUNTIME_DIR", str(rt))
        monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
        monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)

        mod._ensure_wayland_hypr_env()
        assert os.environ.get("WAYLAND_DISPLAY") == "wayland-1"
        assert os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") == "sig-abc123"
