#!/usr/bin/env python3
"""awnix_awpack_manager — Pure-stdlib native wrapper over AitherOS `awpack`.

Bridges the signed Ed25519 `awpack` CLI with AitherOS desktop surfaces
(`awnix-awpack-sync`, `awnix_stack_api.py`, `awnix-settings`,
`awnix-control-center`, `awnix-uprize-desktop`, and `awnix-awcode`):

- Discovers `/etc/aither/awpack.yaml` or `~/.config/aither/awpack.yaml`,
  seeding a clean default `aitherium-official` signed repo config if absent.
- Runs `awpack --json repo sync`, `repo list`, `list`, `check`, `upgrade`
  (plan or apply, optional package/kind filter), `hold`, `unhold`, `rollback`.
- Persists an atomic `0o600` cached snapshot at
  `~/.aither/state/awpack-updates.json` so GTK4 & web UIs render instantly
  with zero blocking and zero hidden-CPU subprocesses (mtime-cached read).
- When new signed updates are detected, upserts a single calm, deduplicated
  alert into `~/.aither/state/notifications-center.json` (`0o600`).
- Reports installed vs latest `aw*` stack inventory including `awcode`, and
  supports the 4-tier OS capability ladder (`hearth`, `aitheros`, `uprizeos`,
  `fairies`) so Tier 1 HomeOS stays calm while Tiers 2-4 get full stack controls.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

os.environ.setdefault("MALLOC_ARENA_MAX", "2")

SCHEMA_VERSION = 1
SCRIPT_DIR = Path(__file__).resolve().parent

SYSTEM_AWPACK_CONFIG = Path("/etc/aither/awpack.yaml")
OFFICIAL_REPO_ID = "aitherium-official"
OFFICIAL_REPO_URL = (
    "https://github.com/Aitherium/aitherkvcache/releases/download/awpack-v1/repo-index.json"
)
OFFICIAL_REPO_PUBKEY = (
    "d2649c65671a234c7c8b5d0cc043cfbfb9b3e01ad051b5eecd976e7fc6525c00"
)

AWPACK_NOTIF_ID = "awpack-updates-available"
AWPACK_NOTIF_APP = "Aither Updates"

VALID_KINDS: Tuple[str, ...] = (
    "os-image",
    "kernel",
    "engine",
    "model",
    "service",
    "brick",
    "ui",
    "app",
    "toolpack",
    "skillpack",
    "agent",
    "stack",
    "bundle",
)

HOMEOS_SAFE_KINDS: frozenset[str] = frozenset({"ui", "os-image", "bundle", "service"})

ACTIONABLE_UPDATE_ACTIONS: frozenset[str] = frozenset(
    {"upgrade", "install", "stage", "notify", "manual"}
)

_PKG_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@/-]{0,127}$")
_KIND_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_VERSION_RE = re.compile(r"^[A-Za-z0-9*._+~:-]{1,64}$")

DEFAULT_AWPACK_YAML = (
    "schema_version: 1\n"
    "profile: aitherium-fleet\n"
    "default_channel: stable\n"
    "auto_apply: stage\n"
    "repos:\n"
    f"  - id: {OFFICIAL_REPO_ID}\n"
    f"    url: {OFFICIAL_REPO_URL}\n"
    f'    public_key: "{OFFICIAL_REPO_PUBKEY}"\n'
    "    enabled: true\n"
    "    priority: 100\n"
    "subscriptions:\n"
    "  include:\n"
    '    - "*"\n'
    "  exclude: []\n"
    "  overrides:\n"
    '    "ui:aitheros-ui":\n'
    "      auto_apply: apply\n"
    '    "toolpack:awpatch.live-rules":\n'
    "      auto_apply: apply\n"
    '    "kind:brick":\n'
    "      auto_apply: stage\n"
    '    "kind:toolpack":\n'
    "      auto_apply: stage\n"
    '    "kind:skillpack":\n'
    "      auto_apply: stage\n"
    "holds: {}\n"
)

# Runner signature: (cmd, timeout, env) -> (returncode, stdout, stderr)
CommandRunner = Callable[[List[str], float, Dict[str, str]], Tuple[int, str, str]]

_CACHE_LOCK = threading.Lock()
_SNAPSHOT_MEM_CACHE: Dict[str, Tuple[int, int, Dict[str, Any]]] = {}


def _home_dir(home: Optional[Path] = None) -> Path:
    return (home if home is not None else Path.home()).expanduser()


def _utc_now_iso(ts: Optional[float] = None) -> str:
    val = time.time() if ts is None else float(ts)
    return datetime.fromtimestamp(val, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_os_tier(raw: Optional[str] = None, *, home: Optional[Path] = None) -> str:
    """Normalize an OS shell tier into canonical `hearth|aitheros|uprizeos|fairies`."""
    val = str(raw or "").strip().lower()
    if not val:
        desk_p = _home_dir(home) / ".config" / "awnix" / "desktop.json"
        if desk_p.is_file():
            try:
                doc = json.loads(desk_p.read_text(encoding="utf-8", errors="ignore"))
                if isinstance(doc, dict):
                    val = str(doc.get("ui_shell") or doc.get("os_tier") or "").strip().lower()
            except Exception:
                val = ""
    if val in ("hearth", "home", "homeos", "family", "kids"):
        return "hearth"
    if val in ("uprize", "uprizeos", "enterprise", "business"):
        return "uprizeos"
    if val in ("fairies", "fairy", "cluster", "spatial"):
        return "fairies"
    return "aitheros"


def validate_package_name(name: str) -> Tuple[bool, str]:
    cleaned = str(name or "").strip()
    if not cleaned:
        return False, "Package name is required."
    if not _PKG_NAME_RE.match(cleaned):
        return False, f"Invalid package name: {cleaned!r}"
    return True, cleaned


def validate_package_kind(kind: Optional[str]) -> Tuple[bool, Optional[str]]:
    """Validate package kind dynamically (supports all current & future awpack kinds like app/brick/stack/ui)."""
    if kind is None or not str(kind).strip():
        return True, None
    cleaned = str(kind).strip().lower()
    if not _KIND_RE.match(cleaned):
        return False, f"Invalid package kind: {cleaned!r}"
    return True, cleaned


def _extract_list_payload(data: Any, *keys: str) -> List[Dict[str, Any]]:
    """Tolerate both flat JSON arrays and wrapped object payloads from current/future awpack CLIs."""
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        for k in keys:
            val = data.get(k)
            if isinstance(val, list):
                return [x for x in val if isinstance(x, dict)]
    return []


def awpack_state_path(home: Optional[Path] = None) -> Path:
    return _home_dir(home) / ".aither" / "state" / "awpack-updates.json"


def notification_center_path(home: Optional[Path] = None) -> Path:
    return _home_dir(home) / ".aither" / "state" / "notifications-center.json"


def user_awpack_config_path(home: Optional[Path] = None) -> Path:
    return _home_dir(home) / ".config" / "aither" / "awpack.yaml"


def _atomic_write_text(path: Path, text: str, *, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text.replace("\r\n", "\n"))
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _atomic_write_json(path: Path, payload: Dict[str, Any], *, mode: int = 0o600) -> None:
    _atomic_write_text(path, json.dumps(payload, indent=2, sort_keys=False) + "\n", mode=mode)


def resolve_awpack_bin(
    *,
    home: Optional[Path] = None,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
    env: Optional[Mapping[str, str]] = None,
) -> Optional[str]:
    """Locate the `awpack` CLI executable without hardcoding any user path."""
    eff_env = env if env is not None else os.environ
    override = str(eff_env.get("AWPACK_BIN") or "").strip()
    if override and Path(override).expanduser().is_file():
        return str(Path(override).expanduser())
    h = _home_dir(home)
    local_cand = h / ".local" / "bin" / "awpack"
    if local_cand.is_file() and os.access(local_cand, os.X_OK):
        return str(local_cand)
    found = which_fn("awpack")
    if found and Path(found).is_file():
        return str(found)
    if which_fn is shutil.which:
        for sys_cand in (Path("/usr/local/bin/awpack"), Path("/usr/bin/awpack")):
            if sys_cand.is_file() and os.access(sys_cand, os.X_OK):
                return str(sys_cand)
    return None


def resolve_awpack_config(
    *,
    home: Optional[Path] = None,
    config_path: Optional[Path] = None,
    system_config: Optional[Path] = SYSTEM_AWPACK_CONFIG,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[Path, str, bool]:
    """Return `(path, source, exists)` for the effective `awpack.yaml`."""
    eff_env = env if env is not None else os.environ
    if config_path is not None:
        cp = Path(config_path).expanduser()
        return cp, "explicit", cp.is_file()
    env_cfg = str(eff_env.get("AWPACK_CONFIG") or "").strip()
    if env_cfg:
        cp = Path(env_cfg).expanduser()
        return cp, "env", cp.is_file()
    user_cfg = user_awpack_config_path(home)
    if user_cfg.is_file():
        return user_cfg, "user", True
    if system_config is not None and system_config.is_file():
        return system_config, "system", True
    return user_cfg, "seeded", False


def ensure_awpack_config(
    *,
    home: Optional[Path] = None,
    config_path: Optional[Path] = None,
    system_config: Optional[Path] = SYSTEM_AWPACK_CONFIG,
    env: Optional[Mapping[str, str]] = None,
    writable: bool = False,
) -> Dict[str, Any]:
    """Ensure a valid `awpack.yaml` exists, seeding `~/.config/aither/awpack.yaml` if absent.

    When `writable=True` (for `hold`/`unhold`), if the resolved system config is
    read-only for the current user, copies it to `~/.config/aither/awpack.yaml`
    so user-scoped package pins succeed without root privileges.
    """
    cfg_p, source, exists = resolve_awpack_config(
        home=home,
        config_path=config_path,
        system_config=system_config,
        env=env,
    )
    seeded = False
    if not exists:
        _atomic_write_text(cfg_p, DEFAULT_AWPACK_YAML, mode=0o644)
        seeded = True
        exists = True
    elif writable and source == "system" and not os.access(cfg_p, os.W_OK):
        user_cfg = user_awpack_config_path(home)
        if not user_cfg.is_file():
            try:
                raw_sys = cfg_p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                raw_sys = DEFAULT_AWPACK_YAML
            _atomic_write_text(user_cfg, raw_sys, mode=0o644)
            seeded = True
        cfg_p = user_cfg
        source = "user"
    return {
        "path": str(cfg_p),
        "source": source,
        "exists": exists,
        "seeded": seeded,
    }


def _default_runner(cmd: List[str], timeout: float, env: Dict[str, str]) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", f"executable not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"command timed out after {timeout:.0f}s"
    except Exception as exc:
        return 1, "", str(exc)


def _child_env(home: Optional[Path] = None, extra: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    env = dict(os.environ)
    env["MALLOC_ARENA_MAX"] = "2"
    env.setdefault("PYTHONUNBUFFERED", "1")
    if home is not None:
        env["HOME"] = str(_home_dir(home))
    if extra:
        env.update({str(k): str(v) for k, v in extra.items()})
    return env


def _parse_json_stdout(raw: str) -> Tuple[bool, Any]:
    txt = (raw or "").strip()
    if not txt:
        return False, None
    try:
        return True, json.loads(txt)
    except Exception:
        # Handle occasional leading log lines before JSON object/array
        for ch in ("{", "["):
            idx = txt.find(ch)
            if idx > 0:
                try:
                    return True, json.loads(txt[idx:])
                except Exception:
                    continue
        return False, None


def _run_awpack_json(
    subargs: Sequence[str],
    *,
    home: Optional[Path] = None,
    config_path: Optional[Path] = None,
    state_dir: Optional[Path] = None,
    system_config: Optional[Path] = SYSTEM_AWPACK_CONFIG,
    writable_config: bool = False,
    runner: Optional[CommandRunner] = None,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
    timeout: float = 30.0,
) -> Dict[str, Any]:
    awpack_bin = resolve_awpack_bin(home=home, which_fn=which_fn)
    cfg_info = ensure_awpack_config(
        home=home,
        config_path=config_path,
        system_config=system_config,
        writable=writable_config,
    )
    if not awpack_bin:
        return {
            "ok": False,
            "available": False,
            "awpack_bin": "",
            "config_path": cfg_info["path"],
            "config_source": cfg_info["source"],
            "config_seeded": cfg_info["seeded"],
            "returncode": 127,
            "data": None,
            "error": "awpack CLI is not installed on this device.",
        }

    cmd: List[str] = [awpack_bin, "--config", cfg_info["path"]]
    if state_dir is not None:
        cmd.extend(["--state-dir", str(Path(state_dir).expanduser())])
    cmd.append("--json")
    cmd.extend(str(a) for a in subargs)

    run_fn = runner if runner is not None else _default_runner
    rc, out, err = run_fn(cmd, float(timeout), _child_env(home))
    parsed_ok, data = _parse_json_stdout(out)
    err_msg = (err or "").strip()
    if rc != 0 and not err_msg:
        err_msg = (out or "").strip()[:240] or f"awpack exited with status {rc}"
    return {
        "ok": rc == 0 and (parsed_ok or not (out or "").strip()),
        "available": True,
        "awpack_bin": awpack_bin,
        "config_path": cfg_info["path"],
        "config_source": cfg_info["source"],
        "config_seeded": cfg_info["seeded"],
        "returncode": rc,
        "data": data if parsed_ok else None,
        "raw_stdout": out,
        "error": "" if rc == 0 else err_msg,
    }


def _normalize_update_entry(raw: Dict[str, Any]) -> Dict[str, Any]:
    name = str(raw.get("name") or "").strip()
    kind = str(raw.get("kind") or "brick").strip().lower()
    inst_ver = raw.get("installed_version")
    inst_s = str(inst_ver).strip() if inst_ver is not None and str(inst_ver).strip() else None
    target_ver = str(raw.get("target_version") or raw.get("version") or "").strip()
    action = str(raw.get("action") or "up-to-date").strip().lower()
    held = bool(raw.get("held", False)) or action == "held"
    yanked = bool(raw.get("yanked", False)) or action == "yanked"
    installed_yanked = bool(raw.get("installed_yanked", False))
    delta = f"{inst_s} -> {target_ver}" if inst_s and target_ver else (
        f"Install {target_ver}" if target_ver else ""
    )
    return {
        "name": name,
        "kind": kind,
        "repo_id": str(raw.get("repo_id") or OFFICIAL_REPO_ID),
        "channel": str(raw.get("channel") or "stable"),
        "installed_version": inst_s,
        "target_version": target_ver,
        "version_delta": delta,
        "action": action,
        "auto_apply": str(raw.get("auto_apply") or "stage"),
        "held": held,
        "yanked": yanked,
        "installed_yanked": installed_yanked,
        "security_warning": str(raw.get("security_warning") or ""),
        "summary": str(raw.get("summary") or raw.get("reason") or ""),
        "is_upgrade": bool(inst_s and target_ver and inst_s != target_ver),
        "is_new_install": bool(not inst_s and target_ver),
        "hardware_compatible": bool(raw.get("hardware_compatible", True)),
        "requires_entitlement": bool(raw.get("requires_entitlement", False)),
    }


def _normalize_package_entry(raw: Dict[str, Any]) -> Dict[str, Any]:
    name = str(raw.get("name") or "").strip()
    kind = str(raw.get("kind") or "brick").strip().lower()
    inst_ver = raw.get("installed_version")
    inst_s = str(inst_ver).strip() if inst_ver is not None and str(inst_ver).strip() else None
    latest_ver = str(raw.get("version") or raw.get("target_version") or "").strip()
    staged_ver = raw.get("staged_version")
    staged_s = str(staged_ver).strip() if staged_ver is not None and str(staged_ver).strip() else None
    held = bool(raw.get("held", False))
    return {
        "name": name,
        "kind": kind,
        "version": latest_ver,
        "latest_version": latest_ver,
        "installed_version": inst_s,
        "staged_version": staged_s,
        "channel": str(raw.get("channel") or "stable"),
        "repo_id": str(raw.get("repo_id") or OFFICIAL_REPO_ID),
        "subscribed": bool(raw.get("subscribed", True)),
        "auto_apply": str(raw.get("auto_apply") or "stage"),
        "held": held,
        "yanked": bool(raw.get("yanked", False)),
        "installed_yanked": bool(raw.get("installed_yanked", False)),
        "security_warning": str(raw.get("security_warning") or ""),
        "summary": str(raw.get("summary") or ""),
    }


def detect_awcode_status(
    *,
    home: Optional[Path] = None,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
    packages: Optional[Sequence[Dict[str, Any]]] = None,
    updates: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Detect native `awcode` IDE binary, smart launcher, and `awpack` release state."""
    h = _home_dir(home)
    bin_candidates = [
        h / ".local" / "bin" / "awcode",
        h / ".local" / "opt" / "awcode" / "awcode",
        h / ".local" / "opt" / "awcode" / "bin" / "awcode",
        Path("/usr/local/bin/awcode"),
        Path("/usr/bin/awcode"),
    ]
    binary_path = ""
    for cand in bin_candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            binary_path = str(cand)
            break
    if not binary_path:
        found_bin = which_fn("awcode")
        if found_bin and Path(found_bin).is_file():
            binary_path = str(found_bin)

    launcher_path = ""
    for lcand in (h / ".local" / "bin" / "awnix-awcode", SCRIPT_DIR / "awnix-awcode"):
        if lcand.is_file():
            launcher_path = str(lcand)
            break
    if not launcher_path:
        found_l = which_fn("awnix-awcode")
        if found_l and Path(found_l).is_file():
            launcher_path = str(found_l)

    pkg_row = next(
        (p for p in (packages or ()) if str(p.get("name") or "").strip().lower() == "awcode"),
        None,
    )
    upd_row = next(
        (u for u in (updates or ()) if str(u.get("name") or "").strip().lower() == "awcode"),
        None,
    )

    inst_ver = (
        (pkg_row or {}).get("installed_version")
        or (upd_row or {}).get("installed_version")
        or None
    )
    latest_ver = (
        (upd_row or {}).get("target_version")
        or (pkg_row or {}).get("latest_version")
        or (pkg_row or {}).get("version")
        or ""
    )
    held = bool((pkg_row or {}).get("held") or (upd_row or {}).get("held"))
    installed = bool(binary_path or inst_ver)
    update_available = bool(
        upd_row
        and not held
        and str(upd_row.get("action") or "") in ACTIONABLE_UPDATE_ACTIONS
        and (
            bool(inst_ver and latest_ver and str(inst_ver) != str(latest_ver))
            or (not installed and bool(latest_ver))
        )
    )

    if update_available and installed:
        status = "update_available"
    elif installed:
        status = "installed"
    else:
        status = "not_installed"

    return {
        "name": "awcode",
        "installed": installed,
        "binary_path": binary_path,
        "launcher_installed": bool(launcher_path),
        "launcher_path": launcher_path,
        "installed_version": str(inst_ver) if inst_ver else None,
        "latest_version": str(latest_ver) if latest_ver else "",
        "update_available": update_available,
        "held": held,
        "repo_id": str((pkg_row or upd_row or {}).get("repo_id") or OFFICIAL_REPO_ID),
        "release_repo": "Aitherium/awcode",
        "status": status,
    }


