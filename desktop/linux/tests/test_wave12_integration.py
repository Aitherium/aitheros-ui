"""Black-box cross-milestone integration acceptance tests for AitherOS / awnix Wave 1 & Wave 2 (M1-M4)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
AITH_UI_ROOT = LINUX_DIR.parent.parent
DESK_ROOT = Path("/var/mnt/d/desk")
AITH_FRESH_ROOT = Path("/var/mnt/c/AitherOS-Fresh")

FORBIDDEN_BRAND_PREFIX = "Ae" + "ther"
FORBIDDEN_BRANDS = (
    FORBIDDEN_BRAND_PREFIX,
    FORBIDDEN_BRAND_PREFIX + "OS",
    FORBIDDEN_BRAND_PREFIX + "Zero",
)
FORBIDDEN_PATHS = (
    "/home/" + "wzns/",
    "/var/home/" + "wzns/",
    "/run/user/" + "1000/",
)

WAVE12_EXECUTABLES = (
    "awnix-control-center",
    "awnix-theme-studio",
    "awnix-theme",
    "aither-desktop",
    "awnix-bars-sync",
    "awnix-window-strip",
    "awnix-keyhud",
    "awnix-appify",
    "awnix-capture",
    "awnix-screenshot",
    "awnix-record",
    "awnix-voice",
    "awnix-palette",
    "awnix-clipboard",
    "awnix-install",
    "awnix-manual",
    "awnix-doctor",
)

WAVE12_M1_M3_ENTRYPOINTS = (
    "awnix-control-center",
    "awnix-theme-studio",
    "awnix-keyhud",
    "awnix-appify",
    "awnix-capture",
    "awnix-install",
    "awnix-manual",
    "awnix-doctor",
)

BINARY_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".ico", ".pyc", ".pyo", ".bin", ".gif"}


def _load_module(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def _strip_jsonc_comments(text: str) -> str:
    """Strip // line comments and /* */ block comments outside JSON strings."""
    out: List[str] = []
    i = 0
    n = len(text)
    in_str = False
    escape = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _iter_repo_modified_or_created_linux_files() -> List[Path]:
    """Collect modified/untracked files under desktop/linux via git status, falling back to Wave 1/2 set."""
    res = subprocess.run(
        ["git", "-C", str(AITH_UI_ROOT), "status", "--porcelain", "--", "desktop/linux"],
        capture_output=True,
        text=True,
        check=False,
    )
    paths: List[Path] = []
    if res.returncode == 0 and res.stdout.strip():
        for line in res.stdout.splitlines():
            if len(line) < 4:
                continue
            rel = line[3:].strip()
            if " -> " in rel:
                rel = rel.split(" -> ", 1)[1].strip()
            p = AITH_UI_ROOT / rel
            if p.is_file():
                paths.append(p)
            elif p.is_dir():
                for child in sorted(p.rglob("*")):
                    if child.is_file() and "__pycache__" not in child.parts and ".pytest_cache" not in child.parts:
                        paths.append(child)
    if paths:
        return sorted(set(paths))
    fallback: List[Path] = []
    for name in WAVE12_EXECUTABLES:
        p = LINUX_DIR / name
        if p.is_file():
            fallback.append(p)
    for pat in ("*.desktop", "*.service", "waybar*.jsonc", "waybar*.css", "awnix-user.conf"):
        fallback.extend(sorted(LINUX_DIR.glob(pat)))
    for sub in ("hypr-conf.d", "environment.d", "tokens"):
        d = LINUX_DIR / sub
        if d.is_dir():
            fallback.extend(sorted(p for p in d.rglob("*") if p.is_file()))
    return sorted(set(fallback))


# ── 1. Brand, Portability & Line-Ending Hygiene ────────────────────────────────


def test_brand_hygiene_across_desktop_linux():
    """Zero misspelled brand strings across modified/created and non-test desktop/linux files."""
    checked = 0
    for p in sorted(LINUX_DIR.rglob("*")):
        if not p.is_file():
            continue
        if any(part in ("__pycache__", ".pytest_cache", "tests") for part in p.parts):
            continue
        if p.suffix.lower() in BINARY_SUFFIXES:
            continue
        txt = p.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(txt.splitlines(), start=1):
            # Intentional unit-test fixtures for brand normalization in dictate / fairy-voice
            if p.name == "awnix-dictate" and "parse_dictation(" in line and "Ausil Nitrous" in line:
                continue
            if p.name == "awnix-fairy-voice" and "_normalize_aither_brand(" in line:
                continue
            for bad in FORBIDDEN_BRANDS:
                assert bad not in line, f"Misspelled brand {bad!r} in {p.relative_to(LINUX_DIR)}:{lineno}"
        checked += 1
    assert checked >= 30

    for p in _iter_repo_modified_or_created_linux_files():
        if p.suffix.lower() in BINARY_SUFFIXES or p.parent.name == "tests":
            continue
        txt = p.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(txt.splitlines(), start=1):
            if p.name == "awnix-dictate" and "parse_dictation(" in line and "Ausil Nitrous" in line:
                continue
            if p.name == "awnix-fairy-voice" and "_normalize_aither_brand(" in line:
                continue
            for bad in FORBIDDEN_BRANDS:
                assert bad not in line, f"Misspelled brand {bad!r} in modified/created file {p}:{lineno}"


