"""Unit tests for awnix-keyhud, Hyprland Wave 1/2 drop-ins, and environment.d portability."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from unittest import mock


LINUX_DIR = Path(__file__).resolve().parent.parent
KEYHUD_BIN = LINUX_DIR / "awnix-keyhud"
WAVE12_CONF = LINUX_DIR / "hypr-conf.d" / "60-awnix-wave12.conf"
ENV_CONF = LINUX_DIR / "environment.d" / "60-awnix.conf"
USER_CONF = LINUX_DIR / "awnix-user.conf"


def _load_keyhud():
    loader = importlib.machinery.SourceFileLoader("awnix_keyhud_mod", str(KEYHUD_BIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_modmask_decoding_and_combo_formatting():
    kh = _load_keyhud()
    assert kh.decode_modmask(64) == ["SUPER"]
    assert kh.decode_modmask(65) == ["SUPER", "SHIFT"]
    assert kh.decode_modmask(68) == ["SUPER", "CTRL"]
    assert kh.decode_modmask(72) == ["SUPER", "ALT"]
    assert kh.decode_modmask(73) == ["SUPER", "SHIFT", "ALT"]
    assert kh.format_combo(["SUPER"], "slash") == "SUPER + /"
    assert kh.format_combo(["SUPER", "CTRL"], "c") == "SUPER + CTRL + C"


def test_toml_and_hypr_conf_parsing_and_dedup(tmp_path: Path):
    kh = _load_keyhud()
    toml_p = tmp_path / "bindings.toml"
    toml_p.write_text(
        """
[[bind]]
id = "menu"
keys = ["SUPER", "SPACE"]
desc = "Universal Launcher"
dispatch = "exec"
cmd = "awnix-palette"

