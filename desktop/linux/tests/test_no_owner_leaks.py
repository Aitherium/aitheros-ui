"""Static + behavioral regression tests verifying zero hardcoded owner leaks and cross-OS portability (AUI-04 & AUI-05)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
LINUX_DIR = REPO_ROOT / "desktop" / "linux"
WINDOWS_DIR = REPO_ROOT / "desktop" / "windows"
AWKIT_DIR = REPO_ROOT / "packages" / "awkit-shell"
DESK_ELEC = REPO_ROOT / "apps" / "desk" / "electron"

OWNER_IP_RE = re.compile(r"\b(?:100\.64\.0\.[1-9]|192\.168\.(?:0\.33|1\.112|1\.121))\b")
OWNER_MAC_RE = re.compile(
    r"\b(?:A0:AD:9F:87:32:E9|9C:BF:0D:02:47:D[DE]|DC:4A:3E:4F:11:9A|70:85:C2:AA:BB:CC)\b",
    re.IGNORECASE,
)
OWNER_HOST_RE = re.compile(
    r"\b(?:spark\.local|dgx-spark|awnix0|desktop-wsl|optiplex|DESKTOP-EG38V5F|garg-jason)\b",
    re.IGNORECASE,
)
OWNER_USER_TENANT_RE = re.compile(
    r"\b(?:wzns|garg0|tnt_garg|gargbot|garg\.aitherium\.com|garg-api\.aitherium\.com|David)\b",
    re.IGNORECASE,
)
HARDCODED_PATH_RE = re.compile(
    r"(?:(?:[CDE]:\\+|/(?:var/)?mnt/[cde]/)AitherOS-Fresh|D:\\+aitheros-ui|/var/mnt/d/aitheros-ui|[CD]:\\+AitherOS-Data|aither_secret\.py)",
    re.IGNORECASE,
)


def _load_mod(name: str, path: Path):
    if str(LINUX_DIR) not in sys.path:
        sys.path.insert(0, str(LINUX_DIR))
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def test_production_trees_free_of_owner_ips_macs_hosts_and_drive_paths():
    targets = []
    scan_roots = (
        LINUX_DIR,
        WINDOWS_DIR,
        REPO_ROOT / "packages",
        DESK_ELEC,
        REPO_ROOT / "apps" / "desk" / "vendor",
    )
    binary_exts = {".png", ".jpg", ".jpeg", ".svg", ".ico", ".icns", ".woff", ".woff2", ".ttf", ".pyc", ".so", ".bin", ".exe", ".dll"}
    for base in scan_roots:
        if not base.exists():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file():
                continue
            if "tests" in p.parts or "__pycache__" in p.parts:
                continue
            if ".test." in p.name or p.name.startswith("test_"):
                continue
            if p.suffix.lower() in binary_exts:
                continue
            targets.append(p)

    violations = []
    for p in targets:
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        rel = p.relative_to(REPO_ROOT).as_posix()
        for label, rx in (
            ("owner_ip", OWNER_IP_RE),
            ("owner_mac", OWNER_MAC_RE),
            ("owner_host", OWNER_HOST_RE),
            ("owner_user_or_tenant", OWNER_USER_TENANT_RE),
            ("hardcoded_path", HARDCODED_PATH_RE),
        ):
            m = rx.search(text)
            if m:
                violations.append(f"{rel}: matched {label} ({m.group(0)!r})")
    assert not violations, "Owner leaks / hardcoded paths found:\n" + "\n".join(violations)


def test_awnix_mesh_config_defaults_standalone_and_loads_user_mesh_json(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    for k in ("AITHER_STRATA_URL", "AITHER_STRATA_PEERS", "AWVISION_URL", "AITHER_MESH_PEERS"):
        monkeypatch.delenv(k, raising=False)

    mc = _load_mod("awnix_mesh_config_test_mod", LINUX_DIR / "awnix_mesh_config.py")
    assert mc.get_mesh_env_or_peer(["AITHER_STRATA_URL"], service="strata", home=tmp_path) == []
    assert mc.load_tenant_profiles(home=tmp_path) == {}
    assert "dgx-spark" not in mc.DEFAULT_MESH_TARGETS
    assert "awnix0" not in mc.DEFAULT_MESH_TARGETS

    # Configured ~/.aither/mesh.json is picked up cleanly
    aither_dir = tmp_path / ".aither"
    aither_dir.mkdir(parents=True)
    (aither_dir / "mesh.json").write_text(
        json.dumps({
            "endpoints": {"strata": "https://198.51.100.20:8136"},
            "peers": [{"id": "gpu-box", "role": "vision", "url": "http://198.51.100.21:8124/v1/chat/completions"}],
        }),
        encoding="utf-8",
    )
    assert mc.get_mesh_env_or_peer(["AITHER_STRATA_URL"], service="strata", home=tmp_path) == ["https://198.51.100.20:8136"]
    assert mc.get_mesh_env_or_peer(["AWVISION_URL"], role="vision", home=tmp_path) == ["http://198.51.100.21:8124/v1/chat/completions"]
    assert "gpu-box" in mc.get_mesh_targets(home=tmp_path)


def test_linux_daemons_default_standalone_without_owner_peers(tmp_path: Path, monkeypatch):
    import socket as _socket

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("AITHER_NODE_ID", raising=False)
    monkeypatch.setattr(_socket, "gethostname", lambda: "test-workstation")
    for k in (
        "AWNIX_5090_HOST",
        "AWNIX_SPARK_HOST",
        "AWNIX_5090_LLM_URL",
        "AWNIX_SPARK_LLM_URL",
        "AWVISION_URL",
        "AWVISION_FALLBACK_URLS",
    ):
        monkeypatch.delenv(k, raising=False)

    # 1. voice_room/a2a_mesh.py defaults to local_5070 only (no desktop-wsl or dgx-spark)
    a2a = _load_mod("a2a_mesh_leak_test_mod", LINUX_DIR / "voice_room" / "a2a_mesh.py")
    eps = a2a.default_mesh_endpoints()
    assert list(eps.keys()) == ["local_5070"]
    card = a2a.build_agent_card()
    assert card["aither"]["node_id"] != "awnix0"
    assert set(card["aither"]["mesh_nodes"].keys()) == {"local_5070"}

    # 2. awnix_mesh_controller.py defaults primary_peers to []
    ctrl = _load_mod("mesh_ctrl_leak_test_mod", LINUX_DIR / "awnix_mesh_controller.py")
    assert ctrl.DEFAULT_POLICY["primary_peers"] == []

    # 3. awnix-power defaults fleet_wol_hosts to []
    pwr = _load_mod("power_leak_test_mod", LINUX_DIR / "awnix-power")
    assert pwr.DEFAULT_CONFIG["fleet_wol_hosts"] == []

    # 4. aither-tui seeds empty fleet_nodes.json
    tui = _load_mod("tui_leak_test_mod", LINUX_DIR / "aither-tui")
    fn = tui.ensure_fleet_nodes_config(tmp_path)
    assert json.loads(fn.read_text(encoding="utf-8")) == {"nodes": []}


def test_windows_ps1_scripts_use_dynamic_repo_dir():
    checkin = (WINDOWS_DIR / "aither-windows-fleet-checkin.ps1").read_text(encoding="utf-8")
    install = (WINDOWS_DIR / "install-windows-fleet-checkin.ps1").read_text(encoding="utf-8")
    assert "D:\\aitheros-ui" not in checkin
    assert "$PSScriptRoot" in checkin
    assert "AITHEROS_UI_DIR" in checkin
    assert "-RepoDir" in install