def test_portability_no_hardcoded_user_home_or_uid_in_wave12_launchers_and_units():
    """Zero hardcoded user home or uid-1000 paths across Wave 1-2 tools, launchers, units, and configs."""
    targets: List[Path] = []
    for name in WAVE12_EXECUTABLES:
        p = LINUX_DIR / name
        assert p.is_file(), f"Missing Wave 1/2 deliverable: {p}"
        targets.append(p)
    targets.append(LINUX_DIR / "awnix-user.conf")
    targets.extend(sorted(LINUX_DIR.glob("*.desktop")))
    targets.extend(sorted(LINUX_DIR.glob("*.service")))
    targets.extend(sorted((LINUX_DIR / "hypr-conf.d").glob("*.conf")))
    targets.extend(sorted((LINUX_DIR / "environment.d").glob("*.conf")))
    targets.extend(sorted(LINUX_DIR.glob("waybar*.jsonc")))
    targets.extend(sorted(LINUX_DIR.glob("waybar*.css")))

    for p in sorted(set(targets)):
        txt = p.read_text(encoding="utf-8")
        for bad in FORBIDDEN_PATHS:
            assert bad not in txt, f"Hardcoded path {bad!r} found in {p.relative_to(LINUX_DIR)}"


def test_lf_only_line_endings_on_all_new_and_modified_files():
    """All new/modified desktop/linux text files use LF-only line endings (no CRLF)."""
    files = _iter_repo_modified_or_created_linux_files()
    assert files, "Expected Wave 1/2 modified or created files under desktop/linux"
    for p in files:
        if p.suffix.lower() in BINARY_SUFFIXES:
            continue
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF line ending found in {p.relative_to(LINUX_DIR)}"


# ── 2. Cross-Component Contracts ───────────────────────────────────────────────


def test_palette_quick_controls_cover_valid_m1_m3_entrypoints():
    """awnix-palette QUICK_CONTROLS & catalog reference valid existing M1/M2/M3 entrypoints."""
    pal = _load_module("awnix_palette_wave12", LINUX_DIR / "awnix-palette")
    q_by_cmd: Dict[str, Dict[str, Any]] = {}
    for entry in pal.QUICK_CONTROLS:
        assert entry.get("id") and entry.get("title") and entry.get("cmd")
        tokens = shlex.split(entry["cmd"])
        assert tokens, f"Empty cmd in {entry}"
        exe_name = Path(tokens[0]).name
        q_by_cmd[exe_name] = entry

    for ep in WAVE12_M1_M3_ENTRYPOINTS:
        assert ep in q_by_cmd, f"QUICK_CONTROLS missing M1-M3 entrypoint {ep}"
        ep_path = LINUX_DIR / ep
        assert ep_path.is_file(), f"Referenced entrypoint missing on disk: {ep_path}"
        first_line = ep_path.read_text(encoding="utf-8", errors="ignore").splitlines()[0]
        assert first_line.startswith("#!"), f"Entrypoint missing shebang: {ep_path}"

    # Verify build_catalog merges QUICK_CONTROLS and local .desktop files cleanly
    with tempfile.TemporaryDirectory(prefix="awnix-pal-cat-") as td:
        catalog = pal.build_catalog(
            bindings_path=Path(td) / "no-bindings.toml",
            app_dirs=[LINUX_DIR],
            rolodex_cfg_dir=Path(td),
        )
        cmds = " ".join(str(it.get("cmd") or "") for it in catalog)
        for ep in WAVE12_M1_M3_ENTRYPOINTS:
            assert ep in cmds, f"Catalog missing {ep}"