def _scan_local_aw_bins(home: Optional[Path] = None) -> List[str]:
    lbin = _home_dir(home) / ".local" / "bin"
    if not lbin.is_dir():
        return []
    found: List[str] = []
    try:
        for entry in sorted(lbin.iterdir()):
            name = entry.name
            if not name.startswith("aw") or name.startswith("awnix") or name.endswith(".py"):
                continue
            if entry.is_file():
                found.append(name)
    except OSError:
        return []
    return found[:80]


def _updates_fingerprint(updates: Sequence[Dict[str, Any]]) -> str:
    if not updates:
        return ""
    tokens = sorted(
        f"{u.get('name', '')}@{u.get('target_version', '')}:{u.get('action', '')}"
        for u in updates
        if isinstance(u, dict) and u.get("name")
    )
    if not tokens:
        return ""
    return hashlib.sha256("|".join(tokens).encode("utf-8")).hexdigest()[:16]


def _default_snapshot(
    *,
    home: Optional[Path] = None,
    system_config: Optional[Path] = SYSTEM_AWPACK_CONFIG,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
) -> Dict[str, Any]:
    awpack_bin = resolve_awpack_bin(home=home, which_fn=which_fn)
    cfg_p, cfg_src, _ = resolve_awpack_config(home=home, system_config=system_config)
    return {
        "schema_version": SCHEMA_VERSION,
        "updated_at": 0.0,
        "updated_at_iso": "",
        "synced_at": 0.0,
        "synced_at_iso": "",
        "awpack_available": bool(awpack_bin),
        "awpack_bin": awpack_bin or "",
        "config_path": str(cfg_p),
        "config_source": cfg_src,
        "repos": [],
        "repo_signed_verified": False,
        "verified_repo_count": 0,
        "total_packages": 0,
        "installed_count": 0,
        "updates_count": 0,
        "upgrades_count": 0,
        "installable_count": 0,
        "held_count": 0,
        "yanked_count": 0,
        "updates": [],
        "packages": [],
        "by_kind": {},
        "holds": {},
        "awcode": detect_awcode_status(home=home, which_fn=which_fn),
        "local_aw_bins": _scan_local_aw_bins(home=home),
        "last_check_ok": False,
        "last_error": "",
        "notified_fingerprint": "",
        "cached": False,
    }


