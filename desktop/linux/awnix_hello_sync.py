#!/usr/bin/env python3
"""awnix_hello_sync — Cold-boot system daemon staging, HMAC vault sync & unified voiceprint store.

Bridges two critical AitherOS biometric boundaries without ever storing or copying raw media:
  1. Cold-boot `greetd` System Daemon (`/etc/systemd/system/aither-hellod-system.service`):
     - Stages `aither-hellod` and helper modules into `/var/lib/aither-hello/bin/` (immutable
       Fedora bootc + SELinux Enforcing compatible: `0755` `bin_t` / `0644` `usr_t`).
     - Maintains `/var/lib/aither-hello/vault/` (`0700 root:root`) with its own independent
       HMAC-SHA256 key (`store.key`, `0600`), merging ONLY verified, sanitized embeddings,
       policies, and safe scalar options from user vaults (`~/.config/awnix/aither-hello/`).
  2. Unified Voiceprint Store (`awnix-fairy-voice` <-> `aither-hello`):
     - Enrolling voice ONCE updates BOTH `~/.config/awnix/voice-profile.json` (24-dim spectral
       centroid for `awnix-fairy-voice`) AND `~/.config/awnix/aither-hello/store.json` (neural
       ONNX WeSpeaker or 64-dim spectral fallback for `aither-hello`) + syncs the system vault
       when installed.
"""
from __future__ import annotations

import argparse
import array
import getpass
import json
import math
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from awnix_hello_core import (
    DEFAULT_POLICIES,
    DaemonClient,
    EmbeddingStore,
    StoreIntegrityError,
    VALID_POLICIES,
    _l2_normalize,
    default_storage_dir,
    extract_voice_embedding,
)

try:
    import awnix_hello_neural as _hello_neural
except Exception:
    _hello_neural = None

try:
    import awnix_audio_fix as _audio_fix
except Exception:
    _audio_fix = None

SYSTEM_ROOT_DIR = Path("/var/lib/aither-hello")
SYSTEM_BIN_DIR = SYSTEM_ROOT_DIR / "bin"
SYSTEM_VAULT_DIR = SYSTEM_ROOT_DIR / "vault"
SYSTEM_MODELS_DIR = SYSTEM_ROOT_DIR / "models"
SYSTEM_UNIT_NAME = "aither-hellod-system.service"
SYSTEM_UNIT_PATH = Path("/etc/systemd/system") / SYSTEM_UNIT_NAME
SYSTEM_SOCKET_PATH = Path("/run/aither-hello/aither-hello.sock")

# (filename, unix_mode, selinux_type, required)
STAGED_BIN_FILES: Tuple[Tuple[str, int, str, bool], ...] = (
    ("aither-hellod", 0o755, "bin_t", True),
    ("awnix_hello_core.py", 0o644, "usr_t", True),
    ("awnix_hello_neural.py", 0o644, "usr_t", False),
    ("awnix_audio_fix.py", 0o644, "usr_t", False),
    ("awnix_hello_sync.py", 0o644, "usr_t", False),
)

FORBIDDEN_MEDIA_KEYS = frozenset({
    "raw_pcm",
    "pcm",
    "pcm_b64",
    "audio",
    "audio_b64",
    "wav",
    "wav_bytes",
    "wav_b64",
    "jpeg",
    "jpg",
    "image",
    "image_b64",
    "frame",
    "frames",
    "photo",
    "sample_path",
    "raw_bytes",
    "bytes",
})

FAIRY_SAMPLE_RATE = 16000
FAIRY_MAX_SAMPLES = 8
MAX_TEMPLATES_PER_MODALITY = 10


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def default_fairy_profile_path() -> Path:
    return Path.home() / ".config/awnix/voice-profile.json"