def test_waybar_configs_parse_jsonc_and_wire_control_center_theme_and_zen():
    """waybar.jsonc and waybar-unified.jsonc parse as JSON/JSONC and wire Control Center, Theme Studio & Zen/Minimal."""
    dual_raw = (LINUX_DIR / "waybar.jsonc").read_text(encoding="utf-8")
    uni_raw = (LINUX_DIR / "waybar-unified.jsonc").read_text(encoding="utf-8")

    dual = json.loads(_strip_jsonc_comments(dual_raw))
    uni = json.loads(_strip_jsonc_comments(uni_raw))

    assert dual["height"] == 30
    assert uni["height"] == 32

    expected_tabs = {
        "network": "--tab wifi",
        "bluetooth": "--tab bluetooth",
        "pulseaudio": "--tab audio",
        "battery": "--tab display",
    }
    for name, cfg in (("waybar.jsonc", dual), ("waybar-unified.jsonc", uni)):
        for module, tab_flag in expected_tabs.items():
            click = str(cfg[module]["on-click"])
            assert "awnix-control-center" in click and tab_flag in click, (
                f"{name} {module} missing {tab_flag}: {click}"
            )
        theme_click = str(cfg["custom/theme"]["on-click"])
        assert "awnix-theme-studio" in theme_click, f"{name} custom/theme missing awnix-theme-studio"
        layout_exec = str(cfg["custom/layout"]["exec"])
        assert "'minimal'" in layout_exec and "'zen'" in layout_exec, (
            f"{name} custom/layout must recognize both 'minimal' and 'zen'"
        )


def test_hypr_wave12_dropin_and_awnix_user_conf_contracts():
    """60-awnix-wave12.conf unbinds/binds cleanly; awnix-user.conf sources conf.d/*.conf without collisions or static addreserved."""
    dropin = (LINUX_DIR / "hypr-conf.d" / "60-awnix-wave12.conf").read_text(encoding="utf-8")
    user_conf = (LINUX_DIR / "awnix-user.conf").read_text(encoding="utf-8")

    # Required vendor/legacy unbinds in 60-awnix-wave12.conf
    for unbind_pat in (
        r"^unbind\s*=\s*SUPER,\s*K\b",
        r"^unbind\s*=\s*SUPER,\s*slash\b",
        r"^unbind\s*=\s*,\s*Print\b",
        r"^unbind\s*=\s*SUPER\s+SHIFT,\s*S\b",
    ):
        assert re.search(unbind_pat, dropin, re.MULTILINE), f"Missing unbind matching {unbind_pat}"

    # Required Wave 1 & Wave 2 binds in 60-awnix-wave12.conf
    for bind_pat in (
        r"^bind\s*=\s*SUPER\s+CTRL,\s*C,.*awnix-control-center",
        r"^bind\s*=\s*SUPER\s+CTRL,\s*T,.*awnix-theme-studio",
        r"^bind\s*=\s*SUPER,\s*K,.*awnix-keyhud",
        r"^bind\s*=\s*SUPER,\s*slash,.*awnix-keyhud",
        r"^bind\s*=\s*,\s*Print,.*awnix-capture",
        r"^bind\s*=\s*SUPER\s+SHIFT,\s*S,.*awnix-capture",
        r"^bind\s*=\s*SUPER\s+SHIFT,\s*H,.*awnix-manual",
        r"^bind\s*=\s*SUPER\s+ALT,\s*W,.*awnix-appify",
    ):
        assert re.search(bind_pat, dropin, re.MULTILINE), f"Missing bind matching {bind_pat}"

    # awnix-user.conf contracts
    assert re.search(r"^source\s*=\s*~/\.config/hypr/conf\.d/\*\.conf\b", user_conf, re.MULTILINE), (
        "awnix-user.conf must source ~/.config/hypr/conf.d/*.conf"
    )
    assert re.search(r"^layerrule\s*=\s*noanim,\s*awnix-magnify-loupe\b", user_conf, re.MULTILINE), (
        "awnix-user.conf must preserve layerrule = noanim, awnix-magnify-loupe"
    )

    super_shift_a_binds = re.findall(r"^bind\s*=\s*SUPER\s+SHIFT,\s*A,.*$", user_conf, re.MULTILINE)
    assert len(super_shift_a_binds) == 1, f"Expected single SUPER SHIFT, A bind, found: {super_shift_a_binds}"
    assert "aither-desktop toggle-layout" in super_shift_a_binds[0]

    # Zero active static addreserved lines (comments ignored)
    active_addreserved = [
        ln for ln in user_conf.splitlines()
        if not ln.lstrip().startswith("#") and "addreserved" in ln
    ]
    assert not active_addreserved, f"Found unexpected active static addreserved in awnix-user.conf: {active_addreserved}"

    # Cursor no_warps = true enforced in awnix-user.conf and never overridden in hypr-conf.d/*.conf
    assert re.search(r"cursor\s*\{[^}]*no_warps\s*=\s*true", user_conf, re.DOTALL), (
        "awnix-user.conf must enforce cursor { no_warps = true }"
    )
    for conf_file in sorted((LINUX_DIR / "hypr-conf.d").glob("*.conf")):
        c_txt = conf_file.read_text(encoding="utf-8")
        assert not re.search(r"^\s*cursor\b", c_txt, re.MULTILINE), (
            f"{conf_file.name} must not define a cursor override"
        )