def read_cached_updates(
    *,
    home: Optional[Path] = None,
    system_config: Optional[Path] = SYSTEM_AWPACK_CONFIG,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
) -> Dict[str, Any]:
    """Fast mtime-cached read of `~/.aither/state/awpack-updates.json` (ZERO subprocesses)."""
    path = awpack_state_path(home)
    key = str(path)
    try:
        st = path.stat()
    except OSError:
        with _CACHE_LOCK:
            _SNAPSHOT_MEM_CACHE.pop(key, None)
        return _default_snapshot(home=home, system_config=system_config, which_fn=which_fn)

    with _CACHE_LOCK:
        hit = _SNAPSHOT_MEM_CACHE.get(key)
        if hit is not None and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            return dict(hit[2])

    try:
        raw = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        if not isinstance(raw, dict):
            raise ValueError("snapshot is not a JSON object")
    except Exception:
        return _default_snapshot(home=home, system_config=system_config, which_fn=which_fn)

    base = _default_snapshot(home=home, system_config=system_config, which_fn=which_fn)
    base.update(raw)
    base["cached"] = True
    # Ensure awcode & numeric counts are always well-formed
    if not isinstance(base.get("updates"), list):
        base["updates"] = []
    if not isinstance(base.get("packages"), list):
        base["packages"] = []
    if not isinstance(base.get("repos"), list):
        base["repos"] = []
    if not isinstance(base.get("holds"), dict):
        base["holds"] = {}
    base["updates_count"] = int(base.get("updates_count", len(base["updates"])))
    base["total_packages"] = int(base.get("total_packages", len(base["packages"])))
    if not isinstance(base.get("awcode"), dict):
        base["awcode"] = detect_awcode_status(
            home=home,
            which_fn=which_fn,
            packages=base["packages"],
            updates=base["updates"],
        )

    with _CACHE_LOCK:
        _SNAPSHOT_MEM_CACHE[key] = (st.st_mtime_ns, st.st_size, dict(base))
    return base