[[bind]]
id = "focus_u"
keys = ["SUPER", "K"]
desc = "Focus Up"
dispatch = "movefocus"
cmd = "u"
""",
        encoding="utf-8",
    )
    toml_entries = kh.parse_bindings_toml(toml_p)
    assert len(toml_entries) == 2

    conf_entries = kh.parse_hypr_conf_files([USER_CONF, WAVE12_CONF])
    assert any(c["key"] == "k" and c["mods"] == ("SUPER",) and c["desc"] == "Keybind HUD" for c in conf_entries)
    assert any(c["key"] == "c" and c["mods"] == ("SUPER", "CTRL") and "Control Center" in c["desc"] for c in conf_entries)

    # Simulate vendor bind SUPER+K overridden by 60-awnix-wave12.conf bind
    live = [
        {"modmask": 64, "key": "K", "dispatcher": "movefocus", "arg": "u", "submap": ""},
        {"modmask": 64, "key": "K", "dispatcher": "exec", "arg": "$HOME/.local/bin/awnix-keyhud", "submap": ""},
        {"modmask": 64, "key": "space", "dispatcher": "exec", "arg": "$HOME/.local/bin/awnix-palette", "submap": ""},
        {"modmask": 65, "key": "S", "dispatcher": "exec", "arg": "$HOME/.local/bin/awnix-capture bar", "submap": ""},
        {"modmask": 72, "key": "G", "dispatcher": "exec", "arg": "$HOME/.local/bin/awnix-stratagem", "submap": ""},
        {"modmask": 72, "key": "D", "dispatcher": "exec", "arg": "$HOME/.local/bin/awnix-dictate toggle", "submap": ""},
        {"modmask": 64, "key": "1", "dispatcher": "workspace", "arg": "1", "submap": ""},
    ]
    resolved = kh.resolve_bindings(live, toml_entries=toml_entries, conf_entries=conf_entries)
    k_entries = [x for x in resolved if x["key"] == "k" and x["submap"] == ""]
    assert len(k_entries) == 1
    assert k_entries[0]["desc"] == "Keybind HUD"
    assert "awnix-keyhud" in k_entries[0]["arg"]

    planes_present = {x["plane"] for x in resolved}
    assert planes_present == set(kh.PLANES)


def test_keyhud_execute_and_cli_json_and_selftest(capsys):
    kh = _load_keyhud()
    with mock.patch("subprocess.Popen") as popen_mock:
        ok = kh.execute_binding({"dispatcher": "exec", "arg": "$HOME/.local/bin/awnix-control-center --toggle"})
        assert ok is True
        popen_mock.assert_called_once()
        cmd = popen_mock.call_args[0][0]
        assert "$HOME" not in cmd[2]

    assert kh._awnix_wm is not None
    with mock.patch.object(kh._awnix_wm, "hypr_dispatch", return_value=True) as disp_mock:
        ok2 = kh.execute_binding({"dispatcher": "workspace", "arg": "2"})
        assert ok2 is True
        disp_mock.assert_called_once_with("workspace", "2")

    with mock.patch.object(
        kh._awnix_wm,
        "hypr_json",
        return_value={"address": "0xsp9", "workspace": {"id": -66, "name": "special:hotbar"}},
    ), mock.patch.object(kh._awnix_wm, "hypr_dispatch", return_value=True) as disp_mock2:
        # Must NEVER dispatch settiled onto a window parked in special:*
        assert kh.execute_binding({"dispatcher": "settiled", "arg": ""}) is False
        disp_mock2.assert_not_called()

    res = subprocess.run([sys.executable, str(KEYHUD_BIN), "--self-test"], capture_output=True, text=True, check=True)
    assert json.loads(res.stdout)["ok"] is True


def test_hyprland_dropin_and_user_conf_hygiene():
    user_txt = USER_CONF.read_text(encoding="utf-8")
    wave_txt = WAVE12_CONF.read_text(encoding="utf-8")
    env_txt = ENV_CONF.read_text(encoding="utf-8")

    # Preserve @linux-ux's loupe noanim rule and single-instance left-rail hygiene
    assert "layerrule = noanim, awnix-magnify-loupe" in user_txt
    assert "source = ~/.config/hypr/conf.d/*.conf" in user_txt

    # Zero hardcoded home / runtime / static addreserved / duplicate Super+Shift+A / misspelled brand
    bad_home = "/home/" + "wzns"
    bad_rt = "/run/user/" + "1000"
    bad_brand = "Ae" + "ther"
    for txt in (user_txt, wave_txt, env_txt):
        assert bad_home not in txt
        assert bad_rt not in txt
        assert bad_brand not in txt

    assert "addreserved, 0, 56" not in user_txt
    assert "awnix-appify" not in user_txt
    assert user_txt.count("SUPER SHIFT, A") == 1
    assert "WaylandLinuxDrmSyncobj" in env_txt
    assert "--disable-features=" in env_txt and "WaylandLinuxDrmSyncobj" in env_txt.split("--disable-features=")[1].split("--enable-features=")[0]

    # Required unbinds before rebinds in wave12 drop-in
    for combo in ("SUPER, K", "SUPER, slash", ", Print", "SUPER SHIFT, S", "SUPER CTRL, C", "SUPER CTRL, T", "SUPER SHIFT, H", "SUPER ALT, W"):
        assert f"unbind = {combo}" in wave_txt
    assert "SUPER ALT, W, exec, $HOME/.local/bin/awnix-appify" in wave_txt


def test_match_toml_desc_does_not_mislabel_toggle_layout_as_vim_focus():
    kh = _load_keyhud()
    toml_entries = [
        {"id": "focus-vim-left", "mods": ("SUPER",), "key": "h", "dispatch": "movefocus", "cmd": "l", "desc": "Vim focus left"},
        {"id": "focus-u", "mods": ("SUPER",), "key": "k", "dispatch": "movefocus", "cmd": "u", "desc": "Focus up"},
    ]
    resolved = kh.resolve_bindings(
        [
            {"modmask": 65, "key": "A", "dispatcher": "exec", "arg": "$HOME/.local/bin/aither-desktop toggle-layout", "submap": ""},
        ],
        toml_entries=toml_entries,
    )
    assert len(resolved) == 1
    assert resolved[0]["desc"] == "Toggle Zen / Command Mode"
    assert resolved[0]["desc"] != "Vim focus left"
