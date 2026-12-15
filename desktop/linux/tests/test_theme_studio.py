"""Unit tests for awnix-theme-studio, tokens/themes_12.json, wallpaper cache, nvim/Chromium safety & awnix-theme shim."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import struct
import subprocess
import sys
import tempfile
from pathlib import Path


LINUX_DIR = Path(__file__).resolve().parent.parent
STUDIO_BIN = LINUX_DIR / "awnix-theme-studio"
SHIM_BIN = LINUX_DIR / "awnix-theme"
DESKTOP_FILE = LINUX_DIR / "awnix-theme-studio.desktop"
TOKENS_JSON = LINUX_DIR / "tokens" / "themes_12.json"

EXPECTED_IDS = [
    "aitherium-obsidian",
    "tokyo-night",
    "catppuccin-mocha",
    "gruvbox",
    "nord",
    "rose-pine",
    "kanagawa",
    "everforest",
    "matte-black",
    "ethereal",
    "solarized-dark",
    "daylight",
]


def _load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_12_themes_schema_and_flagship_default():
    raw = json.loads(TOKENS_JSON.read_text(encoding="utf-8"))
    assert raw["default"] == "aitherium-obsidian"
    themes = raw["themes"]
    assert [t["id"] for t in themes] == EXPECTED_IDS

    required_keys = {
        "id", "name", "is_light", "bg_deep", "bg_base", "bg_surface", "bg_elevated",
        "fg", "fg_dim", "muted", "accent", "accent_alt", "good", "warn", "urgent",
        "border", "opacity", "radius", "wallpaper",
    }
    for t in themes:
        assert required_keys.issubset(t.keys())
        assert set(t["wallpaper"].keys()) == {"top", "mid", "bottom", "glow", "accent_orb"}
    obsidian = themes[0]
    assert obsidian["bg_deep"].lower() == "#07080b"
    assert obsidian["accent"].lower() == "#00e5ff"
    assert themes[-1]["id"] == "daylight"
    assert themes[-1]["is_light"] is True


def test_wallpaper_png_generation_is_1920x1080():
    mod = _load("awnix_theme_studio_wp", STUDIO_BIN)
    th = mod.load_themes(TOKENS_JSON)[0]
    png = mod.generate_wallpaper_png(th, 1920, 1080)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    w, h = struct.unpack("!II", png[16:24])
    assert (w, h) == (1920, 1080)


def test_atomic_apply_preserves_desktop_json_and_handles_nvim_and_chromium():
    mod = _load("awnix_theme_studio_apply", STUDIO_BIN)
    with tempfile.TemporaryDirectory(prefix="awnix-theme-test-") as td:
        home = Path(td)
        rt = home / "rt"
        cfg_dir = home / ".config" / "awnix"
        cfg_dir.mkdir(parents=True)
        (cfg_dir / "desktop.json").write_text(json.dumps({
            "schema": 1,
            "brand": "GargBot",
            "tenant": "tnt_garg",
            "layout_mode": "command",
            "top_bar_mode": "single",
            "left_rail_pinned": True,
            "left_rail_mode": "push",
            "left_rail_width": 248,
            "modules": {"left_rail": True, "bottom_dock": False},
        }), encoding="utf-8")

        # Existing init.vim -> MUST NOT create init.lua (prevents E5422)
        nvim_dir = home / ".config" / "nvim"
        nvim_dir.mkdir(parents=True)
        (nvim_dir / "init.vim").write_text("set number\n", encoding="utf-8")

        # Existing Chromium Preferences -> preserve bookmarks/extensions
        chrom_dir = home / ".config" / "chromium" / "Default"
        chrom_dir.mkdir(parents=True)
        (chrom_dir / "Preferences").write_text(json.dumps({
            "bookmark_bar": {"show_on_all_tabs": True},
            "extensions": {"settings": {"ext1": {"state": 1}}},
        }), encoding="utf-8")

        # Warm cache first, then measure switch latency (<150ms)
        mod.warm_wallpaper_cache(cache_dir=home / ".cache" / "awnix" / "wallpapers", tokens_path=TOKENS_JSON)
        res = mod.apply_theme("daylight", home=home, rt_dir=rt, tokens_path=TOKENS_JSON, live_reload=False, async_bg=False)
        assert res["ok"] is True
        assert res["elapsed_ms"] < 150.0
        assert res["nvim_mode"] == "init.vim"
        assert res["chromium_updated"] is True
        assert not (nvim_dir / "init.lua").exists()
        assert "luafile ~/.config/nvim/lua/awnix-theme.lua" in (nvim_dir / "init.vim").read_text(encoding="utf-8")
        assert (nvim_dir / "lua" / "awnix-theme.lua").is_file()

        # Verify desktop.json preservation
        dcfg = json.loads((cfg_dir / "desktop.json").read_text(encoding="utf-8"))
        assert dcfg["brand"] == "GargBot"
        assert dcfg["tenant"] == "tnt_garg"
        assert dcfg["top_bar_mode"] == "single"
        assert dcfg["left_rail_width"] == 248
        assert dcfg["theme"]["preset"] == "daylight"

        # Verify theme directory files & identical waybar CSS
        tdir = cfg_dir / "theme"
        assert (tdir / "current").read_text(encoding="utf-8").strip() == "daylight"
        live_json = json.loads((tdir / "darkglass-live.json").read_text(encoding="utf-8"))
        assert live_json["source"] == "awnix-theme-studio"
        assert (tdir / "waybar.css").read_text(encoding="utf-8") == (tdir / "waybar-unified.css").read_text(encoding="utf-8")
        assert "#custom-win-0" in (tdir / "waybar.css").read_text(encoding="utf-8")
        assert (tdir / "wallpaper.png").is_file()

        # Verify foot.ini idempotence
        foot_txt = (home / ".config" / "foot" / "foot.ini").read_text(encoding="utf-8")
        assert foot_txt.count("include=~/.config/awnix/theme/foot.ini") == 1
        mod.apply_theme("tokyo-night", home=home, rt_dir=rt, tokens_path=TOKENS_JSON, live_reload=False, async_bg=False)
        foot_txt2 = (home / ".config" / "foot" / "foot.ini").read_text(encoding="utf-8")
        assert foot_txt2.count("include=~/.config/awnix/theme/foot.ini") == 1

        # Verify Chromium Preferences preserved bookmarks & updated color_scheme2
        cprefs = json.loads((chrom_dir / "Preferences").read_text(encoding="utf-8"))
        assert cprefs["bookmark_bar"]["show_on_all_tabs"] is True
        assert cprefs["extensions"]["settings"]["ext1"]["state"] == 1
        assert cprefs["browser"]["theme"]["color_scheme2"] == 2  # tokyo-night is dark

        # Verify Desk & Aither sync files
        desk_th = json.loads((home / ".config" / "Desk" / "theme.json").read_text(encoding="utf-8"))
        assert desk_th["source"] == "awnix-theme-studio"
        assert desk_th["preset"] == "tokyo-night"


def test_awnix_theme_shim_delegation():
    shim = _load("awnix_theme_shim_test", SHIM_BIN)
    assert shim.translate_args(["set", "nord"]) == ["apply", "nord"]
    assert shim.translate_args(["next"]) == ["next"]
    assert shim.translate_args(["list", "--json"]) == ["list", "--json"]
    assert shim.translate_args(["current"]) == ["current"]
    assert shim.translate_args(["pick"]) == []

    r = subprocess.run([sys.executable, str(STUDIO_BIN), "--self-test"], capture_output=True, text=True, check=False)
    assert r.returncode == 0
    r2 = subprocess.run([sys.executable, str(SHIM_BIN), "--self-test"], capture_output=True, text=True, check=False)
    assert r2.returncode == 0


def test_theme_studio_hygiene_and_desktop_entry():
    dt = DESKTOP_FILE.read_text(encoding="utf-8")
    assert "Exec=awnix-theme-studio" in dt
    for p in (STUDIO_BIN, SHIM_BIN, DESKTOP_FILE, TOKENS_JSON):
        txt = p.read_text(encoding="utf-8")
        assert "/home/wzns" not in txt
        assert "/run/user/1000" not in txt
        assert "Aether" not in txt


def test_preview_does_not_mutate_desktop_json_and_gargbot_preserved():
    from unittest import mock

    mod = _load("awnix_theme_studio_garg", STUDIO_BIN)
    shim = _load("awnix_theme_shim_garg", SHIM_BIN)
    with tempfile.TemporaryDirectory(prefix="awnix-garg-test-") as td:
        home = Path(td)
        rt = home / "rt"
        cfg_dir = home / ".config" / "awnix"
        cfg_dir.mkdir(parents=True)
        initial_cfg = {
            "schema": 1,
            "brand": "GargBot",
            "tenant": "tnt_garg",
            "theme": "gargbot",
            "top_bar_mode": "single",
        }
        (cfg_dir / "desktop.json").write_text(json.dumps(initial_cfg, indent=2) + "\n", encoding="utf-8")

        # 1. preview_only=True must NOT mutate desktop.json or POST /theme
        with mock.patch.object(mod.urllib.request, "urlopen", side_effect=AssertionError("preview must not POST /theme")):
            res = mod.apply_theme("tokyo-night", home=home, rt_dir=rt, tokens_path=TOKENS_JSON, live_reload=False, async_bg=True, preview_only=True)
            assert res["ok"] is True
            assert res["preview"] is True
        after_preview = json.loads((cfg_dir / "desktop.json").read_text(encoding="utf-8"))
        assert after_preview == initial_cfg

        # 2. Esc cancel via restore_initial_theme preserves "gargbot" without clobbering desktop.json
        reloaded = []
        with mock.patch.object(mod, "_delegate_aither_desktop_reload", side_effect=lambda: (reloaded.append(True), True)[1]):
            rest = mod.restore_initial_theme(
                mod.read_desktop_theme_raw(home=home),
                mod.get_current_theme_id(home=home, tokens_path=TOKENS_JSON),
                home=home,
                rt_dir=rt,
                tokens_path=TOKENS_JSON,
                live_reload=True,
                async_bg=False,
            )
        assert rest["preserved"] is True
        assert reloaded == [True]
        assert json.loads((cfg_dir / "desktop.json").read_text(encoding="utf-8"))["theme"] == "gargbot"

        # 3. awnix-theme ensure preserves "gargbot" and delegates to aither-desktop reload
        shim_reloaded = []
        rc, lbl = shim.handle_ensure(mod, home=home, reload_fn=lambda: shim_reloaded.append(True))
        assert rc == 0
        assert lbl == "gargbot"
        assert shim_reloaded == [True]
        assert json.loads((cfg_dir / "desktop.json").read_text(encoding="utf-8"))["theme"] == "gargbot"


def test_theme_studio_gtk4_close_and_layershell_invariants():
    """Prevent GTK4 regressions that make Theme Studio impossible to click or close."""
    mod = _load("awnix_theme_studio_ui_guards", STUDIO_BIN)
    assert mod.should_backdrop_dismiss(10.0, 10.0, (100.0, 100.0, 760.0, 520.0)) is True
    assert mod.should_backdrop_dismiss(250.0, 250.0, (100.0, 100.0, 760.0, 520.0)) is False
    assert mod.should_backdrop_dismiss(10.0, 10.0, None) is False
    assert mod.should_backdrop_dismiss(10.0, 10.0, (0.0, 0.0, 0.0, 0.0)) is False

    src = STUDIO_BIN.read_text(encoding="utf-8")
    # 1. Must preload libgtk4-layer-shell before importing gi so LayerShell.is_supported() is True
    preload_idx = src.find('ctypes.CDLL(_lib, mode=ctypes.RTLD_GLOBAL)')
    gi_idx = src.find("import gi")
    assert preload_idx != -1 and gi_idx != -1 and preload_idx < gi_idx
    assert "libgtk4-layer-shell.so.0" in src

    # 2. Must NEVER claim click sequences on the card container (cancels x_btn/Cancel/Apply/tiles)
    assert "EventSequenceState.CLAIMED" not in src
    assert "card_click" not in src
    assert "should_backdrop_dismiss(" in src
    assert "Gtk.PropagationPhase.CAPTURE" in src
    assert 'win.connect("close-request"' in src
    assert "_finish_close()" in src


def test_all_layershell_overlays_preload_library_and_avoid_card_claim():
    """Every Gtk4LayerShell overlay in desktop/linux/ must preload libgtk4-layer-shell and never claim parent card clicks."""
    for p in sorted(LINUX_DIR.iterdir()):
        if not p.is_file() or p.suffix in {".json", ".md", ".css", ".conf", ".service", ".timer", ".desktop", ".png"}:
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        if "Gtk4LayerShell" not in txt:
            continue
        assert "libgtk4-layer-shell" in txt, f"{p.name} uses Gtk4LayerShell without ctypes preload"
        assert "EventSequenceState.CLAIMED" not in txt, f"{p.name} uses EventSequenceState.CLAIMED (breaks child GTK4 buttons)"