def test_theme_studio_to_aither_desktop_and_desk_encasing_shell_schema_compatibility():
    """awnix-theme-studio -> aither-desktop -> D:\\desk encasing-shell.cjs theme schema compatibility."""
    studio = _load_module("awnix_theme_studio_int", LINUX_DIR / "awnix-theme-studio")
    ad = _load_module("aither_desktop_int", LINUX_DIR / "aither-desktop")
    tokens_path = LINUX_DIR / "tokens" / "themes_12.json"

    with tempfile.TemporaryDirectory(prefix="awnix-theme-schema-") as td:
        home = Path(td)
        rt = home / "rt"
        cfg_dir = home / ".config" / "awnix"
        wb_dir = home / ".config" / "waybar"
        th_dir = cfg_dir / "theme"
        cfg_dir.mkdir(parents=True)

        # 1. aither-desktop preserves gargbot string theme + unknown tenant keys
        (cfg_dir / "desktop.json").write_text(json.dumps({
            "schema": 1,
            "brand": "GargBot",
            "tenant": "tnt_garg",
            "theme": "gargbot",
            "top_bar_mode": "single",
            "left_rail_pinned": True,
            "left_rail_mode": "push",
            "left_rail_width": 248,
            "custom_tenant_flag": {"keep": True},
            "modules": {"left_rail": True, "bottom_dock": False},
        }), encoding="utf-8")

        ad.apply_layout_command("zen", cfg_path=cfg_dir / "desktop.json", waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, live=False)
        zen_cfg = json.loads((cfg_dir / "desktop.json").read_text(encoding="utf-8"))
        assert zen_cfg["theme"] == "gargbot"
        assert zen_cfg["brand"] == "GargBot"
        assert zen_cfg["custom_tenant_flag"] == {"keep": True}

        ad.apply_layout_command("command", cfg_path=cfg_dir / "desktop.json", waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, live=False)
        cmd_cfg = json.loads((cfg_dir / "desktop.json").read_text(encoding="utf-8"))
        assert cmd_cfg["theme"] == "gargbot"
        assert cmd_cfg["brand"] == "GargBot"

        # 2. awnix-theme-studio emits darkglass-live.json and preserves non-theme keys
        studio.warm_wallpaper_cache(cache_dir=home / ".cache" / "awnix" / "wallpapers", tokens_path=tokens_path)
        for tid in ("aitherium-obsidian", "tokyo-night", "daylight"):
            res = studio.apply_theme(
                tid,
                home=home,
                rt_dir=rt,
                tokens_path=tokens_path,
                live_reload=False,
                async_bg=False,
            )
            assert res["ok"] is True
            live_path = th_dir / "darkglass-live.json"
            live_payload = json.loads(live_path.read_text(encoding="utf-8"))
            assert live_payload["source"] == "awnix-theme-studio"
            assert live_payload["id"] == tid

            after_cfg = json.loads((cfg_dir / "desktop.json").read_text(encoding="utf-8"))
            assert after_cfg["brand"] == "GargBot"
            assert after_cfg["tenant"] == "tnt_garg"
            assert after_cfg["custom_tenant_flag"] == {"keep": True}

            # 3. Validate directly against D:\desk electron/encasing-shell.cjs normalizeThemePayload
            encasing_cjs = DESK_ROOT / "electron" / "encasing-shell.cjs"
            node_bin = shutil.which("node")
            if encasing_cjs.is_file() and node_bin:
                js = (
                    "const fs = require('fs');"
                    f"const {{ normalizeThemePayload, toAwnixLiveTheme }} = require({json.dumps(str(encasing_cjs))});"
                    f"const raw = JSON.parse(fs.readFileSync({json.dumps(str(live_path))}, 'utf8'));"
                    "const norm = normalizeThemePayload(raw);"
                    "const back = toAwnixLiveTheme(norm, { source: 'desk', updatedAt: 1796650000 });"
                    "process.stdout.write(JSON.stringify({ norm, back }));"
                )
                proc = subprocess.run([node_bin, "-e", js], capture_output=True, text=True, check=True)
                parsed = json.loads(proc.stdout)
                norm = parsed["norm"]
                back = parsed["back"]
                assert norm["id"] == tid
                assert norm["accent"].lower() == live_payload["accent"].lower()
                assert norm["accent_primary"].lower() == live_payload["accent"].lower()
                assert norm["accent_alt"].lower() == live_payload["accent_alt"].lower()
                assert norm["accent_secondary"].lower() == live_payload["accent_alt"].lower()
                assert norm["bg_deep"].lower() == live_payload["bg_deep"].lower()
                assert norm["bg_base"].lower() == live_payload["bg_base"].lower()
                assert norm["bg_surface"].lower() == live_payload["bg_surface"].lower()
                assert norm["fg"].lower() == live_payload["fg"].lower()
                assert norm["is_light"] is live_payload["is_light"]
                assert back["source"] == "desk"
                assert back["accent"].lower() == live_payload["accent"].lower()