def _default_user_models_dir() -> Path:
    env_dir = os.environ.get("AITHER_HELLO_MODELS_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    if _hello_neural is not None and hasattr(_hello_neural, "default_models_dir"):
        try:
            return Path(_hello_neural.default_models_dir())
        except Exception:
            pass
    return Path.home() / ".local/share/aither-hello/models"


def _default_bin_dir() -> Path:
    for cand in (
        _HERE,
        Path.home() / ".local/bin",
        Path.home() / ".local/share/aitheros-ui/repo/desktop/linux",
    ):
        if (cand / "aither-hellod").is_file() and (cand / "awnix_hello_core.py").is_file():
            return cand
    return _HERE


def _default_unit_src() -> Path:
    for cand in (
        _HERE / SYSTEM_UNIT_NAME,
        Path.home() / ".local/share/aither-hello/systemd" / SYSTEM_UNIT_NAME,
        Path.home() / ".local/share/aitheros-ui/repo/desktop/linux" / SYSTEM_UNIT_NAME,
    ):
        if cand.is_file():
            return cand
    return _HERE / SYSTEM_UNIT_NAME


def _default_run_priv(
    argv: Sequence[str],
    *,
    check: bool = False,
    input_data: Optional[str] = None,
    non_interactive: bool = False,
    timeout: float = 30.0,
) -> subprocess.CompletedProcess[str]:
    if os.getuid() == 0:
        cmd = list(argv)
    elif non_interactive:
        cmd = ["sudo", "-n", *argv]
    else:
        cmd = ["sudo", *argv]
    return subprocess.run(
        cmd,
        input=input_data,
        capture_output=True,
        text=True,
        check=check,
        timeout=timeout,
    )


def _run_cmd_default(argv: Sequence[str], *, timeout: float = 5.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(argv),
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
    )


def _is_dir_writable_or_creatable(path: Path) -> bool:
    cur = path
    while not cur.exists() and cur != cur.parent:
        cur = cur.parent
    return cur.exists() and os.access(cur, os.W_OK)


def _atomic_copy_file(src: Path, dst: Path, mode: int) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.parent / f".{dst.name}.{os.getpid()}.tmp"
    shutil.copy2(src, tmp)
    os.chmod(tmp, mode)
    os.replace(tmp, dst)


def _atomic_write_json(path: Path, data: Dict[str, Any], mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    tmp = path.parent / f".{path.name}.{os.getpid()}.tmp"
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.write(fd, raw)
    finally:
        os.close(fd)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _apply_selinux_fcontext(
    run_priv_fn: Callable[..., subprocess.CompletedProcess[str]],
    pattern: str,
    se_type: str,
) -> bool:
    if not shutil.which("semanage"):
        return False
    res = run_priv_fn(["semanage", "fcontext", "-a", "-t", se_type, pattern], check=False)
    if res.returncode == 0:
        return True
    res2 = run_priv_fn(["semanage", "fcontext", "-m", "-t", se_type, pattern], check=False)
    return res2.returncode == 0


def _apply_selinux_chcon(
    run_priv_fn: Callable[..., subprocess.CompletedProcess[str]],
    target: Path,
    se_type: str,
    *,
    recursive: bool = False,
) -> bool:
    if not shutil.which("chcon"):
        return False
    argv = ["chcon", "-R", "-t", se_type, str(target)] if recursive else ["chcon", "-t", se_type, str(target)]
    return run_priv_fn(argv, check=False).returncode == 0


def _strip_wav_header(raw: bytes) -> bytes:
    if len(raw) >= 44 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        idx = raw.find(b"data", 12, min(len(raw), 512))
        if idx != -1 and idx + 8 <= len(raw):
            return raw[idx + 8 :]
        return raw[44:]
    return raw


def _sanitize_meta(meta: Any) -> Dict[str, Any]:
    """Keep ONLY safe, bounded, non-media scalar/short metadata fields."""
    if not isinstance(meta, dict):
        return {}
    out: Dict[str, Any] = {}
    for k, v in meta.items():
        ks = str(k).strip()
        if not ks or ks.lower() in FORBIDDEN_MEDIA_KEYS:
            continue
        if isinstance(v, (bytes, bytearray)):
            continue
        if isinstance(v, bool) or v is None:
            out[ks] = v
        elif isinstance(v, (int, float)):
            if not (isinstance(v, float) and (math.isnan(v) or math.isinf(v))):
                out[ks] = v
        elif isinstance(v, str):
            # Guard against accidental base64 image/audio blobs in metadata
            if len(v) <= 256:
                out[ks] = v
        elif isinstance(v, list) and len(v) <= 8 and all(isinstance(x, (int, float, str, bool)) for x in v):
            if all(not isinstance(x, str) or len(x) <= 64 for x in v):
                out[ks] = list(v)
    return out


def _sanitize_template_list(raw_list: Any, modality: str) -> List[Dict[str, Any]]:
    if not isinstance(raw_list, list):
        return []
    cleaned: List[Dict[str, Any]] = []
    for idx, item in enumerate(raw_list):
        if not isinstance(item, dict):
            continue
        emb_raw = item.get("embedding")
        if not isinstance(emb_raw, list) or not emb_raw:
            continue
        if any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in emb_raw):
            continue
        normed = _l2_normalize(emb_raw)
        if normed is None:
            continue
        tid = str(item.get("id") or f"{modality}_{idx + 1}").strip()[:64]
        label = str(item.get("label") or f"{modality}-{idx + 1}").strip()[:48]
        created_at = str(item.get("created_at") or _utc_now()).strip()[:64]
        cleaned.append(
            {
                "id": tid,
                "label": label,
                "embedding": normed,
                "dim": len(normed),
                "created_at": created_at,
                "meta": _sanitize_meta(item.get("meta")),
            }
        )
    return cleaned[-MAX_TEMPLATES_PER_MODALITY:]


def _sanitize_user_entry(raw_entry: Any) -> Dict[str, Any]:
    """Produce an embedding-and-policy-only user record (strictly zero raw media)."""
    entry = raw_entry if isinstance(raw_entry, dict) else {}
    policies = dict(DEFAULT_POLICIES)
    raw_pols = entry.get("policies")
    if isinstance(raw_pols, dict):
        for svc, mode in raw_pols.items():
            if isinstance(svc, str) and svc.strip() and isinstance(mode, str) and mode in VALID_POLICIES:
                policies[svc.strip()] = mode

    sanitized: Dict[str, Any] = {
        "face": _sanitize_template_list(entry.get("face"), "face"),
        "voice": _sanitize_template_list(entry.get("voice"), "voice"),
        "policies": policies,
    }
    raw_opts = entry.get("options")
    if isinstance(raw_opts, dict):
        opts = _sanitize_meta(raw_opts)
        if opts:
            sanitized["options"] = opts
    return sanitized


def _validate_username(user: str) -> str:
    clean = (user or "").strip()
    if not clean or "/" in clean or "\\" in clean or "\x00" in clean or len(clean) > 64:
        raise ValueError(f"invalid username: {user!r}")
    return clean


def sync_models_to_system(
    models_src_dir: Optional[Path] = None,
    system_models_dir: Path = SYSTEM_MODELS_DIR,
    *,
    run_priv: Optional[Callable[..., subprocess.CompletedProcess[str]]] = None,
) -> Dict[str, Any]:
    """Copy ONNX model weights (no raw user media) into `/var/lib/aither-hello/models/`."""
    src_dir = Path(models_src_dir) if models_src_dir is not None else _default_user_models_dir()
    dst_dir = Path(system_models_dir)
    if not src_dir.is_dir():
        return {"ok": True, "copied": [], "models_dir": str(dst_dir), "skipped": "src_missing"}

    files = sorted(
        p for p in src_dir.iterdir()
        if p.is_file() and p.suffix.lower() in (".onnx", ".json", ".sha256")
    )
    if not files:
        return {"ok": True, "copied": [], "models_dir": str(dst_dir), "skipped": "no_models"}

    priv_fn = run_priv if run_priv is not None else _default_run_priv
    direct_fs = run_priv is None and (os.getuid() == 0 or _is_dir_writable_or_creatable(dst_dir))
    copied: List[str] = []

    if direct_fs:
        dst_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(dst_dir, 0o755)
        for src in files:
            dst = dst_dir / src.name
            if dst.is_file() and dst.stat().st_size == src.stat().st_size and int(dst.stat().st_mtime) >= int(src.stat().st_mtime):
                copied.append(src.name)
                continue
            _atomic_copy_file(src, dst, 0o644)
            copied.append(src.name)
        if os.getuid() == 0 and dst_dir == SYSTEM_MODELS_DIR:
            _apply_selinux_chcon(priv_fn, dst_dir, "usr_t", recursive=True)
    else:
        r_mk = priv_fn(["mkdir", "-p", str(dst_dir)], check=False)
        if r_mk.returncode != 0:
            return {"ok": False, "error": f"mkdir_models_failed: {r_mk.stderr.strip()}", "copied": copied}
        priv_fn(["chmod", "0755", str(dst_dir)], check=False)
        for src in files:
            dst = dst_dir / src.name
            r_in = priv_fn(["install", "-m", "0644", "-o", "root", "-g", "root", str(src), str(dst)], check=False)
            if r_in.returncode != 0:
                return {"ok": False, "error": f"install_model_failed({src.name}): {r_in.stderr.strip()}", "copied": copied}
            copied.append(src.name)
        _apply_selinux_fcontext(priv_fn, f"{dst_dir}(/.*)?", "usr_t")
        _apply_selinux_chcon(priv_fn, dst_dir, "usr_t", recursive=True)

    return {"ok": True, "copied": copied, "models_dir": str(dst_dir)}


def install_system_daemon(
    bin_dir: Optional[Path] = None,
    unit_src: Optional[Path] = None,
    *,
    system_root: Path = SYSTEM_ROOT_DIR,
    unit_dst: Path = SYSTEM_UNIT_PATH,
    socket_path: Path = SYSTEM_SOCKET_PATH,
    models_src_dir: Optional[Path] = None,
    enable_service: bool = True,
    verify_ping: bool = True,
    ping_timeout_s: float = 5.0,
    run_priv: Optional[Callable[..., subprocess.CompletedProcess[str]]] = None,
) -> Dict[str, Any]:
    """Stage `aither-hellod` into `/var/lib/aither-hello/bin/`, install system unit, and verify ping.

    Immutable Fedora bootc + SELinux Enforcing safe: writes ONLY to RW `/var/lib/aither-hello/`
    and `/etc/systemd/system/`, sets `0755` (`bin_t`) on `aither-hellod`, `0644` (`usr_t`) on
    Python modules, `0700 root:root` on `/var/lib/aither-hello/vault`, and `restorecon` on the unit.
    """
    src_bin = Path(bin_dir) if bin_dir is not None else _default_bin_dir()
    src_unit = Path(unit_src) if unit_src is not None else _default_unit_src()
    sys_root = Path(system_root)
    dest_bin = sys_root / "bin"
    dest_vault = sys_root / "vault"
    dest_models = sys_root / "models"
    dest_unit = Path(unit_dst)
    sock_path = Path(socket_path)

    if not src_unit.is_file():
        return {"ok": False, "error": f"unit_source_missing: {src_unit}"}

    missing_required: List[str] = []
    files_to_stage: List[Tuple[Path, Path, int, str]] = []
    skipped_optional: List[str] = []

    for fname, mode, se_type, required in STAGED_BIN_FILES:
        src_p = src_bin / fname
        if not src_p.is_file() and fname == "awnix_hello_sync.py" and Path(__file__).is_file():
            if src_bin == _default_bin_dir():
                src_p = Path(__file__).resolve()
        if src_p.is_file():
            files_to_stage.append((src_p, dest_bin / fname, mode, se_type))
        elif required:
            missing_required.append(str(src_p))
        else:
            skipped_optional.append(fname)

    if missing_required:
        return {"ok": False, "error": f"required_binaries_missing: {', '.join(missing_required)}"}

    priv_fn = run_priv if run_priv is not None else _default_run_priv
    direct_fs = (
        run_priv is None
        and (
            os.getuid() == 0
            or (_is_dir_writable_or_creatable(sys_root) and _is_dir_writable_or_creatable(dest_unit.parent))
        )
    )
    apply_selinux = (sys_root == SYSTEM_ROOT_DIR and dest_unit == SYSTEM_UNIT_PATH) or (run_priv is not None)

    staged: List[Dict[str, Any]] = []
    selinux_applied: List[str] = []

    if direct_fs:
        sys_root.mkdir(parents=True, exist_ok=True)
        os.chmod(sys_root, 0o755)
        dest_bin.mkdir(parents=True, exist_ok=True)
        os.chmod(dest_bin, 0o755)
        dest_vault.mkdir(parents=True, exist_ok=True)
        os.chmod(dest_vault, 0o700)

        for src_p, dst_p, mode, se_type in files_to_stage:
            _atomic_copy_file(src_p, dst_p, mode)
            staged.append({"file": src_p.name, "dst": str(dst_p), "mode": oct(mode), "selinux_type": se_type})

        _atomic_copy_file(src_unit, dest_unit, 0o644)

        if apply_selinux and os.getuid() == 0:
            _apply_selinux_fcontext(priv_fn, f"{dest_bin}/aither-hellod", "bin_t")
            _apply_selinux_fcontext(priv_fn, f"{dest_bin}/.*\\.py", "usr_t")
            _apply_selinux_fcontext(priv_fn, f"{dest_vault}(/.*)?", "var_lib_t")
            if _apply_selinux_chcon(priv_fn, dest_bin, "usr_t"):
                selinux_applied.append(f"{dest_bin}:usr_t")
            for _src_p, dst_p, _mode, se_type in files_to_stage:
                if _apply_selinux_chcon(priv_fn, dst_p, se_type):
                    selinux_applied.append(f"{dst_p}:{se_type}")
            if _apply_selinux_chcon(priv_fn, dest_vault, "var_lib_t", recursive=True):
                selinux_applied.append(f"{dest_vault}:var_lib_t")
            if shutil.which("restorecon") and priv_fn(["restorecon", str(dest_unit)], check=False).returncode == 0:
                selinux_applied.append(f"{dest_unit}:restorecon")
    else:
        for cmd in (
            ["mkdir", "-p", str(sys_root), str(dest_bin), str(dest_vault), str(dest_unit.parent)],
            ["chown", "root:root", str(sys_root), str(dest_bin), str(dest_vault)],
            ["chmod", "0755", str(sys_root), str(dest_bin)],
            ["chmod", "0700", str(dest_vault)],
        ):
            r = priv_fn(cmd, check=False)
            if r.returncode != 0:
                return {"ok": False, "error": f"prepare_dirs_failed({' '.join(cmd)}): {r.stderr.strip()}"}

        for src_p, dst_p, mode, se_type in files_to_stage:
            r = priv_fn(
                ["install", "-m", f"{mode:04o}", "-o", "root", "-g", "root", str(src_p), str(dst_p)],
                check=False,
            )
            if r.returncode != 0:
                return {"ok": False, "error": f"stage_failed({src_p.name}): {r.stderr.strip()}"}
            staged.append({"file": src_p.name, "dst": str(dst_p), "mode": oct(mode), "selinux_type": se_type})

        r_unit = priv_fn(
            ["install", "-m", "0644", "-o", "root", "-g", "root", str(src_unit), str(dest_unit)],
            check=False,
        )
        if r_unit.returncode != 0:
            return {"ok": False, "error": f"install_unit_failed: {r_unit.stderr.strip()}"}

        if apply_selinux:
            _apply_selinux_fcontext(priv_fn, f"{dest_bin}/aither-hellod", "bin_t")
            _apply_selinux_fcontext(priv_fn, f"{dest_bin}/.*\\.py", "usr_t")
            _apply_selinux_fcontext(priv_fn, f"{dest_vault}(/.*)?", "var_lib_t")
            if _apply_selinux_chcon(priv_fn, dest_bin, "usr_t"):
                selinux_applied.append(f"{dest_bin}:usr_t")
            for _src_p, dst_p, _mode, se_type in files_to_stage:
                if _apply_selinux_chcon(priv_fn, dst_p, se_type):
                    selinux_applied.append(f"{dst_p}:{se_type}")
            if _apply_selinux_chcon(priv_fn, dest_vault, "var_lib_t", recursive=True):
                selinux_applied.append(f"{dest_vault}:var_lib_t")
            if shutil.which("restorecon") and priv_fn(["restorecon", str(dest_unit)], check=False).returncode == 0:
                selinux_applied.append(f"{dest_unit}:restorecon")

    models_sync: Dict[str, Any] = {"ok": True, "copied": [], "skipped": "not_requested"}
    if models_src_dir is not None or sys_root == SYSTEM_ROOT_DIR:
        models_sync = sync_models_to_system(
            models_src_dir=models_src_dir,
            system_models_dir=dest_models,
            run_priv=run_priv,
        )

    service_enabled = False
    service_active = False
    unit_name = dest_unit.name
    if enable_service:
        was_active = priv_fn(["systemctl", "is-active", "--quiet", unit_name], check=False).returncode == 0
        r_rel = priv_fn(["systemctl", "daemon-reload"], check=False)
        if r_rel.returncode != 0:
            return {
                "ok": False,
                "error": f"daemon_reload_failed: {r_rel.stderr.strip()}",
                "staged_files": staged,
                "unit_path": str(dest_unit),
            }
        r_en = priv_fn(["systemctl", "enable", "--now", unit_name], check=False)
        if r_en.returncode != 0:
            return {
                "ok": False,
                "error": f"enable_service_failed: {r_en.stderr.strip()}",
                "staged_files": staged,
                "unit_path": str(dest_unit),
            }
        if was_active:
            # Ensure an already-running daemon reloads newly staged binaries.
            r_rst = priv_fn(["systemctl", "restart", unit_name], check=False)
            if r_rst.returncode != 0:
                return {
                    "ok": False,
                    "error": f"restart_service_failed: {r_rst.stderr.strip()}",
                    "staged_files": staged,
                    "unit_path": str(dest_unit),
                }
        service_enabled = True
        service_active = True

    ping_ok = False
    ping_resp: Dict[str, Any] = {}
    if verify_ping:
        deadline = time.monotonic() + max(0.3, float(ping_timeout_s))
        client = DaemonClient(str(sock_path), timeout_s=1.2)
        while True:
            ping_resp = client.ping()
            if ping_resp.get("ok") is True:
                ping_ok = True
                break
            if time.monotonic() >= deadline:
                break
            time.sleep(0.15)
        if not ping_ok:
            return {
                "ok": False,
                "error": f"system_daemon_ping_failed: {ping_resp.get('error', 'no_response')}",
                "unit": unit_name,
                "unit_path": str(dest_unit),
                "bin_dir": str(dest_bin),
                "vault_dir": str(dest_vault),
                "socket_path": str(sock_path),
                "staged_files": staged,
                "skipped_optional": skipped_optional,
                "selinux_applied": selinux_applied,
                "models_sync": models_sync,
                "service_enabled": service_enabled,
                "service_active": service_active,
                "ping_ok": False,
                "ping": ping_resp,
            }

    return {
        "ok": True,
        "unit": unit_name,
        "unit_path": str(dest_unit),
        "bin_dir": str(dest_bin),
        "vault_dir": str(dest_vault),
        "socket_path": str(sock_path),
        "staged_files": staged,
        "skipped_optional": skipped_optional,
        "selinux_applied": selinux_applied,
        "models_sync": models_sync,
        "service_enabled": service_enabled,
        "service_active": service_active,
        "ping_ok": ping_ok,
        "ping": ping_resp,
    }


def _merge_sanitized_entry_into_system_vault(
    user: str,
    sanitized_entry: Dict[str, Any],
    system_vault_dir: Path,
    *,
    preserve_modalities: Sequence[str] = (),
) -> Dict[str, Any]:
    """Merge a sanitized user entry into `system_vault_dir` and re-sign with its own `store.key`."""
    user_clean = _validate_username(user)
    sys_dir = Path(system_vault_dir)
    sys_store = EmbeddingStore(sys_dir)
    try:
        sys_payload = sys_store.load()
    except StoreIntegrityError as exc:
        return {
            "ok": False,
            "synced": False,
            "user": user_clean,
            "system_vault_dir": str(sys_dir),
            "error": f"system_store_integrity_error:{exc}",
        }

    # Re-sanitize defensively even if invoked via stdin helper.
    entry = _sanitize_user_entry(sanitized_entry)
    existing_user = (sys_payload.get("users") or {}).get(user_clean)
    if isinstance(existing_user, dict) and preserve_modalities:
        for mod in preserve_modalities:
            if mod in ("face", "voice") and not entry.get(mod):
                prev_tmpls = _sanitize_template_list(existing_user.get(mod), mod)
                if prev_tmpls:
                    entry[mod] = prev_tmpls
    sys_payload.setdefault("users", {})[user_clean] = entry
    sys_store.save(sys_payload)
    try:
        os.chmod(sys_dir, 0o700)
    except OSError:
        pass

    return {
        "ok": True,
        "synced": True,
        "user": user_clean,
        "system_vault_dir": str(sys_dir),
        "face_count": len(entry["face"]),
        "voice_count": len(entry["voice"]),
        "policies": dict(entry["policies"]),
        "options": dict(entry.get("options") or {}),
    }


def sync_user_vault_to_system(
    user: str,
    user_store_dir: Optional[Path] = None,
    system_vault_dir: Path = SYSTEM_VAULT_DIR,
    *,
    non_interactive: bool = False,
    preserve_modalities: Sequence[str] = (),
    run_priv: Optional[Callable[..., subprocess.CompletedProcess[str]]] = None,
) -> Dict[str, Any]:
    """Copy/merge a user's HMAC-verified embeddings & policies into the system vault.

    - Fails closed on user vault HMAC tampering (`StoreIntegrityError`).
    - Re-signs `/var/lib/aither-hello/vault/store.json` with the system vault's own `store.key`
      (never copies the user's `store.key` and never copies raw images or audio).
    - Preserves all other users already present in the system vault.
    """
    try:
        user_clean = _validate_username(user)
    except ValueError as exc:
        return {"ok": False, "synced": False, "error": str(exc)}

    u_dir = Path(user_store_dir) if user_store_dir is not None else default_storage_dir()
    s_dir = Path(system_vault_dir)

    user_store = EmbeddingStore(u_dir)
    try:
        user_payload = user_store.load()
    except StoreIntegrityError as exc:
        return {
            "ok": False,
            "synced": False,
            "user": user_clean,
            "user_store_dir": str(u_dir),
            "system_vault_dir": str(s_dir),
            "error": f"user_store_integrity_error:{exc}",
        }

    raw_user_entry = (user_payload.get("users") or {}).get(user_clean) or {}
    sanitized = _sanitize_user_entry(raw_user_entry)
    preserve_list = [m for m in preserve_modalities if m in ("face", "voice")]

    can_direct = run_priv is None and (os.getuid() == 0 or _is_dir_writable_or_creatable(s_dir))
    if can_direct:
        res = _merge_sanitized_entry_into_system_vault(
            user_clean,
            sanitized,
            s_dir,
            preserve_modalities=preserve_list,
        )
        res["user_store_dir"] = str(u_dir)
        return res

    # Privileged merge helper over stdin (zero temp files with biometric vectors on disk).
    staged_helper = SYSTEM_BIN_DIR / "awnix_hello_sync.py"
    helper_script = staged_helper if staged_helper.is_file() else Path(__file__).resolve()
    payload_json = json.dumps(
        {"user": user_clean, "entry": sanitized, "preserve_modalities": preserve_list},
        separators=(",", ":"),
        ensure_ascii=False,
    )
    priv_argv = [
        "/usr/bin/python3",
        str(helper_script),
        "--internal-merge-system-vault",
        "--system-vault",
        str(s_dir),
    ]
    try:
        if run_priv is not None:
            proc = run_priv(priv_argv, check=False, input_data=payload_json)
        else:
            # Because payload is piped on stdin, sudo must run non-interactively (-n).
            proc = _default_run_priv(
                priv_argv,
                check=False,
                input_data=payload_json,
                non_interactive=True,
                timeout=15.0,
            )
    except Exception as exc:
        return {
            "ok": False,
            "synced": False,
            "user": user_clean,
            "user_store_dir": str(u_dir),
            "system_vault_dir": str(s_dir),
            "error": f"privileged_sync_failed:{exc}",
        }

    if proc.returncode != 0:
        err_txt = (proc.stderr or proc.stdout or "").strip()
        err_code = "sudo_required" if ("password is required" in err_txt.lower() or "a terminal is required" in err_txt.lower()) else f"privileged_sync_failed:{err_txt[:200]}"
        return {
            "ok": False,
            "synced": False,
            "user": user_clean,
            "user_store_dir": str(u_dir),
            "system_vault_dir": str(s_dir),
            "non_interactive": non_interactive,
            "error": err_code,
        }
    try:
        parsed = json.loads((proc.stdout or "").strip())
        if isinstance(parsed, dict):
            parsed["user_store_dir"] = str(u_dir)
            return parsed
    except Exception as exc:
        return {
            "ok": False,
            "synced": False,
            "user": user_clean,
            "user_store_dir": str(u_dir),
            "system_vault_dir": str(s_dir),
            "error": f"invalid_helper_response:{exc}",
        }
    return {
        "ok": False,
        "synced": False,
        "user": user_clean,
        "user_store_dir": str(u_dir),
        "system_vault_dir": str(s_dir),
        "error": "empty_helper_response",
    }


def _template_ids(summary: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    faces = [str(t.get("id")) for t in (summary.get("face_templates") or []) if isinstance(t, dict) and t.get("id")]
    voices = [str(t.get("id")) for t in (summary.get("voice_templates") or []) if isinstance(t, dict) and t.get("id")]
    return faces, voices


def system_daemon_status(
    user: Optional[str] = None,
    *,
    unit_name: str = SYSTEM_UNIT_NAME,
    unit_path: Path = SYSTEM_UNIT_PATH,
    socket_path: Path = SYSTEM_SOCKET_PATH,
    user_store_dir: Optional[Path] = None,
    system_vault_dir: Path = SYSTEM_VAULT_DIR,
    run_cmd: Optional[Callable[[Sequence[str]], subprocess.CompletedProcess[str]]] = None,
) -> Dict[str, Any]:
    """Check system daemon unit enabled/active state, `/run/aither-hello/aither-hello.sock` ping, and vault sync."""
    target_user = (user or getpass.getuser()).strip()
    u_path = Path(unit_path)
    s_path = Path(socket_path)
    u_store_dir = Path(user_store_dir) if user_store_dir is not None else default_storage_dir()
    sys_v_dir = Path(system_vault_dir)
    runner = run_cmd if run_cmd is not None else _run_cmd_default

    unit_installed = u_path.is_file()
    enabled = False
    active = False
    if shutil.which("systemctl") or run_cmd is not None:
        try:
            enabled = runner(["systemctl", "is-enabled", "--quiet", unit_name]).returncode == 0
        except Exception:
            enabled = False
        try:
            active = runner(["systemctl", "is-active", "--quiet", unit_name]).returncode == 0
        except Exception:
            active = False

    socket_exists = s_path.exists()
    ping_resp: Dict[str, Any] = {}
    ping_ok = False
    sys_summary: Optional[Dict[str, Any]] = None

    if socket_exists:
        client = DaemonClient(str(s_path), timeout_s=1.5)
        ping_resp = client.ping()
        ping_ok = ping_resp.get("ok") is True
        if ping_ok:
            st_resp = client.status(target_user)
            if st_resp.get("ok") is True:
                sys_summary = st_resp

    # Fallback: read system vault directly when readable (root or isolated unit test).
    if sys_summary is None and (sys_v_dir / "store.json").is_file() and os.access(sys_v_dir / "store.json", os.R_OK):
        try:
            sys_summary = EmbeddingStore(sys_v_dir).user_summary(target_user)
        except Exception:
            sys_summary = None

    user_summary: Optional[Dict[str, Any]] = None
    if (u_store_dir / "store.json").is_file() and os.access(u_store_dir / "store.json", os.R_OK):
        try:
            user_summary = EmbeddingStore(u_store_dir).user_summary(target_user)
        except Exception:
            user_summary = None

    user_face_ids, user_voice_ids = _template_ids(user_summary or {})
    sys_face_ids, sys_voice_ids = _template_ids(sys_summary or {})
    user_face_count = int((user_summary or {}).get("face_count") or len(user_face_ids))
    user_voice_count = int((user_summary or {}).get("voice_count") or len(user_voice_ids))
    sys_face_count = int((sys_summary or {}).get("face_count") or len(sys_face_ids))
    sys_voice_count = int((sys_summary or {}).get("voice_count") or len(sys_voice_ids))

    user_all_ids = set(user_face_ids) | set(user_voice_ids)
    sys_all_ids = set(sys_face_ids) | set(sys_voice_ids)

    system_enrolled = bool(sys_face_count > 0 or sys_voice_count > 0)
    if sys_summary is None:
        vault_in_sync = False
        templates_synced = False
    elif user_all_ids:
        vault_in_sync = user_all_ids == sys_all_ids
        templates_synced = bool(sys_all_ids) and vault_in_sync
    else:
        vault_in_sync = not sys_all_ids
        templates_synced = bool(sys_all_ids)

    return {
        "ok": True,
        "user": target_user,
        "unit": unit_name,
        "unit_path": str(u_path),
        "unit_installed": unit_installed,
        "enabled": enabled,
        "active": active,
        "socket_path": str(s_path),
        "socket_exists": socket_exists,
        "ping_ok": ping_ok,
        "daemon_online": ping_ok,
        "ping": ping_resp,
        "user_face_count": user_face_count,
        "user_voice_count": user_voice_count,
        "system_face_count": sys_face_count,
        "system_voice_count": sys_voice_count,
        "system_enrolled": system_enrolled,
        "templates_synced": templates_synced,
        "vault_in_sync": vault_in_sync,
        "ready_for_greetd": bool(unit_installed and enabled and active and ping_ok and system_enrolled),
    }


def _extract_fairy_voiceprint_pure(pcm: bytes, sample_rate: int = FAIRY_SAMPLE_RATE) -> Optional[List[float]]:
    """Zero-dependency stdlib fallback matching `awnix-fairy-voice._extract_local_voiceprint_pure`."""
    n_even = len(pcm) - (len(pcm) % 2)
    if n_even < sample_rate // 2:
        return None
    arr = array.array("h")
    arr.frombytes(pcm[:n_even])
    if sys.byteorder != "little":
        arr.byteswap()
    n = len(arr)
    mean = sum(arr) / max(1, n)
    inv = 1.0 / 32768.0
    win = 512
    hop = 256
    voiced_starts: List[int] = []
    for i in range(0, max(0, n - win), hop):
        sq = 0.0
        for j in range(i, i + win):
            v = (arr[j] - mean) * inv
            sq += v * v
        if math.sqrt(sq / win) >= 0.005:
            voiced_starts.append(i)
            if len(voiced_starts) >= 64:
                break
    if len(voiced_starts) < 4:
        return None
    hann = [0.5 - 0.5 * math.cos(2.0 * math.pi * k / (win - 1)) for k in range(win)]
    ratio = (6200.0 / 90.0) ** (1.0 / 23.0)
    freqs = [90.0 * (ratio ** b) for b in range(24)]
    coeffs = [2.0 * math.cos(2.0 * math.pi * f / sample_rate) for f in freqs]
    energies = [0.0] * 24
    for st in voiced_starts:
        seg = [(arr[st + k] - mean) * inv * hann[k] for k in range(win)]
        for bi, coeff in enumerate(coeffs):
            s_prev = 0.0
            s_prev2 = 0.0
            for x in seg:
                s = x + coeff * s_prev - s_prev2
                s_prev2 = s_prev
                s_prev = s
            p = s_prev2 * s_prev2 + s_prev * s_prev - coeff * s_prev * s_prev2
            energies[bi] += max(p, 1e-12)
    vec = [math.log10(max(e / len(voiced_starts), 1e-12)) for e in energies]
    vm = sum(vec) / len(vec)
    centered = [x - vm for x in vec]
    norm = math.sqrt(sum(x * x for x in centered))
    if norm < 1e-9:
        return None
    return [round(x / norm, 6) for x in centered]


def extract_fairy_voiceprint(raw_pcm: bytes, *, sample_rate: int = FAIRY_SAMPLE_RATE) -> Optional[List[float]]:
    """Compute the exact 24-dim L2-normalized log-spectral voiceprint used by `awnix-fairy-voice`."""
    pcm = _strip_wav_header(raw_pcm)
    try:
        import numpy as np

        n_even = len(pcm) - (len(pcm) % 2)
        if n_even < sample_rate // 2:
            return None
        sig = np.frombuffer(pcm[:n_even], dtype="<i2").astype(np.float64) / 32768.0
        sig = sig - float(np.mean(sig))
        win = 512
        hop = 256
        frames = []
        for i in range(0, max(0, sig.size - win), hop):
            seg = sig[i : i + win]
            if float(np.sqrt(np.mean(seg * seg))) >= 0.005:
                frames.append(seg)
        if len(frames) < 4:
            return None
        hann = np.hanning(win)
        acc = np.zeros(win // 2 + 1, dtype=np.float64)
        for seg in frames[:200]:
            spec = np.abs(np.fft.rfft(seg * hann)) ** 2
            acc += spec
        acc /= max(1, len(frames[:200]))
        freqs = np.fft.rfftfreq(win, d=1.0 / sample_rate)
        edges = np.geomspace(80.0, 6800.0, 25)
        vec = []
        for lo, hi in zip(edges[:-1], edges[1:]):
            mask = (freqs >= lo) & (freqs < hi)
            e = float(np.mean(acc[mask])) if np.any(mask) else 1e-12
            vec.append(math.log10(max(e, 1e-12)))
        arr = np.array(vec, dtype=np.float64)
        arr = arr - float(np.mean(arr))
        norm = float(np.linalg.norm(arr))
        if norm < 1e-9:
            return None
        return [round(float(x / norm), 6) for x in arr]
    except ImportError:
        return _extract_fairy_voiceprint_pure(pcm, sample_rate=sample_rate)
    except Exception:
        return None


def _extract_hello_voice_embedding(
    raw_pcm: bytes,
    *,
    sample_rate: int = FAIRY_SAMPLE_RATE,
    models_dir: Optional[Path] = None,
) -> Tuple[Optional[List[float]], bool, float, str]:
    """Extract Aither Hello speaker embedding (ONNX WeSpeaker when available, else 64-dim spectral)."""
    if _hello_neural is not None and hasattr(_hello_neural, "extract_neural_voice"):
        try:
            nres = _hello_neural.extract_neural_voice(raw_pcm, sample_rate=sample_rate, models_dir=models_dir)
            if isinstance(nres, dict):
                emb = nres.get("embedding")
                has_speech = bool(nres.get("has_speech"))
                rms = float(nres.get("rms") or 0.0)
                if has_speech and isinstance(emb, list) and len(emb) > 0:
                    normed = _l2_normalize(emb)
                    if normed is not None:
                        return normed, True, round(rms, 6), str(nres.get("backend") or "onnx_wespeaker")
        except Exception:
            pass
    emb, has_speech, rms = extract_voice_embedding(raw_pcm, sample_rate=sample_rate)
    return emb, has_speech, rms, "spectral_fallback"


def _system_vault_installed(system_vault_dir: Path) -> bool:
    if system_vault_dir != SYSTEM_VAULT_DIR:
        return True
    return (
        SYSTEM_UNIT_PATH.is_file()
        or (SYSTEM_BIN_DIR / "aither-hellod").is_file()
        or SYSTEM_SOCKET_PATH.exists()
        or SYSTEM_VAULT_DIR.is_dir()
    )


def _should_auto_sync_system_vault(
    hello_store_dir: Optional[Path],
    system_vault_dir: Optional[Path],
) -> Tuple[bool, Path]:
    if system_vault_dir is not None:
        return True, Path(system_vault_dir)
    # Never touch the host's real /var/lib/aither-hello/vault when caller passed an isolated custom hello_store_dir.
    if hello_store_dir is not None:
        try:
            if Path(hello_store_dir).resolve() != default_storage_dir().resolve():
                return False, SYSTEM_VAULT_DIR
        except OSError:
            return False, SYSTEM_VAULT_DIR
    return _system_vault_installed(SYSTEM_VAULT_DIR), SYSTEM_VAULT_DIR


def sync_voice_enrollment(
    raw_pcm: bytes,
    user: str,
    *,
    phrase: str = "aither unlock",
    label: str = "voiceprint",
    hello_store_dir: Optional[Path] = None,
    fairy_profile_path: Optional[Path] = None,
    system_vault_dir: Optional[Path] = None,
    models_dir: Optional[Path] = None,
    sample_rate: int = FAIRY_SAMPLE_RATE,
    update_fairy: bool = True,
    update_hello: bool = True,
    sync_system: bool = True,
) -> Dict[str, Any]:
    """Enroll a single PCM voice sample into BOTH `awnix-fairy-voice` and `aither-hello` (+ system vault)."""
    try:
        user_clean = _validate_username(user)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    if not raw_pcm:
        return {"ok": False, "error": "empty_audio"}

    pcm = _strip_wav_header(raw_pcm)
    fairy_path = Path(fairy_profile_path) if fairy_profile_path is not None else default_fairy_profile_path()
    hello_dir = Path(hello_store_dir) if hello_store_dir is not None else default_storage_dir()

    # Extract BEFORE writing either store so quiet/invalid audio fails atomically.
    fairy_vec: Optional[List[float]] = None
    if update_fairy:
        fairy_vec = extract_fairy_voiceprint(pcm, sample_rate=sample_rate)
        if fairy_vec is None:
            return {
                "ok": False,
                "user": user_clean,
                "error": "no_speech_detected",
                "fairy_updated": False,
                "hello_updated": False,
            }

    hello_emb: Optional[List[float]] = None
    hello_rms = 0.0
    hello_backend = ""
    if update_hello:
        hello_emb, has_speech, hello_rms, hello_backend = _extract_hello_voice_embedding(
            pcm,
            sample_rate=sample_rate,
            models_dir=models_dir,
        )
        if hello_emb is None or not has_speech:
            return {
                "ok": False,
                "user": user_clean,
                "error": "no_speech_detected",
                "rms": hello_rms,
                "fairy_updated": False,
                "hello_updated": False,
            }

    hello_rec: Optional[Dict[str, Any]] = None
    hello_updated = False
    if update_hello and hello_emb is not None:
        store = EmbeddingStore(hello_dir)
        hello_rec = store.add_template(
            user_clean,
            "voice",
            hello_emb,
            label=label or "voiceprint",
            meta={
                "phrase": phrase or "aither unlock",
                "rms": hello_rms,
                "backend": hello_backend,
                "unified_fairy": bool(update_fairy or fairy_path.is_file()),
            },
        )
        hello_updated = True

    fairy_updated = False
    fairy_samples_count = 0
    if update_fairy and fairy_vec is not None:
        samples: List[List[float]] = []
        try:
            if fairy_path.is_file():
                prev = json.loads(fairy_path.read_text(encoding="utf-8", errors="replace"))
                if isinstance(prev, dict) and isinstance(prev.get("samples"), list):
                    samples = [s for s in prev["samples"] if isinstance(s, list) and len(s) == len(fairy_vec)]
        except Exception:
            samples = []
        samples.append(fairy_vec)
        if len(samples) > FAIRY_MAX_SAMPLES:
            samples = samples[-FAIRY_MAX_SAMPLES:]
        centroid = [sum(s[i] for s in samples) / len(samples) for i in range(len(fairy_vec))]
        nrm = math.sqrt(sum(x * x for x in centroid)) or 1.0
        centroid = [round(x / nrm, 6) for x in centroid]
        doc: Dict[str, Any] = {
            "version": 1,
            "samples_count": len(samples),
            "samples": samples,
            "centroid": centroid,
            "updated_at": _utc_now(),
            "unified_hello": bool(hello_updated),
        }
        if hello_rec and hello_rec.get("id"):
            doc["hello_template_id"] = str(hello_rec["id"])
        _atomic_write_json(fairy_path, doc, mode=0o600)
        fairy_samples_count = len(samples)
        fairy_updated = True

    sys_sync: Dict[str, Any] = {"ok": False, "synced": False, "skipped": True}
    do_sys_sync, sys_dir = _should_auto_sync_system_vault(hello_store_dir, system_vault_dir)
    if sync_system and hello_updated and do_sys_sync:
        sys_sync = sync_user_vault_to_system(
            user_clean,
            hello_dir,
            sys_dir,
            non_interactive=True,
            preserve_modalities=("face",),
        )

    return {
        "ok": True,
        "user": user_clean,
        "unified": bool((fairy_updated or fairy_path.is_file()) and hello_updated),
        "fairy_updated": fairy_updated,
        "fairy_profile_path": str(fairy_path),
        "fairy_samples_count": fairy_samples_count,
        "fairy_dim": len(fairy_vec) if fairy_vec is not None else 0,
        "hello_updated": hello_updated,
        "hello_store_dir": str(hello_dir),
        "hello_template": hello_rec,
        "hello_backend": hello_backend,
        "hello_dim": len(hello_emb) if hello_emb is not None else 0,
        "rms": hello_rms,
        "phrase": phrase or "aither unlock",
        "system_vault_synced": bool(sys_sync.get("synced")),
        "system_sync": sys_sync,
    }


def capture_and_sync_voice_enrollment(
    user: str,
    *,
    duration_s: float = 3.5,
    phrase: str = "aither unlock",
    label: str = "voiceprint",
    audio_target: str = "@DEFAULT_AUDIO_SOURCE@",
    hello_store_dir: Optional[Path] = None,
    fairy_profile_path: Optional[Path] = None,
    system_vault_dir: Optional[Path] = None,
    models_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Capture 16 kHz mono PCM once in RAM via PipeWire and enroll into BOTH voiceprint stores."""
    if _audio_fix is None:
        return {"ok": False, "error": "audio_fix_unavailable"}
    _, muted = _audio_fix.wpctl_get_volume(audio_target)
    if muted:
        return {"ok": False, "error": "mic_muted", "muted": True}
    dur = max(1.5, min(10.0, float(duration_s)))
    raw_pcm, err = _audio_fix.capture_pcm_bytes(audio_target, duration_s=dur, rate=FAIRY_SAMPLE_RATE, channels=1)
    if err or not raw_pcm:
        return {"ok": False, "error": err or "empty_audio"}
    return sync_voice_enrollment(
        raw_pcm,
        user,
        phrase=phrase,
        label=label,
        hello_store_dir=hello_store_dir,
        fairy_profile_path=fairy_profile_path,
        system_vault_dir=system_vault_dir,
        models_dir=models_dir,
    )


def reset_voice_profiles(
    user: Optional[str] = None,
    *,
    hello_store_dir: Optional[Path] = None,
    fairy_profile_path: Optional[Path] = None,
    system_vault_dir: Optional[Path] = None,
    reset_fairy: bool = True,
    reset_hello: bool = True,
    sync_system: bool = True,
) -> Dict[str, Any]:
    """Clear voiceprints across both `awnix-fairy-voice` and `aither-hello` (preserving face templates)."""
    target_user = (user or getpass.getuser()).strip()
    fairy_path = Path(fairy_profile_path) if fairy_profile_path is not None else default_fairy_profile_path()
    hello_dir = Path(hello_store_dir) if hello_store_dir is not None else default_storage_dir()

    fairy_removed = False
    if reset_fairy and fairy_path.is_file():
        fairy_path.unlink(missing_ok=True)
        fairy_removed = True

    hello_removed = 0
    if reset_hello and (hello_dir / "store.json").is_file():
        try:
            hello_removed = EmbeddingStore(hello_dir).remove_templates(target_user, "voice")
        except Exception as exc:
            return {
                "ok": False,
                "user": target_user,
                "fairy_removed": fairy_removed,
                "hello_removed": 0,
                "error": f"hello_reset_failed:{exc}",
            }

    sys_sync: Dict[str, Any] = {"ok": False, "synced": False, "skipped": True}
    do_sys_sync, sys_dir = _should_auto_sync_system_vault(hello_store_dir, system_vault_dir)
    if sync_system and reset_hello and (hello_dir / "store.json").is_file() and do_sys_sync:
        sys_sync = sync_user_vault_to_system(
            target_user,
            hello_dir,
            sys_dir,
            non_interactive=True,
            preserve_modalities=("face",),
        )

    return {
        "ok": True,
        "user": target_user,
        "fairy_removed": fairy_removed,
        "hello_removed": hello_removed,
        "system_vault_synced": bool(sys_sync.get("synced")),
        "system_sync": sys_sync,
    }


def import_existing_fairy_profile_status(
    user: Optional[str] = None,
    *,
    hello_store_dir: Optional[Path] = None,
    fairy_profile_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Report unification status between `awnix-fairy-voice` and `aither-hello` voiceprint stores."""
    target_user = (user or getpass.getuser()).strip()
    fairy_path = Path(fairy_profile_path) if fairy_profile_path is not None else default_fairy_profile_path()
    hello_dir = Path(hello_store_dir) if hello_store_dir is not None else default_storage_dir()

    fairy_enrolled = False
    fairy_samples_count = 0
    fairy_dim = 0
    fairy_updated_at = ""
    if fairy_path.is_file():
        try:
            doc = json.loads(fairy_path.read_text(encoding="utf-8", errors="replace"))
            centroid = doc.get("centroid") if isinstance(doc, dict) else None
            if isinstance(centroid, list) and len(centroid) >= 12:
                fairy_enrolled = True
                fairy_dim = len(centroid)
                fairy_samples_count = int(doc.get("samples_count") or len(doc.get("samples") or []) or 1)
                fairy_updated_at = str(doc.get("updated_at") or "")
        except Exception:
            pass

    hello_voice_count = 0
    hello_face_count = 0
    hello_backends: List[str] = []
    if (hello_dir / "store.json").is_file():
        try:
            summary = EmbeddingStore(hello_dir).user_summary(target_user)
            hello_voice_count = int(summary.get("voice_count") or 0)
            hello_face_count = int(summary.get("face_count") or 0)
            for tmpl in summary.get("voice_templates") or []:
                if isinstance(tmpl, dict):
                    b = str((tmpl.get("meta") or {}).get("backend") or "")
                    if b and b not in hello_backends:
                        hello_backends.append(b)
        except Exception:
            pass

    hello_voice_enrolled = hello_voice_count > 0
    unified = bool(fairy_enrolled and hello_voice_enrolled)
    needs_re_enroll_for_hello = bool(fairy_enrolled and not hello_voice_enrolled)
    needs_re_enroll_for_fairy = bool(hello_voice_enrolled and not fairy_enrolled)

    if unified:
        status = "unified"
        summary_text = "Unified voice profile active for Fairy Voice and Aither Hello."
    elif needs_re_enroll_for_hello:
        status = "fairy_only"
        summary_text = "Fairy Voice profile exists; record once in Hello to unify both stores."
    elif needs_re_enroll_for_fairy:
        status = "hello_only"
        summary_text = "Aither Hello voiceprint exists; record once to unify Fairy Voice."
    else:
        status = "not_enrolled"
        summary_text = "No voice profile enrolled yet; one recording sets up both Fairy and Hello."

    return {
        "ok": True,
        "user": target_user,
        "status": status,
        "unified": unified,
        "fairy_enrolled": fairy_enrolled,
        "fairy_samples_count": fairy_samples_count,
        "fairy_dim": fairy_dim,
        "fairy_updated_at": fairy_updated_at,
        "fairy_profile_path": str(fairy_path),
        "hello_voice_enrolled": hello_voice_enrolled,
        "hello_voice_count": hello_voice_count,
        "hello_face_count": hello_face_count,
        "hello_backends": hello_backends,
        "hello_store_dir": str(hello_dir),
        "needs_re_enroll_for_hello": needs_re_enroll_for_hello,
        "needs_re_enroll_for_fairy": needs_re_enroll_for_fairy,
        "summary": summary_text,
    }


def _main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="awnix_hello_sync", description="Aither Hello system vault sync helper")
    parser.add_argument("--internal-merge-system-vault", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--system-vault", default=str(SYSTEM_VAULT_DIR))
    args = parser.parse_args(argv)

    if args.internal_merge_system_vault:
        raw = sys.stdin.read()
        try:
            doc = json.loads(raw)
            if not isinstance(doc, dict) or not isinstance(doc.get("user"), str) or not isinstance(doc.get("entry"), dict):
                print(json.dumps({"ok": False, "synced": False, "error": "invalid_merge_payload"}))
                return 1
            preserve = doc.get("preserve_modalities") if isinstance(doc.get("preserve_modalities"), list) else ()
            res = _merge_sanitized_entry_into_system_vault(
                doc["user"],
                doc["entry"],
                Path(args.system_vault),
                preserve_modalities=preserve,
            )
            print(json.dumps(res, ensure_ascii=False))
            return 0 if res.get("ok") else 1
        except Exception as exc:
            print(json.dumps({"ok": False, "synced": False, "error": str(exc)}))
            return 1

    print(json.dumps(system_daemon_status(), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