def write_cached_updates(snapshot: Dict[str, Any], *, home: Optional[Path] = None) -> Path:
    """Atomically persist `~/.aither/state/awpack-updates.json` with mode `0o600`."""
    path = awpack_state_path(home)
    out = dict(snapshot)
    out["schema_version"] = SCHEMA_VERSION
    out.pop("cached", None)
    _atomic_write_json(path, out, mode=0o600)
    with _CACHE_LOCK:
        _SNAPSHOT_MEM_CACHE.pop(str(path), None)
    return path


def push_updates_notification(
    snapshot: Dict[str, Any],
    *,
    home: Optional[Path] = None,
    prev_fingerprint: str = "",
    force: bool = False,
) -> Dict[str, Any]:
    """Upsert or clear a calm grouped alert in `~/.aither/state/notifications-center.json`.

    Deduplicates by fingerprint so periodic 30-minute timer syncs never spam
    duplicate notifications for unchanged updates. Clears the alert cleanly once
    all updates are applied (`updates_count == 0`).
    """
    updates = [u for u in (snapshot.get("updates") or []) if isinstance(u, dict)]
    yanked_count = int(snapshot.get("yanked_count") or 0)
    fp = _updates_fingerprint(updates)
    nc_path = notification_center_path(home)

    doc: Dict[str, Any] = {
        "schema": 1,
        "dnd": False,
        "unread_count": 0,
        "total_count": 0,
        "items": [],
        "updated_at": round(time.time(), 3),
    }
    if nc_path.is_file():
        try:
            loaded = json.loads(nc_path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(loaded, dict):
                doc.update(loaded)
        except Exception:
            pass

    items: List[Dict[str, Any]] = [
        it for it in (doc.get("items") or []) if isinstance(it, dict)
    ]

    if not updates and yanked_count == 0:
        kept = [it for it in items if str(it.get("id") or "") != AWPACK_NOTIF_ID]
        if len(kept) != len(items) and nc_path.is_file():
            doc["items"] = kept
            doc["total_count"] = len(kept)
            doc["unread_count"] = sum(1 for it in kept if not it.get("read"))
            doc["updated_at"] = round(time.time(), 3)
            _atomic_write_json(nc_path, doc, mode=0o600)
            return {"pushed": False, "cleared": True, "fingerprint": ""}
        return {"pushed": False, "cleared": False, "fingerprint": ""}

    if not force and fp and fp == prev_fingerprint:
        return {"pushed": False, "deduped": True, "fingerprint": fp}

    count = len(updates)
    noun = "update" if count == 1 else "updates"
    if yanked_count > 0:
        title = f"Security rollback advised ({yanked_count}) · {count} signed {noun}"
        urgency = "high"
    else:
        title = f"{count} signed Aither {noun} ready"
        urgency = "normal"

    preview_parts: List[str] = []
    for u in updates[:3]:
        nm = str(u.get("name") or "")
        delta = str(u.get("version_delta") or u.get("target_version") or "")
        preview_parts.append(f"{nm} ({delta})" if delta else nm)
    if count > 3:
        preview_parts.append(f"+{count - 3} more")
    body = (
        ", ".join(preview_parts)
        + " — verified with Ed25519 signatures. Open Settings → Updates to review or apply."
    )

    now_ts = round(time.time(), 3)
    dnd_on = bool(doc.get("dnd", False))
    new_item: Dict[str, Any] = {
        "id": AWPACK_NOTIF_ID,
        "app": AWPACK_NOTIF_APP,
        "category": "updates",
        "title": title,
        "body": body,
        "urgency": urgency,
        "ts": now_ts,
        "read": False,
        "queued_under_dnd": dnd_on,
    }
    kept = [it for it in items if str(it.get("id") or "") != AWPACK_NOTIF_ID]
    kept.insert(0, new_item)
    kept = kept[:60]

    doc["schema"] = 1
    doc["items"] = kept
    doc["total_count"] = len(kept)
    doc["unread_count"] = sum(1 for it in kept if not it.get("read"))
    doc["updated_at"] = now_ts
    _atomic_write_json(nc_path, doc, mode=0o600)
    return {"pushed": True, "fingerprint": fp, "title": title, "body": body}


def sync_repos(
    *,
    repo_id: Optional[str] = None,
    home: Optional[Path] = None,
    config_path: Optional[Path] = None,
    state_dir: Optional[Path] = None,
    system_config: Optional[Path] = SYSTEM_AWPACK_CONFIG,
    runner: Optional[CommandRunner] = None,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
    timeout: float = 45.0,
) -> Dict[str, Any]:
    """Run `awpack --json repo sync` to fetch & Ed25519-verify repository indexes."""
    args = ["repo", "sync"]
    if repo_id:
        ok_n, cleaned = validate_package_name(repo_id)
        if not ok_n:
            return {"ok": False, "error": cleaned, "synced": []}
        args.append(cleaned)
    res = _run_awpack_json(
        args,
        home=home,
        config_path=config_path,
        state_dir=state_dir,
        system_config=system_config,
        runner=runner,
        which_fn=which_fn,
        timeout=timeout,
    )
    synced_list = _extract_list_payload(res.get("data"), "synced", "repos", "results", "items")
    verified_count = sum(1 for r in synced_list if r.get("verified"))
    return {
        "ok": bool(res["ok"]),
        "available": bool(res["available"]),
        "config_path": res["config_path"],
        "config_seeded": bool(res["config_seeded"]),
        "synced": synced_list,
        "verified_count": verified_count,
        "synced_at": round(time.time(), 3) if res["ok"] else 0.0,
        "error": res.get("error", ""),
    }


def list_repos(
    *,
    home: Optional[Path] = None,
    config_path: Optional[Path] = None,
    state_dir: Optional[Path] = None,
    system_config: Optional[Path] = SYSTEM_AWPACK_CONFIG,
    runner: Optional[CommandRunner] = None,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """Run `awpack --json repo list`."""
    res = _run_awpack_json(
        ["repo", "list"],
        home=home,
        config_path=config_path,
        state_dir=state_dir,
        system_config=system_config,
        runner=runner,
        which_fn=which_fn,
        timeout=timeout,
    )
    repos = _extract_list_payload(res.get("data"), "repos", "repositories", "items")
    return {
        "ok": bool(res["ok"]),
        "available": bool(res["available"]),
        "config_path": res["config_path"],
        "repos": repos,
        "error": res.get("error", ""),
    }


def list_packages(
    *,
    kind: Optional[str] = None,
    subscribed_only: bool = False,
    home: Optional[Path] = None,
    config_path: Optional[Path] = None,
    state_dir: Optional[Path] = None,
    system_config: Optional[Path] = SYSTEM_AWPACK_CONFIG,
    runner: Optional[CommandRunner] = None,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
    timeout: float = 20.0,
) -> Dict[str, Any]:
    """Run `awpack --json list` and return normalized signed package inventory."""
    ok_k, clean_kind = validate_package_kind(kind)
    if not ok_k:
        return {"ok": False, "error": str(clean_kind), "packages": []}
    args = ["list"]
    if clean_kind:
        args.extend(["--kind", clean_kind])
    if subscribed_only:
        args.append("--subscribed")
    res = _run_awpack_json(
        args,
        home=home,
        config_path=config_path,
        state_dir=state_dir,
        system_config=system_config,
        runner=runner,
        which_fn=which_fn,
        timeout=timeout,
    )
    raw_list = _extract_list_payload(res.get("data"), "packages", "items", "results")
    pkgs = [_normalize_package_entry(p) for p in raw_list]
    return {
        "ok": bool(res["ok"]),
        "available": bool(res["available"]),
        "config_path": res["config_path"],
        "count": len(pkgs),
        "packages": pkgs,
        "awcode": detect_awcode_status(home=home, which_fn=which_fn, packages=pkgs),
        "error": res.get("error", ""),
    }


def check_updates(
    *,
    sync: bool = False,
    package: Optional[str] = None,
    kind: Optional[str] = None,
    notify: bool = True,
    save_cache: bool = True,
    home: Optional[Path] = None,
    config_path: Optional[Path] = None,
    state_dir: Optional[Path] = None,
    system_config: Optional[Path] = SYSTEM_AWPACK_CONFIG,
    runner: Optional[CommandRunner] = None,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
    timeout: float = 45.0,
) -> Dict[str, Any]:
    """Check signed `awpack` updates, optionally syncing repos, caching snapshot & pushing alert."""
    if package:
        ok_p, clean_pkg = validate_package_name(package)
        if not ok_p:
            return {"ok": False, "error": clean_pkg}
    else:
        clean_pkg = None
    ok_k, clean_kind = validate_package_kind(kind)
    if not ok_k:
        return {"ok": False, "error": str(clean_kind)}

    prev_snap = read_cached_updates(home=home, system_config=system_config, which_fn=which_fn)
    prev_fp = str(prev_snap.get("notified_fingerprint") or "")
    now_ts = round(time.time(), 3)

    sync_res: Optional[Dict[str, Any]] = None
    synced_at = float(prev_snap.get("synced_at") or 0.0)
    sync_err = ""
    if sync:
        sync_res = sync_repos(
            home=home,
            config_path=config_path,
            state_dir=state_dir,
            system_config=system_config,
            runner=runner,
            which_fn=which_fn,
            timeout=timeout,
        )
        if sync_res.get("ok"):
            synced_at = float(sync_res.get("synced_at") or now_ts)
        else:
            sync_err = str(sync_res.get("error") or "")
            if not sync_res.get("available"):
                snap = _default_snapshot(home=home, system_config=system_config, which_fn=which_fn)
                snap["updated_at"] = now_ts
                snap["updated_at_iso"] = _utc_now_iso(now_ts)
                snap["last_check_ok"] = False
                snap["last_error"] = sync_err
                if save_cache and clean_pkg is None and clean_kind is None:
                    write_cached_updates(snap, home=home)
                return {"ok": False, **snap}

    repos_res = list_repos(
        home=home,
        config_path=config_path,
        state_dir=state_dir,
        system_config=system_config,
        runner=runner,
        which_fn=which_fn,
        timeout=min(timeout, 15.0),
    )
    list_res = list_packages(
        kind=clean_kind,
        home=home,
        config_path=config_path,
        state_dir=state_dir,
        system_config=system_config,
        runner=runner,
        which_fn=which_fn,
        timeout=min(timeout, 20.0),
    )

    check_args = ["check"]
    if clean_pkg:
        check_args.extend(["--package", clean_pkg])
    if clean_kind:
        check_args.extend(["--kind", clean_kind])
    chk_res = _run_awpack_json(
        check_args,
        home=home,
        config_path=config_path,
        state_dir=state_dir,
        system_config=system_config,
        runner=runner,
        which_fn=which_fn,
        timeout=timeout,
    )

    raw_plan = _extract_list_payload(chk_res.get("data"), "updates", "plan", "packages", "items", "results")
    normalized_plan = [_normalize_update_entry(it) for it in raw_plan]

    # Enrich plan entries with package summaries when available
    pkg_list = list(list_res.get("packages") or [])
    summary_by_name = {p["name"]: p.get("summary", "") for p in pkg_list if p.get("name")}
    for entry in normalized_plan:
        if not entry.get("summary") and entry["name"] in summary_by_name:
            entry["summary"] = summary_by_name[entry["name"]]

    updates = [
        it
        for it in normalized_plan
        if (not it["held"])
        and (not it["yanked"])
        and it["hardware_compatible"]
        and it["action"] in ACTIONABLE_UPDATE_ACTIONS
    ]
    holds = {
        p["name"]: "*"
        for p in pkg_list
        if p.get("held")
    }
    for it in normalized_plan:
        if it.get("held") and it.get("name"):
            holds[it["name"]] = "*"

    yanked_warnings = [
        it for it in normalized_plan if it.get("installed_yanked") or it.get("security_warning")
    ]
    repos = list(repos_res.get("repos") or [])
    enabled_repos = [r for r in repos if r.get("enabled", True)]
    synced_repos = [r for r in enabled_repos if r.get("synced") or r.get("verified")]
    verified_repo_count = (
        int(sync_res.get("verified_count") or 0)
        if sync_res and sync_res.get("ok")
        else len(synced_repos)
    )
    repo_verified = bool(
        verified_repo_count > 0
        or any(r.get("public_key") and r.get("synced") for r in enabled_repos)
    )

    installed_count = sum(1 for p in pkg_list if p.get("installed_version"))
    upgrades_count = sum(1 for u in updates if u.get("is_upgrade"))
    installable_count = sum(1 for u in updates if u.get("is_new_install"))
    by_kind: Dict[str, int] = {}
    for p in pkg_list:
        kd = str(p.get("kind") or "other").strip().lower() or "other"
        by_kind[kd] = by_kind.get(kd, 0) + 1
    awcode_info = detect_awcode_status(
        home=home,
        which_fn=which_fn,
        packages=pkg_list,
        updates=updates,
    )

    last_error = chk_res.get("error") or sync_err or list_res.get("error") or ""
    check_ok = bool(chk_res.get("ok")) and (sync_res is None or bool(sync_res.get("ok")))
    fp = _updates_fingerprint(updates)

    snapshot: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "updated_at": now_ts,
        "updated_at_iso": _utc_now_iso(now_ts),
        "synced_at": synced_at,
        "synced_at_iso": _utc_now_iso(synced_at) if synced_at > 0 else "",
        "awpack_available": bool(chk_res.get("available")),
        "awpack_bin": str(chk_res.get("awpack_bin") or ""),
        "config_path": str(chk_res.get("config_path") or ""),
        "config_source": str(chk_res.get("config_source") or ""),
        "repos": repos,
        "repo_signed_verified": repo_verified,
        "verified_repo_count": verified_repo_count,
        "total_packages": len(pkg_list) or len(normalized_plan),
        "installed_count": installed_count,
        "updates_count": len(updates),
        "upgrades_count": upgrades_count,
        "installable_count": installable_count,
        "held_count": len(holds),
        "yanked_count": len(yanked_warnings),
        "updates": updates,
        "packages": pkg_list,
        "by_kind": by_kind,
        "holds": holds,
        "awcode": awcode_info,
        "local_aw_bins": _scan_local_aw_bins(home=home),
        "last_check_ok": check_ok,
        "last_error": last_error,
        "notified_fingerprint": prev_fp,
        "cached": False,
    }

    notif_res: Dict[str, Any] = {"pushed": False}
    if notify and clean_pkg is None and clean_kind is None and chk_res.get("ok"):
        notif_res = push_updates_notification(snapshot, home=home, prev_fingerprint=prev_fp)
        if notif_res.get("pushed") or notif_res.get("cleared"):
            snapshot["notified_fingerprint"] = fp

    if save_cache and clean_pkg is None and clean_kind is None:
        write_cached_updates(snapshot, home=home)

    return {
        "ok": check_ok,
        "notification": notif_res,
        "sync": sync_res,
        **snapshot,
    }


def upgrade_packages(
    *,
    packages: Optional[Sequence[str]] = None,
    package: Optional[str] = None,
    kind: Optional[str] = None,
    apply: bool = False,
    execute: bool = True,
    dry_run: Optional[bool] = None,
    continue_on_error: bool = True,
    refresh_cache: bool = True,
    home: Optional[Path] = None,
    config_path: Optional[Path] = None,
    state_dir: Optional[Path] = None,
    system_config: Optional[Path] = SYSTEM_AWPACK_CONFIG,
    runner: Optional[CommandRunner] = None,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
    timeout: float = 120.0,
) -> Dict[str, Any]:
    """Plan (`apply=False`) or execute (`apply=True`) signed `awpack` upgrades."""
    targets: List[str] = []
    if package:
        ok_p, clean_p = validate_package_name(package)
        if not ok_p:
            return {"ok": False, "error": clean_p, "results": []}
        targets.append(clean_p)
    for p in packages or ():
        ok_p, clean_p = validate_package_name(p)
        if not ok_p:
            return {"ok": False, "error": clean_p, "results": []}
        if clean_p not in targets:
            targets.append(clean_p)

    ok_k, clean_kind = validate_package_kind(kind)
    if not ok_k:
        return {"ok": False, "error": str(clean_kind), "results": []}

    eff_dry_run = (not apply) if dry_run is None else bool(dry_run)

    def _run_one(pkg_filter: Optional[str]) -> Dict[str, Any]:
        args = ["upgrade"]
        if pkg_filter:
            args.extend(["--package", pkg_filter])
        if clean_kind:
            args.extend(["--kind", clean_kind])
        if eff_dry_run:
            args.append("--dry-run")
        else:
            args.append("--apply")
            if execute:
                args.append("--execute")
            if continue_on_error:
                args.append("--continue-on-error")
        return _run_awpack_json(
            args,
            home=home,
            config_path=config_path,
            state_dir=state_dir,
            system_config=system_config,
            runner=runner,
            which_fn=which_fn,
            timeout=timeout,
        )

    all_results: List[Dict[str, Any]] = []
    errors: List[str] = []
    available = True
    overall_ok = True

    if targets:
        for t in targets:
            r = _run_one(t)
            available = available and bool(r.get("available"))
            if not r.get("ok"):
                overall_ok = False
                if r.get("error"):
                    errors.append(f"{t}: {r['error']}")
            data = r.get("data")
            if isinstance(data, dict) and isinstance(data.get("results"), list):
                all_results.extend(x for x in data["results"] if isinstance(x, dict))
            elif isinstance(data, list):
                all_results.extend(x for x in data if isinstance(x, dict))
    else:
        r = _run_one(None)
        available = bool(r.get("available"))
        overall_ok = bool(r.get("ok"))
        if r.get("error"):
            errors.append(str(r["error"]))
        data = r.get("data")
        if isinstance(data, dict) and isinstance(data.get("results"), list):
            all_results.extend(x for x in data["results"] if isinstance(x, dict))
        elif isinstance(data, list):
            all_results.extend(x for x in data if isinstance(x, dict))

    applied_count = sum(
        1
        for x in all_results
        if x.get("executed") or str(x.get("outcome") or "").lower() in ("applied", "installed", "upgraded")
    )
    planned_count = sum(
        1
        for x in all_results
        if str(x.get("outcome") or "").startswith("dry-run:")
    )

    refreshed_status: Optional[Dict[str, Any]] = None
    if not eff_dry_run and refresh_cache and available:
        refreshed_status = check_updates(
            sync=False,
            notify=True,
            save_cache=True,
            home=home,
            config_path=config_path,
            state_dir=state_dir,
            system_config=system_config,
            runner=runner,
            which_fn=which_fn,
            timeout=min(timeout, 30.0),
        )

    return {
        "ok": overall_ok,
        "available": available,
        "mode": "plan" if eff_dry_run else "apply",
        "dry_run": eff_dry_run,
        "packages": targets,
        "applied_count": applied_count,
        "planned_count": planned_count,
        "results": all_results,
        "error": "; ".join(errors),
        "status": refreshed_status,
    }


def hold_package(
    package: str,
    *,
    hold: bool = True,
    version: str = "*",
    refresh_cache: bool = True,
    home: Optional[Path] = None,
    config_path: Optional[Path] = None,
    state_dir: Optional[Path] = None,
    system_config: Optional[Path] = SYSTEM_AWPACK_CONFIG,
    runner: Optional[CommandRunner] = None,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """Pin (`hold=True`) or unpin (`hold=False`) a package via `awpack hold` / `unhold`."""
    ok_p, clean_pkg = validate_package_name(package)
    if not ok_p:
        return {"ok": False, "error": clean_pkg}

    ver_clean = str(version or "*").strip()
    if hold and not _VERSION_RE.match(ver_clean):
        return {"ok": False, "error": f"Invalid hold version pin: {ver_clean!r}"}

    args = ["hold", "--version", ver_clean, clean_pkg] if hold else ["unhold", clean_pkg]
    res = _run_awpack_json(
        args,
        home=home,
        config_path=config_path,
        state_dir=state_dir,
        system_config=system_config,
        writable_config=True,
        runner=runner,
        which_fn=which_fn,
        timeout=timeout,
    )
    holds = res.get("data") if isinstance(res.get("data"), dict) else {}

    if res.get("ok") and refresh_cache:
        # Update cached snapshot immediately so UI reflects hold without waiting for next timer
        snap = read_cached_updates(home=home, system_config=system_config, which_fn=which_fn)
        if snap.get("cached"):
            cur_holds = dict(snap.get("holds") or {})
            if hold:
                cur_holds[clean_pkg] = ver_clean
            else:
                cur_holds.pop(clean_pkg, None)
            snap["holds"] = cur_holds
            snap["held_count"] = len(cur_holds)
            for pkg_item in snap.get("packages") or []:
                if isinstance(pkg_item, dict) and pkg_item.get("name") == clean_pkg:
                    pkg_item["held"] = bool(hold)
            if hold:
                snap["updates"] = [
                    u for u in (snap.get("updates") or [])
                    if isinstance(u, dict) and u.get("name") != clean_pkg
                ]
                snap["updates_count"] = len(snap["updates"])
            write_cached_updates(snap, home=home)

    return {
        "ok": bool(res.get("ok")),
        "available": bool(res.get("available")),
        "package": clean_pkg,
        "held": bool(hold),
        "version": ver_clean if hold else None,
        "holds": holds,
        "config_path": res.get("config_path", ""),
        "error": res.get("error", ""),
    }


def unhold_package(package: str, **kwargs: Any) -> Dict[str, Any]:
    """Remove a version hold pin on `package`."""
    kwargs.pop("hold", None)
    return hold_package(package, hold=False, **kwargs)


def rollback_package(
    package: str,
    *,
    dry_run: bool = False,
    execute: bool = True,
    refresh_cache: bool = True,
    home: Optional[Path] = None,
    config_path: Optional[Path] = None,
    state_dir: Optional[Path] = None,
    system_config: Optional[Path] = SYSTEM_AWPACK_CONFIG,
    runner: Optional[CommandRunner] = None,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
    timeout: float = 60.0,
) -> Dict[str, Any]:
    """Roll back an installed package to its previous signed version via `awpack rollback`."""
    ok_p, clean_pkg = validate_package_name(package)
    if not ok_p:
        return {"ok": False, "error": clean_pkg}

    args = ["rollback"]
    if dry_run:
        args.append("--dry-run")
    elif execute:
        args.append("--execute")
    args.append(clean_pkg)

    res = _run_awpack_json(
        args,
        home=home,
        config_path=config_path,
        state_dir=state_dir,
        system_config=system_config,
        runner=runner,
        which_fn=which_fn,
        timeout=timeout,
    )
    data = res.get("data") if isinstance(res.get("data"), dict) else {}

    if res.get("ok") and not dry_run and refresh_cache and res.get("available"):
        check_updates(
            sync=False,
            notify=True,
            save_cache=True,
            home=home,
            config_path=config_path,
            state_dir=state_dir,
            system_config=system_config,
            runner=runner,
            which_fn=which_fn,
            timeout=min(timeout, 30.0),
        )

    return {
        "ok": bool(res.get("ok")),
        "available": bool(res.get("available")),
        "package": clean_pkg,
        "dry_run": bool(dry_run),
        "from_version": data.get("from_version"),
        "to_version": data.get("to_version"),
        "result": data,
        "error": res.get("error", ""),
    }


def filter_status_for_tier(status: Dict[str, Any], tier: Optional[str] = None, *, home: Optional[Path] = None) -> Dict[str, Any]:
    """Apply the canonical 4-tier OS capability ladder to an `awpack` status payload.

    - Tier 1 (`hearth` / HomeOS): calm OS & UI updates only (`HOMEOS_SAFE_KINDS`);
      hides developer `awcode` and `aw*` toolchain noise.
    - Tier 2 (`aitheros`), Tier 3 (`uprizeos`), Tier 4 (`fairies`): full `aw*`
      stack + `awcode` IDE controls unlocked.
    """
    eff_tier = normalize_os_tier(tier, home=home)
    out = dict(status)
    out["tier"] = eff_tier
    if eff_tier == "hearth":
        safe_updates = [
            u for u in (out.get("updates") or [])
            if isinstance(u, dict) and str(u.get("kind") or "").lower() in HOMEOS_SAFE_KINDS
        ]
        safe_pkgs = [
            p for p in (out.get("packages") or [])
            if isinstance(p, dict) and str(p.get("kind") or "").lower() in HOMEOS_SAFE_KINDS
        ]
        safe_by_kind: Dict[str, int] = {}
        for p in safe_pkgs:
            kd = str(p.get("kind") or "other").strip().lower() or "other"
            safe_by_kind[kd] = safe_by_kind.get(kd, 0) + 1
        out["updates"] = safe_updates
        out["packages"] = safe_pkgs
        out["by_kind"] = safe_by_kind
        out["updates_count"] = len(safe_updates)
        out["upgrades_count"] = sum(1 for u in safe_updates if u.get("is_upgrade"))
        out["installable_count"] = sum(1 for u in safe_updates if u.get("is_new_install"))
        out["total_packages"] = len(safe_pkgs)
        out["installed_count"] = sum(1 for p in safe_pkgs if p.get("installed_version"))
        out["developer_stack_visible"] = False
        out["awcode_visible"] = False
        out["scope_label"] = "Safe OS & UI Updates"
    else:
        out["developer_stack_visible"] = True
        out["awcode_visible"] = True
        out["scope_label"] = "Full Aither aw* Stack"
    return out


def get_awpack_status(
    *,
    home: Optional[Path] = None,
    live: bool = False,
    sync: bool = False,
    tier: Optional[str] = None,
    config_path: Optional[Path] = None,
    state_dir: Optional[Path] = None,
    system_config: Optional[Path] = SYSTEM_AWPACK_CONFIG,
    runner: Optional[CommandRunner] = None,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
) -> Dict[str, Any]:
    """Unified status snapshot for Settings, Control Center, Stack API, and UprizeOS."""
    if live:
        snap = check_updates(
            sync=sync,
            notify=True,
            save_cache=True,
            home=home,
            config_path=config_path,
            state_dir=state_dir,
            system_config=system_config,
            runner=runner,
            which_fn=which_fn,
        )
    else:
        snap = read_cached_updates(home=home, system_config=system_config, which_fn=which_fn)
        snap["ok"] = True
        snap["awpack_available"] = bool(resolve_awpack_bin(home=home, which_fn=which_fn))
        snap["awcode"] = detect_awcode_status(
            home=home,
            which_fn=which_fn,
            packages=snap.get("packages") or [],
            updates=snap.get("updates") or [],
        )
    return filter_status_for_tier(snap, tier=tier, home=home)


def format_updates_badge(status: Dict[str, Any]) -> Dict[str, Any]:
    """Format calm, plain-English badge metadata for Control Center & Settings headers."""
    avail = bool(status.get("awpack_available", False))
    count = int(status.get("updates_count") or 0)
    yanked = int(status.get("yanked_count") or 0)
    verified = bool(status.get("repo_signed_verified", False))
    tier = str(status.get("tier") or "aitheros")

    if not avail:
        return {
            "state": "unavailable",
            "label": "Updates",
            "badge": "Offline",
            "detail": "Install awpack to check signed Aither updates",
            "count": 0,
            "actionable": False,
        }
    if yanked > 0:
        return {
            "state": "warn",
            "label": "Security Update",
            "badge": f"{yanked} alert",
            "detail": "A yanked package needs rollback or upgrade",
            "count": count or yanked,
            "actionable": True,
        }
    if count > 0:
        noun = "update" if count == 1 else "updates"
        scope = "OS" if tier == "hearth" else "Aither"
        return {
            "state": "updates",
            "label": f"{count} {scope} {noun}",
            "badge": f"{count} ready",
            "detail": "Ed25519-verified signed packages ready to apply",
            "count": count,
            "actionable": True,
        }
    return {
        "state": "ok",
        "label": "Up to Date",
        "badge": "Verified" if verified else "Ready",
        "detail": "Signed Aither repositories are up to date",
        "count": 0,
        "actionable": False,
    }


__all__ = [
    "ACTIONABLE_UPDATE_ACTIONS",
    "AWPACK_NOTIF_APP",
    "AWPACK_NOTIF_ID",
    "DEFAULT_AWPACK_YAML",
    "HOMEOS_SAFE_KINDS",
    "OFFICIAL_REPO_ID",
    "OFFICIAL_REPO_PUBKEY",
    "OFFICIAL_REPO_URL",
    "SCHEMA_VERSION",
    "SYSTEM_AWPACK_CONFIG",
    "VALID_KINDS",
    "awpack_state_path",
    "check_updates",
    "detect_awcode_status",
    "ensure_awpack_config",
    "filter_status_for_tier",
    "format_updates_badge",
    "get_awpack_status",
    "hold_package",
    "list_packages",
    "list_repos",
    "normalize_os_tier",
    "notification_center_path",
    "push_updates_notification",
    "read_cached_updates",
    "resolve_awpack_bin",
    "resolve_awpack_config",
    "rollback_package",
    "sync_repos",
    "unhold_package",
    "upgrade_packages",
    "user_awpack_config_path",
    "validate_package_kind",
    "validate_package_name",
    "write_cached_updates",
]