def test_ring_converger_compute_bin_manifest_against_real_desktop_linux_tree():
    """ring_converger.compute_bin_manifest excludes configs/units/subdirs on real desktop/linux and routes via extra_targets."""
    rings_yaml = AITH_FRESH_ROOT / "AitherOS" / "config" / "rings.yaml"
    converger_py = AITH_FRESH_ROOT / "AitherOS" / "lib" / "fleet" / "ring_converger.py"
    if not (rings_yaml.is_file() and converger_py.is_file()):
        pytest.skip("C:\\AitherOS-Fresh not available")

    rc = _load_module("ring_converger_wave12", converger_py)
    devices = rc.load_device_rings(rings_yaml)
    awnix0 = devices["awnix0"]

    # Real compute_bin_manifest on /var/mnt/d/aitheros-ui/desktop/linux
    bin_manifest = rc.compute_bin_manifest(
        LINUX_DIR,
        exclude_dirs=awnix0.bin_exclude_dirs or rc.DEFAULT_BIN_EXCLUDE_DIRS,
        exclude_globs=awnix0.bin_exclude_globs or rc.DEFAULT_BIN_EXCLUDE_GLOBS,
    )

    # All Wave 1/2 executables MUST land in ~/.local/bin manifest as executable
    for exe in WAVE12_EXECUTABLES:
        assert exe in bin_manifest, f"{exe} missing from compute_bin_manifest"
        assert bin_manifest[exe].executable is True, f"{exe} not marked executable"

    # Config subdirs, tests, units, .desktop, waybar*, and awnix-user.conf MUST NOT land in ~/.local/bin
    for rel in bin_manifest:
        assert not rel.startswith("hypr-conf.d/"), f"hypr-conf.d leaked into bin_manifest: {rel}"
        assert not rel.startswith("environment.d/"), f"environment.d leaked into bin_manifest: {rel}"
        assert not rel.startswith("tokens/"), f"tokens leaked into bin_manifest: {rel}"
        assert not rel.startswith("tests/"), f"tests leaked into bin_manifest: {rel}"
        assert not rel.endswith(".service"), f"systemd unit leaked into bin_manifest: {rel}"
        assert not rel.endswith(".desktop"), f"desktop entry leaked into bin_manifest: {rel}"
        assert not rel.startswith("waybar"), f"waybar file leaked into bin_manifest: {rel}"
        assert rel != "awnix-user.conf", "awnix-user.conf leaked into bin_manifest"

    # Verify rings.yaml extra_targets route all excluded Wave 1/2 config/unit artifacts
    by_name = {et.name: et for et in awnix0.extra_targets}
    expected_targets = {
        "systemd-user-units": ("~/.config/systemd/user", "awnix-control-center.service"),
        "desktop-entries": ("~/.local/share/applications", "awnix-theme-studio.desktop"),
        "waybar-configs": ("~/.config/waybar", "waybar-unified.jsonc"),
        "hypr-user-conf": ("~/.config/hypr", "awnix-user.conf"),
        "hypr-conf-d": ("~/.config/hypr/conf.d", "60-awnix-wave12.conf"),
        "environment-d": ("~/.config/environment.d", "60-awnix.conf"),
        "awnix-tokens": ("~/.config/awnix/tokens", "themes_12.json"),
    }
    for name, (expected_dir, sample_rel) in expected_targets.items():
        assert name in by_name, f"rings.yaml extra_targets missing {name}"
        et = by_name[name]
        assert et.target_dir == expected_dir
        src_root = (LINUX_DIR / et.source_subdir) if et.source_subdir else LINUX_DIR
        et_manifest = rc.compute_file_manifest(
            src_root,
            include_globs=et.include,
            force_executable=et.executable,
        )
        assert sample_rel in et_manifest, f"{name} extra_target manifest missing {sample_rel}"
