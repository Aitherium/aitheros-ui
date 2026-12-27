#!/usr/bin/env python3
"""awnix_extensions — Canonical Declarative OS Extension Registry, Hyprland Rule Compiler & Transactional Installer.

Single source of truth for AitherOS / awnix extensions:
- User registry:    ~/.local/share/awnix/extensions/<id>/extension.json
- Bundled defaults: <module_dir>/extensions/*.extension.json (read-only fallback)
- Compiled rules:   ~/.config/hypr/conf.d/95-awnix-extensions.conf
- Desktop entries:  ~/.local/share/applications/awnix-ext-<id>.desktop
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union


SCHEMA_VERSION = 1

VALID_ROLES = ("app", "utility", "hud", "panel", "service")
VALID_RUNTIMES = ("web-host", "electron-pane", "gtk4", "binary", "webapp")

EXT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,48}$")
SAFE_CLASS_RE = re.compile(r"^[A-Za-z0-9._:@/-]{2,128}$")
SAFE_CMD_RE = re.compile(r"^[A-Za-z0-9._/+@-]{1,128}$")
SAFE_PYMOD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")
SAFE_CAP_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,63}$")
SAFE_MIME_RE = re.compile(r"^[a-z0-9!#$&^_.+-]+/[a-z0-9!#$&^_.+-]+$", re.IGNORECASE)
SAFE_CATEGORY_RE = re.compile(r"^[A-Za-z0-9-]+$")
SAFE_KEY_ID_RE = re.compile(r"^[A-Za-z0-9._:@/-]{4,128}$")
SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
ED25519_PUBKEY_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
PROVENANCE_KEYS = frozenset({"signer", "key_id", "sha256", "sig_file"})
DEFAULT_SIG_FILE = "awseal.json"

# Bare localhost Chromium --app classes that collide across unrelated local apps.
_BARE_LOCALHOST_CLASS_RE = re.compile(
    r"^chrome-(?:127\.0\.0\.1|localhost|\[::1\]|::1|0\.0\.0\.0)(?:_[0-9]+)?__?(?:-default)?$",
    re.IGNORECASE,
)

# Overly broad desktop classes that no single extension may ever hijack.
_FORBIDDEN_GENERIC_CLASSES = frozenset(
    {
        "chromium",
        "chromium-browser",
        "google-chrome",
        "brave-browser",
        "firefox",
        "desk",
        "electron",
        "kitty",
        "alacritty",
        "foot",
        "ghostty",
        "*",
        ".*",
    }
)

_DANGEROUS_URL_SCHEMES = frozenset({"javascript", "data", "vbscript", "file", "about", "blob"})
_SHELL_INJECTION_TOKENS = (";", "&&", "||", "|", "`", "$(", "\n", "\r", "\x00")


def _resolve_home(home: Optional[Union[str, Path]] = None) -> Path:
    if home is not None:
        return Path(home).expanduser()
    return Path.home()


def default_bundled_dir() -> Path:
    return Path(__file__).resolve().parent / "extensions"


def extensions_dir(home: Optional[Union[str, Path]] = None) -> Path:
    return _resolve_home(home) / ".local" / "share" / "awnix" / "extensions"


def extension_manifest_path(ext_id: str, home: Optional[Union[str, Path]] = None) -> Path:
    return extensions_dir(home) / ext_id / "extension.json"


def hypr_rules_path(home: Optional[Union[str, Path]] = None) -> Path:
    return _resolve_home(home) / ".config" / "hypr" / "conf.d" / "95-awnix-extensions.conf"


def applications_dir(home: Optional[Union[str, Path]] = None) -> Path:
    return _resolve_home(home) / ".local" / "share" / "applications"


def desktop_entry_path(ext_id: str, home: Optional[Union[str, Path]] = None) -> Path:
    return applications_dir(home) / f"awnix-ext-{ext_id}.desktop"


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_strict_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _has_path_traversal(text: str) -> bool:
    if "\x00" in text or "\n" in text or "\r" in text:
        return True
    normalized = text.replace("\\", "/")
    for token in normalized.split():
        parts = token.split("/")
        if ".." in parts:
            return True
    return False


def _validate_class_name(cls_name: Any, field_name: str) -> Tuple[Optional[str], List[str]]:
    errors: List[str] = []
    if not isinstance(cls_name, str) or not cls_name.strip():
        return None, [f"{field_name} must be a non-empty string"]
    c = cls_name.strip()
    if "\n" in c or "\r" in c or "\x00" in c:
        return None, [f"{field_name} contains forbidden control characters"]
    if _BARE_LOCALHOST_CLASS_RE.match(c):
        return None, [
            f"{field_name} '{c}' collides with bare localhost Chromium app_id "
            "(use a scoped path like chrome-127.0.0.1__ext_<id>-Default)"
        ]
    if c.lower() in _FORBIDDEN_GENERIC_CLASSES:
        return None, [f"{field_name} '{c}' is a reserved/generic window class and cannot be claimed"]
    if ".." in c or not SAFE_CLASS_RE.match(c):
        return None, [f"{field_name} '{c}' contains unsafe or invalid characters"]
    return c, errors


def derive_app_id(ext_id: str, runtime: str) -> str:
    if runtime == "web-host":
        return f"chrome-127.0.0.1__ext_{ext_id}-Default"
    if runtime == "webapp":
        return f"awnix-app-{ext_id}"
    return f"awnix-ext-{ext_id}"


def _validate_entry(entry: Any, runtime: str) -> Tuple[Optional[str], List[str]]:
    if not isinstance(entry, str) or not entry.strip():
        return None, ["entry must be a non-empty string"]
    val = entry.strip()
    if "\x00" in val or "\n" in val or "\r" in val:
        return None, ["entry contains forbidden control characters"]

    is_url = "://" in val
    if is_url:
        scheme = val.split("://", 1)[0].lower()
        if scheme in _DANGEROUS_URL_SCHEMES or scheme not in ("http", "https"):
            return None, [f"entry URL has disallowed scheme '{scheme}'"]
        if any(ch in val for ch in (" ", "\t", "`", "$(")):
            return None, ["entry URL contains whitespace or shell expansion tokens"]
        return val, []

    # Check schemes without '://' like javascript:alert(1) or data:text/html
    if ":" in val and not val.startswith(("/", "~", "./")):
        maybe_scheme = val.split(":", 1)[0].lower()
        if maybe_scheme in _DANGEROUS_URL_SCHEMES:
            return None, [f"entry has disallowed URI scheme '{maybe_scheme}'"]

    if _has_path_traversal(val):
        return None, ["entry contains unsafe path traversal ('..')"]

    for tok in _SHELL_INJECTION_TOKENS:
        if tok in val:
            return None, [f"entry contains disallowed shell metacharacter '{tok}'"]

    try:
        tokens = shlex.split(val)
    except ValueError as exc:
        return None, [f"entry has invalid shell quoting: {exc}"]
    if not tokens:
        return None, ["entry cannot be empty"]
    for tok in tokens:
        if _has_path_traversal(tok):
            return None, [f"entry token '{tok}' contains unsafe path traversal ('..')"]

    if runtime == "webapp" and not is_url and tokens[0] not in ("awnix-open-app", "chromium-browser", "chromium"):
        # Allow explicit URLs or awnix-open-app invocations for webapp runtime
        if not tokens[0].endswith("/awnix-open-app"):
            return None, ["webapp entry must be an http(s) URL or awnix-open-app invocation"]

    return val, []


def _is_safe_rel_sig_file(sig_file: str) -> bool:
    s = str(sig_file or "").strip()
    if not s or len(s) > 128:
        return False
    if "\x00" in s or "\n" in s or "\r" in s or "\\" in s:
        return False
    if s.startswith(("/", "~")):
        return False
    parts = s.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return False
    return True


def _validate_provenance(raw_prov: Any) -> Tuple[Optional[Dict[str, str]], List[str]]:
    errors: List[str] = []
    if not isinstance(raw_prov, Mapping):
        return None, ["provenance must be an object"]
    extra_keys = sorted(set(raw_prov.keys()) - PROVENANCE_KEYS)
    if extra_keys:
        errors.append(f"provenance contains unsupported keys: {', '.join(extra_keys)}")

    prov_norm: Dict[str, str] = {}
    if "signer" in raw_prov and raw_prov["signer"] is not None:
        signer = raw_prov["signer"]
        if (
            not isinstance(signer, str)
            or not signer.strip()
            or len(signer.strip()) > 128
            or "\n" in signer
            or "\r" in signer
            or "\x00" in signer
        ):
            errors.append("provenance.signer must be a non-empty single-line string (<= 128 chars)")
        else:
            prov_norm["signer"] = signer.strip()

    if "key_id" in raw_prov and raw_prov["key_id"] is not None:
        key_id = raw_prov["key_id"]
        if not isinstance(key_id, str) or not SAFE_KEY_ID_RE.match(key_id.strip()):
            errors.append("provenance.key_id must be a safe key identifier (4-128 chars)")
        else:
            prov_norm["key_id"] = key_id.strip()

    if "sha256" in raw_prov and raw_prov["sha256"] is not None:
        sha = raw_prov["sha256"]
        if not isinstance(sha, str) or not SHA256_HEX_RE.match(sha.strip()):
            errors.append("provenance.sha256 must be a 64-character hex SHA-256 digest")
        else:
            prov_norm["sha256"] = sha.strip().lower()

    if "sig_file" in raw_prov and raw_prov["sig_file"] is not None:
        sig_file = raw_prov["sig_file"]
        if not isinstance(sig_file, str) or not _is_safe_rel_sig_file(sig_file):
            errors.append("provenance.sig_file must be a safe relative file path without traversal")
        else:
            prov_norm["sig_file"] = sig_file.strip()

    if errors:
        return None, errors
    return prov_norm, []


def validate_manifest(data: Any) -> Tuple[bool, List[str], Optional[Dict[str, Any]]]:
    """Strictly validate and normalize an AitherOS extension manifest (schema: 1).

    Returns (ok, errors, normalized_manifest_or_None).
    """
    errors: List[str] = []
    if not isinstance(data, Mapping):
        return False, ["manifest must be a JSON object"], None

    schema = data.get("schema")
    if not _is_strict_int(schema) or schema != SCHEMA_VERSION:
        errors.append(f"schema must be integer {SCHEMA_VERSION}")

    raw_id = data.get("id")
    ext_id = ""
    if not isinstance(raw_id, str) or not EXT_ID_RE.match(raw_id):
        errors.append("id must match ^[a-z0-9][a-z0-9-]{1,48}$")
    else:
        ext_id = raw_id

    raw_name = data.get("name")
    name = ""
    if not isinstance(raw_name, str) or not raw_name.strip():
        errors.append("name must be a non-empty string")
    else:
        name = raw_name.strip()
        if "\n" in name or "\r" in name or "\x00" in name:
            errors.append("name contains forbidden control characters")
        elif len(name) > 120:
            errors.append("name exceeds 120 characters")

    raw_role = data.get("role", "app")
    if not isinstance(raw_role, str) or raw_role not in VALID_ROLES:
        errors.append(f"role must be one of: {', '.join(VALID_ROLES)}")
        role = "app"
    else:
        role = raw_role

    raw_runtime = data.get("runtime")
    if not isinstance(raw_runtime, str) or raw_runtime not in VALID_RUNTIMES:
        errors.append(f"runtime must be one of: {', '.join(VALID_RUNTIMES)}")
        runtime = ""
    else:
        runtime = raw_runtime

    entry, entry_errs = _validate_entry(data.get("entry"), runtime or "binary")
    errors.extend(entry_errs)

    raw_app_id = data.get("app_id")
    app_id: str = ""
    if raw_app_id is None or (isinstance(raw_app_id, str) and not raw_app_id.strip()):
        if ext_id and runtime:
            app_id = derive_app_id(ext_id, runtime)
    else:
        checked_id, cls_errs = _validate_class_name(raw_app_id, "app_id")
        if cls_errs:
            errors.extend(cls_errs)
        elif checked_id:
            app_id = checked_id

    raw_alts = data.get("alt_classes", [])
    alt_classes: List[str] = []
    if not isinstance(raw_alts, list):
        errors.append("alt_classes must be a list of strings")
    else:
        seen_alts = {app_id.lower()} if app_id else set()
        for idx, item in enumerate(raw_alts):
            checked, c_errs = _validate_class_name(item, f"alt_classes[{idx}]")
            if c_errs:
                errors.extend(c_errs)
            elif checked and checked.lower() not in seen_alts:
                seen_alts.add(checked.lower())
                alt_classes.append(checked)

    # Window geometry & styling spec
    raw_window = data.get("window", {})
    if raw_window is None:
        raw_window = {}
    window_norm: Dict[str, Any] = {}
    if not isinstance(raw_window, Mapping):
        errors.append("window must be an object")
    else:
        default_float = role in ("utility", "hud", "panel")
        floating = raw_window.get("floating", default_float)
        if not isinstance(floating, bool):
            errors.append("window.floating must be a boolean")
            floating = default_float

        center_default = bool(floating and role in ("app", "utility"))
        center = raw_window.get("center", center_default)
        if not isinstance(center, bool):
            errors.append("window.center must be a boolean")
            center = center_default

        default_border = 0 if role in ("hud", "panel") else 1
        bordersize = raw_window.get("bordersize", default_border)
        if bordersize is not None:
            if not _is_strict_int(bordersize) or not (0 <= bordersize <= 16):
                errors.append("window.bordersize must be an integer between 0 and 16")
                bordersize = default_border

        opacity = raw_window.get("opacity", 1.0)
        if opacity is not None:
            if not _is_strict_number(opacity) or not (0.1 <= float(opacity) <= 1.0):
                errors.append("window.opacity must be a number between 0.1 and 1.0")
                opacity = 1.0
            else:
                opacity = round(float(opacity), 3)

        min_allowed_w = 320 if role == "app" else 64
        min_allowed_h = 240 if role == "app" else 32

        width = raw_window.get("width")
        if width is not None:
            if not _is_strict_int(width) or not (min_allowed_w <= width <= 7680):
                errors.append(f"window.width must be an integer between {min_allowed_w} and 7680")
                width = None

        height = raw_window.get("height")
        if height is not None:
            if not _is_strict_int(height) or not (min_allowed_h <= height <= 4320):
                errors.append(f"window.height must be an integer between {min_allowed_h} and 4320")
                height = None

        if (width is None) != (height is None):
            errors.append("window.width and window.height must either both be set or both be omitted")

        min_width = raw_window.get("min_width")
        if min_width is not None:
            if not _is_strict_int(min_width) or not (64 <= min_width <= 7680):
                errors.append("window.min_width must be an integer between 64 and 7680")
                min_width = None

        min_height = raw_window.get("min_height")
        if min_height is not None:
            if not _is_strict_int(min_height) or not (32 <= min_height <= 4320):
                errors.append("window.min_height must be an integer between 32 and 4320")
                min_height = None

        if (min_width is None) != (min_height is None):
            errors.append("window.min_width and window.min_height must either both be set or both be omitted")

        if width is not None and min_width is not None and min_width > width:
            errors.append("window.min_width cannot exceed window.width")
        if height is not None and min_height is not None and min_height > height:
            errors.append("window.min_height cannot exceed window.height")

        window_norm = {
            "floating": floating,
            "width": width,
            "height": height,
            "min_width": min_width,
            "min_height": min_height,
            "center": center,
            "opacity": opacity,
            "bordersize": bordersize,
        }

    single_instance = data.get("single_instance", True)
    if not isinstance(single_instance, bool):
        errors.append("single_instance must be a boolean")
        single_instance = True

    raw_caps = data.get("capabilities", [])
    capabilities: List[str] = []
    if not isinstance(raw_caps, list):
        errors.append("capabilities must be a list of strings")
    else:
        seen_caps = set()
        for idx, cap in enumerate(raw_caps):
            if not isinstance(cap, str) or not SAFE_CAP_RE.match(cap.strip()):
                errors.append(f"capabilities[{idx}] must be a lowercase capability token")
            else:
                c = cap.strip()
                if c not in seen_caps:
                    seen_caps.add(c)
                    capabilities.append(c)

    raw_reqs = data.get("requires", [])
    requires: List[Dict[str, str]] = []
    if not isinstance(raw_reqs, list):
        errors.append("requires must be a list of requirement objects")
    else:
        for idx, req in enumerate(raw_reqs):
            if not isinstance(req, Mapping):
                errors.append(f"requires[{idx}] must be an object with 'cmd' or 'python_module'")
                continue
            has_cmd = "cmd" in req
            has_mod = "python_module" in req
            if has_cmd == has_mod or set(req.keys()) - {"cmd", "python_module"}:
                errors.append(f"requires[{idx}] must contain exactly one of 'cmd' or 'python_module'")
                continue
            if has_cmd:
                cmd_val = req["cmd"]
                if (
                    not isinstance(cmd_val, str)
                    or not SAFE_CMD_RE.match(cmd_val.strip())
                    or _has_path_traversal(cmd_val)
                ):
                    errors.append(f"requires[{idx}].cmd '{cmd_val}' is invalid or unsafe")
                else:
                    requires.append({"cmd": cmd_val.strip()})
            else:
                mod_val = req["python_module"]
                if not isinstance(mod_val, str) or not SAFE_PYMOD_RE.match(mod_val.strip()):
                    errors.append(f"requires[{idx}].python_module '{mod_val}' is invalid")
                else:
                    requires.append({"python_module": mod_val.strip()})

    raw_smoke = data.get("smoke_cmd")
    smoke_cmd: Optional[List[str]] = None
    if raw_smoke is not None:
        if not isinstance(raw_smoke, list) or not raw_smoke:
            errors.append("smoke_cmd must be a non-empty list of strings when provided")
        else:
            cleaned_smoke: List[str] = []
            for idx, arg in enumerate(raw_smoke):
                if not isinstance(arg, str) or not arg:
                    errors.append(f"smoke_cmd[{idx}] must be a non-empty string")
                    continue
                if "\x00" in arg or "\n" in arg or "\r" in arg:
                    errors.append(f"smoke_cmd[{idx}] contains forbidden control characters")
                    continue
                if idx == 0 and _has_path_traversal(arg):
                    errors.append("smoke_cmd[0] contains unsafe path traversal ('..')")
                    continue
                cleaned_smoke.append(arg)
            if len(cleaned_smoke) == len(raw_smoke):
                smoke_cmd = cleaned_smoke

    raw_de = data.get("desktop_entry", {})
    if raw_de is None:
        raw_de = {}
    desktop_norm: Dict[str, Any] = {}
    if not isinstance(raw_de, Mapping):
        errors.append("desktop_entry must be an object")
    else:
        default_cats = ["Network", "WebApp"] if runtime == "webapp" else ["Utility"]
        raw_cats = raw_de.get("categories", default_cats)
        cats: List[str] = []
        if not isinstance(raw_cats, list):
            errors.append("desktop_entry.categories must be a list of strings")
        else:
            for idx, cat in enumerate(raw_cats):
                if not isinstance(cat, str) or not SAFE_CATEGORY_RE.match(cat.strip()):
                    errors.append(f"desktop_entry.categories[{idx}] is invalid")
                else:
                    cats.append(cat.strip())

        terminal = raw_de.get("terminal", False)
        if not isinstance(terminal, bool):
            errors.append("desktop_entry.terminal must be a boolean")
            terminal = False

        icon = raw_de.get("icon", "applications-other")
        if not isinstance(icon, str) or not icon.strip():
            errors.append("desktop_entry.icon must be a non-empty string")
            icon = "applications-other"
        else:
            icon = icon.strip()
            if _has_path_traversal(icon):
                errors.append("desktop_entry.icon contains unsafe path traversal or control characters")

        raw_mimes = raw_de.get("mime_types", [])
        mimes: List[str] = []
        if not isinstance(raw_mimes, list):
            errors.append("desktop_entry.mime_types must be a list of MIME type strings")
        else:
            for idx, mt in enumerate(raw_mimes):
                if not isinstance(mt, str) or not SAFE_MIME_RE.match(mt.strip()):
                    errors.append(f"desktop_entry.mime_types[{idx}] '{mt}' is not a valid MIME type")
                else:
                    mimes.append(mt.strip())

        comment = raw_de.get("comment", "")
        if comment is None:
            comment = ""
        if not isinstance(comment, str) or "\n" in comment or "\r" in comment or "\x00" in comment:
            errors.append("desktop_entry.comment must be a single-line string")
            comment = ""

        generic_name = raw_de.get("generic_name", "")
        if generic_name is None:
            generic_name = ""
        if not isinstance(generic_name, str) or "\n" in generic_name or "\r" in generic_name or "\x00" in generic_name:
            errors.append("desktop_entry.generic_name must be a single-line string")
            generic_name = ""

        no_display_default = role in ("service", "hud", "panel")
        no_display = raw_de.get("no_display", no_display_default)
        if not isinstance(no_display, bool):
            errors.append("desktop_entry.no_display must be a boolean")
            no_display = no_display_default

        desktop_norm = {
            "categories": cats or default_cats,
            "terminal": terminal,
            "icon": icon,
            "mime_types": mimes,
            "comment": comment.strip(),
            "generic_name": generic_name.strip(),
            "no_display": no_display,
        }

    raw_pack = data.get("pack")
    pack_norm: Optional[str] = None
    if raw_pack is not None:
        if not isinstance(raw_pack, str) or not EXT_ID_RE.match(raw_pack.strip()):
            errors.append("pack must match ^[a-z0-9][a-z0-9-]{1,48}$ when provided")
        else:
            pack_norm = raw_pack.strip()

    raw_wm = data.get("wm")
    wm_norm: Optional[Dict[str, bool]] = None
    if raw_wm is not None:
        if not isinstance(raw_wm, Mapping):
            errors.append("wm must be an object when provided")
        else:
            allowed_wm_keys = {"manageable", "stageable", "minimizable", "closable"}
            extra_wm = sorted(set(raw_wm.keys()) - allowed_wm_keys)
            if extra_wm:
                errors.append(f"wm contains unsupported keys: {', '.join(extra_wm)}")
            else:
                wm_clean: Dict[str, bool] = {}
                for wk, wv in raw_wm.items():
                    if not isinstance(wv, bool):
                        errors.append(f"wm.{wk} must be a boolean")
                    else:
                        wm_clean[str(wk)] = wv
                if wm_clean:
                    wm_norm = wm_clean

    raw_prov = data.get("provenance")
    prov_norm: Optional[Dict[str, str]] = None
    if raw_prov is not None:
        prov_norm, prov_errs = _validate_provenance(raw_prov)
        errors.extend(prov_errs)

    if errors:
        return False, errors, None

    normalized: Dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "id": ext_id,
        "name": name,
        "role": role,
        "runtime": runtime,
        "entry": entry,
        "app_id": app_id,
        "alt_classes": alt_classes,
        "window": window_norm,
        "single_instance": single_instance,
        "capabilities": capabilities,
        "requires": requires,
        "smoke_cmd": smoke_cmd,
        "desktop_entry": desktop_norm,
    }
    if pack_norm is not None:
        normalized["pack"] = pack_norm
    if wm_norm is not None:
        normalized["wm"] = wm_norm
    if prov_norm is not None:
        normalized["provenance"] = prov_norm
    return True, [], normalized


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    clean_text = text.replace("\r\n", "\n").replace("\r", "\n")
    tmp = path.parent / f".{path.name}.tmp.{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(clean_text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.tmp.{os.getpid()}"
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _hypr_env() -> Dict[str, str]:
    env = dict(os.environ)
    rt = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    env["XDG_RUNTIME_DIR"] = rt
    if not env.get("WAYLAND_DISPLAY"):
        try:
            for cand in sorted(Path(rt).glob("wayland-*")):
                if not cand.name.endswith(".lock"):
                    env["WAYLAND_DISPLAY"] = cand.name
                    break
        except OSError:
            pass
    if not env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        hd = Path(rt) / "hypr"
        if hd.is_dir():
            try:
                for cand in sorted(hd.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
                    if cand.is_dir() and (cand / ".socket.sock").exists():
                        env["HYPRLAND_INSTANCE_SIGNATURE"] = cand.name
                        break
            except OSError:
                pass
    lb = str(Path.home() / ".local/bin")
    if lb not in env.get("PATH", "").split(os.pathsep):
        env["PATH"] = f"{lb}:{env.get('PATH', '/usr/local/bin:/usr/bin:/bin')}"
    return env


def _command_search_path() -> str:
    parts: List[str] = []
    local_bin = str(Path.home() / ".local" / "bin")
    sibling_dir = str(Path(__file__).resolve().parent)
    for p in (local_bin, sibling_dir):
        if p and p not in parts:
            parts.append(p)
    env_path = os.environ.get("PATH", "")
    if env_path:
        for p in env_path.split(os.pathsep):
            if p and p not in parts:
                parts.append(p)
    return os.pathsep.join(parts)


def reload_hyprland() -> bool:
    """Best-effort reload of Hyprland configuration."""
    env = _hypr_env()
    if not env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return False
    hyprctl = shutil.which("hyprctl", path=env.get("PATH"))
    if not hyprctl:
        return False
    try:
        res = subprocess.run(
            [hyprctl, "reload"],
            env=env,
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
        return res.returncode == 0
    except Exception:
        return False


def _load_manifest_file(path: Path) -> Optional[Dict[str, Any]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    ok, _errs, norm = validate_manifest(raw)
    if not ok or norm is None:
        return None
    return norm


def _resolve_manifest_path(
    ext_id: str,
    home: Optional[Union[str, Path]] = None,
    *,
    include_bundled: bool = True,
    bundled_dir: Optional[Union[str, Path]] = None,
) -> Tuple[Optional[Path], Optional[str]]:
    """Resolve the on-disk manifest path and source ('user' or 'bundled') for an extension id."""
    if not isinstance(ext_id, str) or not EXT_ID_RE.match(ext_id):
        return None, None

    user_mf = extension_manifest_path(ext_id, home)
    if user_mf.is_file():
        return user_mf, "user"

    if include_bundled:
        bdir = Path(bundled_dir) if bundled_dir is not None else default_bundled_dir()
        bundled_flat = bdir / f"{ext_id}.extension.json"
        if bundled_flat.is_file():
            return bundled_flat, "bundled"
        bundled_nested = bdir / ext_id / "extension.json"
        if bundled_nested.is_file():
            return bundled_nested, "bundled"
        if bdir.is_dir():
            for mf in sorted(bdir.glob("*.extension.json")):
                norm = _load_manifest_file(mf)
                if norm is not None and norm["id"] == ext_id:
                    return mf, "bundled"
            for mf in sorted(bdir.glob("*/extension.json")):
                norm = _load_manifest_file(mf)
                if norm is not None and norm["id"] == ext_id:
                    return mf, "bundled"
    return None, None


def list_extensions(
    home: Optional[Union[str, Path]] = None,
    *,
    include_bundled: bool = True,
    bundled_dir: Optional[Union[str, Path]] = None,
) -> List[Dict[str, Any]]:
    """Return normalized extension manifests sorted deterministically by id.

    User-registered manifests under ~/.local/share/awnix/extensions/<id>/extension.json
    override read-only bundled defaults with the same id.
    """
    by_id: Dict[str, Dict[str, Any]] = {}

    if include_bundled:
        bdir = Path(bundled_dir) if bundled_dir is not None else default_bundled_dir()
        if bdir.is_dir():
            for mf in sorted(bdir.glob("*.extension.json")):
                norm = _load_manifest_file(mf)
                if norm is not None:
                    by_id[norm["id"]] = norm
            for mf in sorted(bdir.glob("*/extension.json")):
                norm = _load_manifest_file(mf)
                if norm is not None:
                    by_id[norm["id"]] = norm

    udir = extensions_dir(home)
    if udir.is_dir():
        for mf in sorted(udir.glob("*/extension.json")):
            norm = _load_manifest_file(mf)
            if norm is not None:
                by_id[norm["id"]] = norm

    return [by_id[k] for k in sorted(by_id.keys())]


def get_extension(
    ext_id: str,
    home: Optional[Union[str, Path]] = None,
    *,
    include_bundled: bool = True,
    bundled_dir: Optional[Union[str, Path]] = None,
) -> Optional[Dict[str, Any]]:
    mf_path, _source = _resolve_manifest_path(
        ext_id,
        home=home,
        include_bundled=include_bundled,
        bundled_dir=bundled_dir,
    )
    if mf_path is None:
        return None
    return _load_manifest_file(mf_path)


_HYPR_REGEX_META_RE = re.compile(r"([\\.^$*+?()\[\]{}|])")


def _escape_hypr_regex(literal: str) -> str:
    """Escape only true RE2/ERE metacharacters so Hyprland never sees invalid \\- escapes."""
    return _HYPR_REGEX_META_RE.sub(r"\\\1", literal)


def _format_opacity(val: float) -> str:
    s = f"{float(val):.2f}".rstrip("0")
    if s.endswith("."):
        s += "0"
    return s


def render_extension_hypr_rules(manifest: Mapping[str, Any]) -> List[str]:
    """Render deterministic scoped Hyprland windowrulev2 lines for a single normalized manifest."""
    ext_id = str(manifest["id"])
    name = str(manifest["name"])
    role = str(manifest["role"])
    runtime = str(manifest["runtime"])

    lines: List[str] = [f"# Extension: {ext_id} ({name}) [role={role}, runtime={runtime}]"]
    if role == "service":
        lines.append("# Headless service extension (no window rules)")
        return lines

    classes: List[str] = []
    app_id = str(manifest.get("app_id") or "").strip()
    if app_id:
        classes.append(app_id)
    for alt in manifest.get("alt_classes") or []:
        if alt and alt not in classes:
            classes.append(str(alt))
    if not classes:
        return lines

    escaped = "|".join(_escape_hypr_regex(c) for c in classes)
    matcher = f"class:^({escaped})$"
    win = manifest.get("window") or {}

    floating = bool(win.get("floating", role in ("utility", "hud", "panel")))
    if role in ("hud", "panel"):
        floating = True

    if floating:
        lines.append(f"windowrulev2 = float, {matcher}")

    if role == "hud":
        lines.append(f"windowrulev2 = pin, {matcher}")
        lines.append(f"windowrulev2 = noinitialfocus, {matcher}")
        lines.append(f"windowrulev2 = noshadow, {matcher}")
        lines.append(f"windowrulev2 = noanim, {matcher}")
    elif role == "panel":
        lines.append(f"windowrulev2 = pin, {matcher}")
        lines.append(f"windowrulev2 = noinitialfocus, {matcher}")
        lines.append(f"windowrulev2 = noshadow, {matcher}")
        lines.append(f"windowrulev2 = rounding 0, {matcher}")

    width = win.get("width")
    height = win.get("height")
    if floating and width is not None and height is not None:
        lines.append(f"windowrulev2 = size {int(width)} {int(height)}, {matcher}")

    min_w = win.get("min_width")
    min_h = win.get("min_height")
    if min_w is not None and min_h is not None:
        lines.append(f"windowrulev2 = minsize {int(min_w)} {int(min_h)}, {matcher}")

    if floating and win.get("center"):
        lines.append(f"windowrulev2 = center, {matcher}")

    bordersize = win.get("bordersize")
    if bordersize is not None:
        if int(bordersize) == 0:
            lines.append(f"windowrulev2 = noborder, {matcher}")
        else:
            lines.append(f"windowrulev2 = bordersize {int(bordersize)}, {matcher}")

    opacity = win.get("opacity")
    if opacity is not None:
        op_s = _format_opacity(float(opacity))
        lines.append(f"windowrulev2 = opacity {op_s} override {op_s} override, {matcher}")

    return lines


def compile_hypr_rules(
    home: Optional[Union[str, Path]] = None,
    *,
    reload: bool = False,
    include_bundled: bool = True,
    bundled_dir: Optional[Union[str, Path]] = None,
) -> Path:
    """Deterministically compile all registered extensions into 95-awnix-extensions.conf.

    Uses atomic .tmp -> os.replace with pure LF newlines.
    Reloads Hyprland when reload=True.
    """
    exts = list_extensions(home=home, include_bundled=include_bundled, bundled_dir=bundled_dir)
    header = [
        "# 95-awnix-extensions.conf — Compiled Hyprland window rules for AitherOS OS Extensions.",
        "# Auto-generated by awnix_extensions.compile_hypr_rules() — DO NOT EDIT MANUALLY.",
        "",
    ]
    body: List[str] = []
    for ext in exts:
        body.extend(render_extension_hypr_rules(ext))
        body.append("")

    if not exts:
        body.append("# No OS extensions registered.")
        body.append("")

    content = "\n".join(header + body).rstrip("\n") + "\n"
    out_path = hypr_rules_path(home)
    _atomic_write_text(out_path, content)

    if reload:
        reload_hyprland()
    return out_path


def build_launch_argv(manifest: Mapping[str, Any]) -> List[str]:
    """Build deterministic argv to launch an extension according to its runtime and entry."""
    ext_id = str(manifest["id"])
    name = str(manifest["name"])
    runtime = str(manifest["runtime"])
    entry = str(manifest["entry"]).strip()
    win = manifest.get("window") or {}

    if runtime == "web-host":
        is_url = entry.startswith(("http://", "https://"))
        expanded = Path(entry).expanduser()
        is_dir = (not is_url) and (
            entry.startswith(("/", "~", "./"))
            or entry.endswith("/")
            or expanded.is_dir()
        )
        if is_url or is_dir:
            argv = ["awnix-host", "--id", ext_id]
            if is_url:
                argv.extend(["--url", entry])
            else:
                argv.extend(["--dir", str(expanded)])
            argv.extend(["--title", name])
            if win.get("width") and win.get("height"):
                argv.extend(["--width", str(int(win["width"])), "--height", str(int(win["height"]))])
            return argv
        return shlex.split(entry)

    if runtime == "webapp":
        if entry.startswith(("http://", "https://")):
            slug = ext_id[len("webapp-") :] if ext_id.startswith("webapp-") else ext_id
            return ["awnix-open-app", entry, slug]
        return shlex.split(entry)

    return shlex.split(entry)


def _format_desktop_exec(argv: Sequence[str], mime_types: Sequence[str]) -> str:
    quoted = [shlex.quote(a) if any(ch in a for ch in " \t\"'&;?$()<>") else a for a in argv]
    cmd = " ".join(quoted)
    if mime_types and "%" not in cmd:
        cmd = f"{cmd} %U"
    return cmd


def generate_desktop_entry(
    manifest: Mapping[str, Any],
    home: Optional[Union[str, Path]] = None,
) -> Path:
    """Generate and atomically write ~/.local/share/applications/awnix-ext-<id>.desktop."""
    ok, errs, norm = validate_manifest(manifest)
    if not ok or norm is None:
        raise ValueError(f"Invalid extension manifest: {'; '.join(errs)}")

    ext_id = norm["id"]
    de = norm["desktop_entry"]
    argv = build_launch_argv(norm)
    exec_line = _format_desktop_exec(argv, de["mime_types"])

    lines: List[str] = [
        "[Desktop Entry]",
        "Type=Application",
        f"Name={norm['name']}",
    ]
    if de.get("generic_name"):
        lines.append(f"GenericName={de['generic_name']}")
    comment = de.get("comment") or f"AitherOS Extension ({ext_id})"
    lines.append(f"Comment={comment}")
    lines.append(f"Exec={exec_line}")
    lines.append(f"Icon={de['icon']}")
    lines.append(f"Terminal={'true' if de['terminal'] else 'false'}")
    lines.append("Categories=" + ";".join(de["categories"]) + ";")
    if de["mime_types"]:
        lines.append("MimeType=" + ";".join(de["mime_types"]) + ";")
    if norm.get("app_id"):
        lines.append(f"StartupWMClass={norm['app_id']}")
    notify = norm["role"] in ("app", "utility") and norm["runtime"] != "webapp"
    lines.append(f"StartupNotify={'true' if notify else 'false'}")
    if de.get("no_display"):
        lines.append("NoDisplay=true")
    lines.append(f"X-Awnix-Extension-Id={ext_id}")
    lines.append(f"X-Awnix-Extension-Role={norm['role']}")
    lines.append(f"X-Awnix-Extension-Runtime={norm['runtime']}")

    out_path = desktop_entry_path(ext_id, home)
    _atomic_write_text(out_path, "\n".join(lines) + "\n")
    return out_path


def _resolve_executable(cmd: str) -> Optional[str]:
    if not cmd:
        return None
    p = Path(cmd).expanduser()
    if "/" in cmd:
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
        return None
    return shutil.which(cmd, path=_command_search_path())


def preflight_extension(
    manifest: Mapping[str, Any],
    *,
    timeout_s: float = 8.0,
) -> Dict[str, Any]:
    """Verify every requires command/python_module exists and run smoke_cmd (timeout 8s)."""
    ok, errs, norm = validate_manifest(manifest)
    if not ok or norm is None:
        return {
            "ok": False,
            "id": str(manifest.get("id") if isinstance(manifest, Mapping) else ""),
            "checks": [],
            "errors": errs,
        }

    checks: List[Dict[str, Any]] = []
    errors: List[str] = []

    for req in norm["requires"]:
        if "cmd" in req:
            cmd = req["cmd"]
            resolved = _resolve_executable(cmd)
            passed = resolved is not None
            checks.append(
                {
                    "kind": "cmd",
                    "target": cmd,
                    "ok": passed,
                    "detail": resolved or f"command not found in PATH: {cmd}",
                }
            )
            if not passed:
                errors.append(f"missing required command: {cmd}")
        elif "python_module" in req:
            mod_name = req["python_module"]
            try:
                spec = importlib.util.find_spec(mod_name)
                passed = spec is not None
                detail = str(getattr(spec, "origin", "found")) if passed else f"module not found: {mod_name}"
            except Exception as exc:
                passed = False
                detail = f"module lookup error for {mod_name}: {exc}"
            checks.append(
                {
                    "kind": "python_module",
                    "target": mod_name,
                    "ok": passed,
                    "detail": detail,
                }
            )
            if not passed:
                errors.append(f"missing required python_module: {mod_name}")

    smoke_cmd = norm.get("smoke_cmd")
    if smoke_cmd:
        resolved_bin = _resolve_executable(smoke_cmd[0])
        if resolved_bin is None:
            checks.append(
                {
                    "kind": "smoke_cmd",
                    "target": " ".join(smoke_cmd),
                    "ok": False,
                    "detail": f"smoke_cmd executable not found: {smoke_cmd[0]}",
                }
            )
            errors.append(f"smoke_cmd executable not found: {smoke_cmd[0]}")
        else:
            argv = [resolved_bin] + list(smoke_cmd[1:])
            env = dict(os.environ)
            env["PATH"] = _command_search_path()
            try:
                proc = subprocess.run(
                    argv,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                    check=False,
                )
                passed = proc.returncode == 0
                out_snip = (proc.stdout or proc.stderr or "").strip()[:240]
                detail = out_snip if passed else f"exit {proc.returncode}: {out_snip or 'no output'}"
                checks.append(
                    {
                        "kind": "smoke_cmd",
                        "target": " ".join(smoke_cmd),
                        "ok": passed,
                        "detail": detail,
                    }
                )
                if not passed:
                    errors.append(f"smoke_cmd failed ({detail})")
            except subprocess.TimeoutExpired:
                detail = f"smoke_cmd timed out after {timeout_s:.1f}s"
                checks.append(
                    {
                        "kind": "smoke_cmd",
                        "target": " ".join(smoke_cmd),
                        "ok": False,
                        "detail": detail,
                    }
                )
                errors.append(detail)
            except OSError as exc:
                detail = f"smoke_cmd error: {exc}"
                checks.append(
                    {
                        "kind": "smoke_cmd",
                        "target": " ".join(smoke_cmd),
                        "ok": False,
                        "detail": detail,
                    }
                )
                errors.append(detail)

    return {
        "ok": len(errors) == 0,
        "id": norm["id"],
        "checks": checks,
        "errors": errors,
    }


def _run_live_wm_smoke(
    ext_id: str,
    *,
    home: Optional[Union[str, Path]] = None,
    timeout_s: float = 20.0,
) -> Dict[str, Any]:
    doctor_bin = _resolve_executable("awnix-doctor")
    if doctor_bin is None:
        return {"ok": False, "error": "awnix-doctor executable not found for --wm-smoke"}

    env = _hypr_env()
    if home is not None:
        env["HOME"] = str(_resolve_home(home))
    env["PATH"] = _command_search_path()

    argv = [doctor_bin, "--wm-smoke", "--ext", ext_id, "--json"]
    try:
        proc = subprocess.run(
            argv,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"awnix-doctor --wm-smoke timed out after {timeout_s:.1f}s"}
    except OSError as exc:
        return {"ok": False, "error": f"awnix-doctor --wm-smoke failed to launch: {exc}"}

    raw_out = (proc.stdout or "").strip()
    payload: Dict[str, Any] = {}
    if raw_out:
        try:
            loaded = json.loads(raw_out)
            if isinstance(loaded, dict):
                payload = loaded
        except Exception:
            payload = {"raw_output": raw_out[:400]}

    passed = proc.returncode == 0 and bool(payload.get("ok", False))
    if not passed and not payload.get("error"):
        err_tail = (proc.stderr or raw_out or f"exit {proc.returncode}").strip()[:300]
        payload["error"] = f"live WM smoke gate failed: {err_tail}"
    payload["ok"] = passed
    payload["returncode"] = proc.returncode
    return payload


def _snapshot_file(path: Path) -> Optional[bytes]:
    if path.is_file():
        return path.read_bytes()
    return None


def _restore_file(path: Path, snap: Optional[bytes]) -> None:
    if snap is not None:
        _atomic_write_bytes(path, snap)
    else:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def _load_manifest_input(manifest_or_path: Union[Mapping[str, Any], str, Path]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if isinstance(manifest_or_path, Mapping):
        return dict(manifest_or_path), None
    p = Path(manifest_or_path).expanduser()
    if not p.is_file():
        return None, f"Manifest file not found: {p}"
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        return None, f"Failed to parse manifest JSON ({p}): {exc}"
    if not isinstance(raw, dict):
        return None, f"Manifest root must be a JSON object ({p})"
    return raw, None


def _manifest_canonical_sha256(manifest: Mapping[str, Any]) -> str:
    """Compute canonical SHA-256 hex digest of a manifest excluding the provenance block."""
    body = {k: v for k, v in manifest.items() if k != "provenance"}
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def sign_extension(
    ext_id: str,
    *,
    home: Optional[Union[str, Path]] = None,
    key_path: Optional[Union[str, Path]] = None,
    signer: str = "",
) -> Dict[str, Any]:
    """Sign a user-installed extension directory with `awseal` Ed25519 provenance.

    Writes normalized `provenance` metadata into `extension.json` BEFORE invoking
    `awseal sign <dir>` so the resulting `awseal.json` seal covers the final
    manifest bytes verbatim. Rolls back cleanly on signing failure.
    """
    if not isinstance(ext_id, str) or not EXT_ID_RE.match(ext_id):
        return {"ok": False, "id": str(ext_id), "status": "invalid_id", "error": "Invalid extension id"}

    mf_path = extension_manifest_path(ext_id, home)
    if not mf_path.is_file():
        return {
            "ok": False,
            "id": ext_id,
            "status": "not_found",
            "error": f"Extension '{ext_id}' is not installed in user registry ({mf_path})",
        }

    raw, load_err = _load_manifest_input(mf_path)
    if load_err is not None or raw is None:
        return {"ok": False, "id": ext_id, "status": "invalid_manifest", "error": load_err or "Invalid manifest"}

    ok, errs, norm = validate_manifest(raw)
    if not ok or norm is None:
        return {"ok": False, "id": ext_id, "status": "invalid_manifest", "error": "; ".join(errs), "errors": errs}

    awseal_bin = shutil.which("awseal")
    if not awseal_bin:
        return {
            "ok": False,
            "id": ext_id,
            "status": "awseal_unavailable",
            "error": "awseal CLI not found in PATH",
        }

    env = dict(os.environ)
    if home is not None:
        env["HOME"] = str(_resolve_home(home))

    pubkey_cmd = [awseal_bin, "pubkey"]
    if key_path is not None:
        pubkey_cmd.extend(["--path", str(Path(key_path).expanduser())])
    try:
        pub_proc = subprocess.run(pubkey_cmd, env=env, capture_output=True, text=True, timeout=10.0, check=False)
    except (subprocess.TimeoutExpired, OSError) as exc:
        return {"ok": False, "id": ext_id, "status": "signing_failed", "error": f"awseal pubkey error: {exc}"}

    if pub_proc.returncode != 0:
        detail = (pub_proc.stderr or pub_proc.stdout or f"exit {pub_proc.returncode}").strip()[:240]
        return {
            "ok": False,
            "id": ext_id,
            "status": "signing_failed",
            "error": f"awseal pubkey failed: {detail}",
        }

    pub_lines = [ln.strip() for ln in (pub_proc.stdout or "").splitlines() if ln.strip()]
    key_id = pub_lines[-1].lower() if pub_lines else ""
    if not key_id or not SAFE_KEY_ID_RE.match(key_id):
        return {
            "ok": False,
            "id": ext_id,
            "status": "signing_failed",
            "error": f"awseal pubkey returned invalid public key: {key_id!r}",
        }

    manifest_sha = _manifest_canonical_sha256(norm)
    signer_val = (signer or "").strip() or f"awnix:{ext_id}"
    prov: Dict[str, str] = {
        "signer": signer_val,
        "key_id": key_id,
        "sha256": manifest_sha,
        "sig_file": DEFAULT_SIG_FILE,
    }
    signed_manifest = dict(norm)
    signed_manifest["provenance"] = prov

    ext_dir = mf_path.parent
    sig_path = ext_dir / DEFAULT_SIG_FILE
    snap_mf = _snapshot_file(mf_path)
    snap_sig = _snapshot_file(sig_path)

    try:
        _atomic_write_text(mf_path, json.dumps(signed_manifest, indent=2) + "\n")
        sign_cmd = [awseal_bin, "sign", str(ext_dir), "--subject", ext_id]
        if key_path is not None:
            sign_cmd.extend(["--key-path", str(Path(key_path).expanduser())])
        sign_proc = subprocess.run(sign_cmd, env=env, capture_output=True, text=True, timeout=15.0, check=False)
        if sign_proc.returncode != 0:
            _restore_file(mf_path, snap_mf)
            _restore_file(sig_path, snap_sig)
            detail = (sign_proc.stderr or sign_proc.stdout or f"exit {sign_proc.returncode}").strip()[:240]
            return {
                "ok": False,
                "id": ext_id,
                "status": "signing_failed",
                "error": f"awseal sign failed: {detail}",
            }
    except Exception as exc:
        _restore_file(mf_path, snap_mf)
        _restore_file(sig_path, snap_sig)
        return {"ok": False, "id": ext_id, "status": "signing_failed", "error": str(exc)}

    return {
        "ok": True,
        "id": ext_id,
        "status": "signed",
        "manifest_path": str(mf_path),
        "sig_path": str(sig_path),
        "provenance": prov,
    }


def _discover_extension_entries(
    home: Optional[Union[str, Path]] = None,
    *,
    include_bundled: bool = True,
    bundled_dir: Optional[Union[str, Path]] = None,
) -> List[Tuple[str, Path, str]]:
    """Return sorted ``(ext_id, manifest_path, source)`` entries including invalid files on disk."""
    entries: Dict[str, Tuple[Path, str]] = {}

    if include_bundled:
        bdir = Path(bundled_dir) if bundled_dir is not None else default_bundled_dir()
        if bdir.is_dir():
            for mf in sorted(bdir.glob("*.extension.json")):
                if not mf.is_file():
                    continue
                norm = _load_manifest_file(mf)
                eid = norm["id"] if norm is not None else mf.name[: -len(".extension.json")]
                entries[eid] = (mf, "bundled")
            for mf in sorted(bdir.glob("*/extension.json")):
                if not mf.is_file():
                    continue
                norm = _load_manifest_file(mf)
                eid = norm["id"] if norm is not None else mf.parent.name
                entries[eid] = (mf, "bundled")

    udir = extensions_dir(home)
    if udir.is_dir():
        for mf in sorted(udir.glob("*/extension.json")):
            if not mf.is_file():
                continue
            norm = _load_manifest_file(mf)
            eid = norm["id"] if norm is not None else mf.parent.name
            entries[eid] = (mf, "user")

    return [(eid, entries[eid][0], entries[eid][1]) for eid in sorted(entries.keys())]


def verify_extension(
    ext_id: str,
    *,
    home: Optional[Union[str, Path]] = None,
    include_bundled: bool = True,
    bundled_dir: Optional[Union[str, Path]] = None,
    require_signed: bool = False,
    live_wm_smoke: bool = False,
    timeout_s: float = 8.0,
    expect_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Verify a single installed or bundled extension (schema, signature, preflight, optional live WM smoke)."""
    mf_path, source = _resolve_manifest_path(
        ext_id,
        home=home,
        include_bundled=include_bundled,
        bundled_dir=bundled_dir,
    )
    if mf_path is None:
        return {
            "ok": False,
            "id": str(ext_id),
            "error": f"Extension not found: {ext_id}",
        }

    raw, load_err = _load_manifest_input(mf_path)
    if load_err is not None or raw is None:
        err = load_err or f"Invalid manifest JSON: {mf_path}"
        return {
            "ok": False,
            "id": str(ext_id),
            "source": source,
            "manifest_path": str(mf_path),
            "error": err,
            "preflight": {"ok": False, "id": str(ext_id), "checks": [], "errors": [err]},
            "signature": {
                "ok": False,
                "status": "invalid_manifest",
                "signed": False,
                "manifest_path": str(mf_path),
                "error": err,
            },
            "live_wm_smoke": None,
        }

    ok_val, val_errs, norm = validate_manifest(raw)
    if not ok_val or norm is None:
        err = "; ".join(val_errs) or "Manifest validation failed"
        return {
            "ok": False,
            "id": str(ext_id),
            "source": source,
            "manifest_path": str(mf_path),
            "error": err,
            "preflight": {"ok": False, "id": str(ext_id), "checks": [], "errors": list(val_errs)},
            "signature": {
                "ok": False,
                "status": "invalid_manifest",
                "signed": False,
                "manifest_path": str(mf_path),
                "error": err,
            },
            "live_wm_smoke": None,
        }

    sig_res = verify_extension_signature(mf_path, require_signed=require_signed, expect_key=expect_key)
    pf = preflight_extension(norm, timeout_s=timeout_s)
    smoke: Optional[Dict[str, Any]] = None
    overall_ok = bool(pf["ok"]) and bool(sig_res["ok"])
    if overall_ok and live_wm_smoke:
        smoke = _run_live_wm_smoke(norm["id"], home=home)
        overall_ok = bool(smoke.get("ok"))

    return {
        "ok": overall_ok,
        "id": norm["id"],
        "source": source,
        "manifest_path": str(mf_path),
        "preflight": pf,
        "signature": sig_res,
        "live_wm_smoke": smoke,
    }


def verify_all_extensions(
    *,
    home: Optional[Union[str, Path]] = None,
    include_bundled: bool = True,
    bundled_dir: Optional[Union[str, Path]] = None,
    require_signed: bool = False,
    live_wm_smoke: bool = False,
    timeout_s: float = 8.0,
    expect_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Batch-verify all registered (and optionally bundled) extensions in deterministic sorted order."""
    discovered = _discover_extension_entries(
        home=home,
        include_bundled=include_bundled,
        bundled_dir=bundled_dir,
    )
    results: List[Dict[str, Any]] = []
    passed = 0
    failed = 0

    for eid, mf_path, source in discovered:
        raw, load_err = _load_manifest_input(mf_path)
        if load_err is not None or raw is None:
            err = load_err or f"Invalid manifest JSON: {mf_path}"
            rec: Dict[str, Any] = {
                "ok": False,
                "id": eid,
                "source": source,
                "manifest_path": str(mf_path),
                "error": err,
                "preflight": {"ok": False, "id": eid, "checks": [], "errors": [err]},
                "signature": {
                    "ok": False,
                    "status": "invalid_manifest",
                    "signed": False,
                    "manifest_path": str(mf_path),
                    "error": err,
                },
                "live_wm_smoke": None,
            }
        else:
            ok_val, val_errs, norm = validate_manifest(raw)
            if not ok_val or norm is None:
                err = "; ".join(val_errs) or "Manifest validation failed"
                rec = {
                    "ok": False,
                    "id": eid,
                    "source": source,
                    "manifest_path": str(mf_path),
                    "error": err,
                    "preflight": {"ok": False, "id": eid, "checks": [], "errors": list(val_errs)},
                    "signature": {
                        "ok": False,
                        "status": "invalid_manifest",
                        "signed": False,
                        "manifest_path": str(mf_path),
                        "error": err,
                    },
                    "live_wm_smoke": None,
                }
            else:
                sig_res = verify_extension_signature(mf_path, require_signed=require_signed, expect_key=expect_key)
                pf = preflight_extension(norm, timeout_s=timeout_s)
                smoke: Optional[Dict[str, Any]] = None
                overall_ok = bool(pf["ok"]) and bool(sig_res["ok"])
                if overall_ok and live_wm_smoke:
                    smoke = _run_live_wm_smoke(norm["id"], home=home)
                    overall_ok = bool(smoke.get("ok"))
                rec = {
                    "ok": overall_ok,
                    "id": norm["id"],
                    "source": source,
                    "manifest_path": str(mf_path),
                    "preflight": pf,
                    "signature": sig_res,
                    "live_wm_smoke": smoke,
                }

        results.append(rec)
        if rec["ok"]:
            passed += 1
        else:
            failed += 1

    return {
        "ok": failed == 0,
        "all": True,
        "total": len(results),
        "passed": passed,
        "failed": failed,
        "results": results,
    }


def sign_all_extensions(
    *,
    home: Optional[Union[str, Path]] = None,
    key_path: Optional[Union[str, Path]] = None,
    signer: str = "",
) -> Dict[str, Any]:
    """Batch-sign every user-registered extension under ``~/.local/share/awnix/extensions/*/extension.json``."""
    udir = extensions_dir(home)
    ids: List[str] = []
    if udir.is_dir():
        for mf in sorted(udir.glob("*/extension.json")):
            if mf.is_file():
                ids.append(mf.parent.name)

    results: List[Dict[str, Any]] = []
    signed_count = 0
    failed_count = 0
    for ext_id in ids:
        res = sign_extension(ext_id, home=home, key_path=key_path, signer=signer)
        results.append(res)
        if res.get("ok"):
            signed_count += 1
        else:
            failed_count += 1

    return {
        "ok": failed_count == 0,
        "all": True,
        "total": len(results),
        "signed": signed_count,
        "failed": failed_count,
        "results": results,
    }


def _build_awseal_v1_seal(
    priv_key: Any,
    files_map: Mapping[str, str],
    *,
    subject: str,
    created: Optional[str] = None,
    meta: Optional[Mapping[str, Any]] = None,
) -> Tuple[str, Dict[str, Any]]:
    """Build a wire-compatible ``awseal`` v1 Ed25519 seal document using ``cryptography``."""
    from datetime import datetime, timezone
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    clean_files = {str(k): str(v).lower() for k, v in sorted(files_map.items())}
    files_canonical = json.dumps(clean_files, sort_keys=True, separators=(",", ":")).encode("utf-8")
    t_digest = hashlib.sha256(files_canonical).hexdigest()

    pub_hex = priv_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    ).hex()

    created_ts = (created or "").strip() or datetime.now(timezone.utc).isoformat(timespec="seconds")
    payload: Dict[str, Any] = {
        "version": 1,
        "tree_digest": t_digest,
        "files": clean_files,
        "created": created_ts,
        "subject": str(subject),
        "meta": dict(meta or {}),
    }
    payload_bytes = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    sig_hex = priv_key.sign(payload_bytes).hex()

    # Fail-closed cryptographic self-verify
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub_hex)).verify(bytes.fromhex(sig_hex), payload_bytes)

    seal_doc = dict(payload)
    seal_doc["public_key"] = pub_hex
    seal_doc["signature"] = sig_hex
    return pub_hex, seal_doc


def sign_bundled_manifests(
    src_dir: Optional[Union[str, Path]] = None,
    out_dir: Union[str, Path] = "",
    *,
    key_hex: Optional[str] = None,
    key_path: Optional[Union[str, Path]] = None,
    signer: str = "aitheros-ui-release",
    created: Optional[str] = None,
    meta: Optional[Mapping[str, Any]] = None,
    allow_unsigned_fallback: bool = False,
) -> Dict[str, Any]:
    """Stage and Ed25519-sign every bundled ``*.extension.json`` into ``<out_dir>/<id>/{extension.json,awseal.json}``.

    Reuses either a 32-byte raw Ed25519 hex seed (``key_hex``, e.g. ``AITHER_PACK_SIGNING_KEY``
    in GitHub Actions) or a PEM key file / ``awseal`` CLI (``key_path``). When no signing key
    is available and ``allow_unsigned_fallback=True`` (e.g. fork PRs without secrets), stages
    validated unsigned manifests cleanly instead of failing.
    """
    src = Path(src_dir).expanduser() if src_dir is not None else default_bundled_dir()
    if not src.is_dir():
        return {"ok": False, "signed": False, "error": f"Bundled extensions directory not found: {src}"}
    if not str(out_dir or "").strip():
        return {"ok": False, "signed": False, "error": "out_dir is required for sign_bundled_manifests"}
    dst_root = Path(out_dir).expanduser()
    dst_root.mkdir(parents=True, exist_ok=True)

    manifest_files = sorted(src.glob("*.extension.json"))
    if not manifest_files:
        return {"ok": False, "signed": False, "error": f"No *.extension.json files found in {src}"}

    # Validate all manifests and enforce zero cross-manifest id/class collisions up front
    validated: List[Tuple[Path, Dict[str, Any]]] = []
    seen_ids: set[str] = set()
    seen_classes: Dict[str, str] = {}
    for mf in manifest_files:
        raw, load_err = _load_manifest_input(mf)
        if load_err is not None or raw is None:
            return {"ok": False, "signed": False, "error": load_err or f"Invalid JSON: {mf}"}
        ok_v, errs_v, norm = validate_manifest(raw)
        if not ok_v or norm is None:
            return {"ok": False, "signed": False, "error": f"{mf.name}: {'; '.join(errs_v)}"}
        eid = norm["id"]
        if eid in seen_ids:
            return {"ok": False, "signed": False, "error": f"Duplicate bundled extension id: {eid}"}
        seen_ids.add(eid)
        for cls in [norm["app_id"]] + list(norm.get("alt_classes") or []):
            low = cls.lower()
            if low in seen_classes:
                return {
                    "ok": False,
                    "signed": False,
                    "error": f"Class '{cls}' collides between '{seen_classes[low]}' and '{eid}'",
                }
            seen_classes[low] = eid
        validated.append((mf, norm))

    priv_key: Any = None
    seed_clean = (key_hex or "").strip()
    if seed_clean:
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

            raw_seed = bytes.fromhex(seed_clean)
            if len(raw_seed) != 32:
                return {
                    "ok": False,
                    "signed": False,
                    "error": f"Ed25519 seed hex must decode to 32 bytes (got {len(raw_seed)})",
                }
            priv_key = Ed25519PrivateKey.from_private_bytes(raw_seed)
        except Exception as exc:
            return {"ok": False, "signed": False, "error": f"Failed to load Ed25519 seed key: {exc}"}
    elif key_path is not None:
        kp = Path(key_path).expanduser()
        if not kp.is_file():
            if not allow_unsigned_fallback:
                return {"ok": False, "signed": False, "error": f"Signing key file not found: {kp}"}
        else:
            try:
                from cryptography.hazmat.primitives import serialization

                priv_key = serialization.load_pem_private_key(kp.read_bytes(), password=None)
            except Exception as exc:
                return {"ok": False, "signed": False, "error": f"Failed to load PEM signing key {kp}: {exc}"}

    if priv_key is None:
        if not allow_unsigned_fallback:
            return {
                "ok": False,
                "signed": False,
                "error": "No Ed25519 signing key provided (pass key_hex or key_path)",
            }
        results_uns: List[Dict[str, Any]] = []
        for _mf, norm in validated:
            eid = norm["id"]
            ext_out = dst_root / eid
            ext_out.mkdir(parents=True, exist_ok=True)
            mf_dst = ext_out / "extension.json"
            stale_sig = ext_out / DEFAULT_SIG_FILE
            if stale_sig.exists():
                stale_sig.unlink(missing_ok=True)
            clean_doc = {k: v for k, v in norm.items() if k != "provenance"}
            _atomic_write_text(mf_dst, json.dumps(clean_doc, indent=2) + "\n")
            results_uns.append(
                {
                    "ok": True,
                    "id": eid,
                    "status": "unsigned",
                    "manifest_path": str(mf_dst),
                    "sig_path": None,
                }
            )
        return {
            "ok": True,
            "all": True,
            "signed": False,
            "fallback": "unsigned_no_secret",
            "total": len(results_uns),
            "count": len(results_uns),
            "failed": 0,
            "public_key": "",
            "results": results_uns,
        }

    from cryptography.hazmat.primitives import serialization

    pub_hex = priv_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    ).hex()
    signer_val = (signer or "").strip() or "aitheros-ui-release"

    results: List[Dict[str, Any]] = []
    for _mf, norm in validated:
        eid = norm["id"]
        ext_out = dst_root / eid
        ext_out.mkdir(parents=True, exist_ok=True)
        mf_dst = ext_out / "extension.json"
        sig_dst = ext_out / DEFAULT_SIG_FILE

        canonical_sha = _manifest_canonical_sha256(norm)
        prov: Dict[str, str] = {
            "signer": signer_val,
            "key_id": pub_hex,
            "sha256": canonical_sha,
            "sig_file": DEFAULT_SIG_FILE,
        }
        signed_doc = dict(norm)
        signed_doc["provenance"] = prov
        mf_text = json.dumps(signed_doc, indent=2) + "\n"
        _atomic_write_text(mf_dst, mf_text)

        mf_sha = hashlib.sha256(mf_dst.read_bytes()).hexdigest()
        _pub, seal_doc = _build_awseal_v1_seal(
            priv_key,
            {"extension.json": mf_sha},
            subject=eid,
            created=created,
            meta=meta,
        )
        _atomic_write_text(sig_dst, json.dumps(seal_doc, indent=2, sort_keys=True) + "\n")
        results.append(
            {
                "ok": True,
                "id": eid,
                "status": "signed",
                "manifest_path": str(mf_dst),
                "sig_path": str(sig_dst),
                "provenance": prov,
            }
        )

    return {
        "ok": True,
        "all": True,
        "signed": True,
        "total": len(results),
        "count": len(results),
        "failed": 0,
        "public_key": pub_hex,
        "results": results,
    }


def verify_extension_signature(
    manifest_path: Union[str, Path],
    *,
    require_signed: bool = False,
    expect_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Verify optional `awseal` Ed25519 provenance for an extension manifest.

    Behavior:
      - Unsigned & ``require_signed=False`` -> ``ok=True, status="unsigned"``
      - Unsigned & ``require_signed=True``  -> ``ok=False, status="unsigned"`` (fail-closed)
      - Declared provenance or seal file present -> validates digest + runs ``awseal verify``;
        any invalid/tampered signature ALWAYS fails closed (``ok=False``).
      - If ``awseal`` is not installed and a seal exists: ``ok=False`` when ``require_signed=True``,
        graceful ``ok=True, status="unverified"`` when ``require_signed=False``.
    """
    mf_path = Path(manifest_path).expanduser()
    if not mf_path.is_file():
        return {
            "ok": False,
            "status": "missing_manifest",
            "signed": False,
            "manifest_path": str(mf_path),
            "error": f"Manifest file not found: {mf_path}",
        }

    raw, load_err = _load_manifest_input(mf_path)
    if load_err is not None or raw is None:
        return {
            "ok": False,
            "status": "invalid_manifest",
            "signed": False,
            "manifest_path": str(mf_path),
            "error": load_err or "Invalid manifest JSON",
        }

    raw_prov = raw.get("provenance")
    prov_norm: Optional[Dict[str, str]] = None
    if raw_prov is not None:
        prov_norm, prov_errs = _validate_provenance(raw_prov)
        if prov_errs or prov_norm is None:
            return {
                "ok": False,
                "status": "invalid",
                "signed": False,
                "manifest_path": str(mf_path),
                "error": "; ".join(prov_errs) or "Invalid provenance block",
            }

    sig_name = (prov_norm or {}).get("sig_file") or DEFAULT_SIG_FILE
    if not _is_safe_rel_sig_file(sig_name):
        return {
            "ok": False,
            "status": "invalid",
            "signed": False,
            "manifest_path": str(mf_path),
            "error": f"Unsafe provenance sig_file: {sig_name!r}",
        }

    ext_dir = mf_path.parent.resolve()
    sig_path = (ext_dir / sig_name).resolve()
    try:
        sig_path.relative_to(ext_dir)
    except ValueError:
        return {
            "ok": False,
            "status": "invalid",
            "signed": False,
            "manifest_path": str(mf_path),
            "error": f"Signature file escapes extension directory: {sig_name!r}",
        }

    has_prov = prov_norm is not None
    has_sig = sig_path.is_file()

    if not has_prov and not has_sig:
        if require_signed:
            return {
                "ok": False,
                "status": "unsigned",
                "signed": False,
                "manifest_path": str(mf_path),
                "error": "Extension is unsigned and require_signed=True",
            }
        return {
            "ok": True,
            "status": "unsigned",
            "signed": False,
            "manifest_path": str(mf_path),
            "detail": "Extension is unsigned (allowed when require_signed=False)",
        }

    if has_prov and not has_sig:
        return {
            "ok": False,
            "status": "missing_signature",
            "signed": False,
            "manifest_path": str(mf_path),
            "sig_path": str(sig_path),
            "provenance": prov_norm,
            "error": f"Provenance declares '{sig_name}' but signature file is missing",
        }

    if prov_norm and prov_norm.get("sha256"):
        expected_sha = prov_norm["sha256"].lower()
        actual_manifest_sha = _manifest_canonical_sha256(raw)
        seal_tree_digest = ""
        try:
            seal_doc = json.loads(sig_path.read_text(encoding="utf-8"))
            if isinstance(seal_doc, dict) and isinstance(seal_doc.get("tree_digest"), str):
                seal_tree_digest = seal_doc["tree_digest"].strip().lower()
        except Exception:
            seal_tree_digest = ""
        if expected_sha not in (actual_manifest_sha, seal_tree_digest):
            return {
                "ok": False,
                "status": "invalid",
                "signed": True,
                "manifest_path": str(mf_path),
                "sig_path": str(sig_path),
                "provenance": prov_norm,
                "error": "Manifest digest does not match provenance.sha256",
            }

    awseal_bin = shutil.which("awseal")
    if not awseal_bin:
        if require_signed:
            return {
                "ok": False,
                "status": "awseal_unavailable",
                "signed": True,
                "manifest_path": str(mf_path),
                "sig_path": str(sig_path),
                "provenance": prov_norm,
                "error": "awseal CLI not installed; cannot verify signature when require_signed=True",
            }
        return {
            "ok": True,
            "status": "unverified",
            "signed": True,
            "manifest_path": str(mf_path),
            "sig_path": str(sig_path),
            "provenance": prov_norm,
            "detail": "awseal CLI not installed; signature verification skipped (require_signed=False)",
        }

    verify_cmd = [awseal_bin, "verify", str(ext_dir), "--json"]
    key_arg = (expect_key or "").strip().lower()
    if not key_arg and prov_norm and prov_norm.get("key_id"):
        cand = prov_norm["key_id"].strip()
        if ED25519_PUBKEY_HEX_RE.match(cand):
            key_arg = cand.lower()
    if key_arg:
        verify_cmd.extend(["--key", key_arg])

    try:
        proc = subprocess.run(verify_cmd, capture_output=True, text=True, timeout=10.0, check=False)
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "status": "invalid",
            "signed": True,
            "manifest_path": str(mf_path),
            "sig_path": str(sig_path),
            "provenance": prov_norm,
            "error": "awseal verify timed out",
        }
    except OSError as exc:
        return {
            "ok": False,
            "status": "invalid",
            "signed": True,
            "manifest_path": str(mf_path),
            "sig_path": str(sig_path),
            "provenance": prov_norm,
            "error": f"awseal verify execution error: {exc}",
        }

    parsed: Dict[str, Any] = {}
    raw_out = (proc.stdout or "").strip()
    if raw_out:
        try:
            loaded = json.loads(raw_out)
            if isinstance(loaded, dict):
                parsed = loaded
        except Exception:
            parsed = {"raw_output": raw_out[:400]}

    passed = (
        proc.returncode == 0
        and (not parsed or bool(parsed.get("ok", True)))
        and parsed.get("signature_ok") is not False
        and parsed.get("content_ok") is not False
        and parsed.get("key_trusted") is not False
    )
    if passed:
        return {
            "ok": True,
            "status": "verified",
            "signed": True,
            "manifest_path": str(mf_path),
            "sig_path": str(sig_path),
            "provenance": prov_norm,
            "awseal": parsed,
        }

    err_detail = (proc.stderr or raw_out or f"awseal verify exited {proc.returncode}").strip()[:300]
    return {
        "ok": False,
        "status": "invalid",
        "signed": True,
        "manifest_path": str(mf_path),
        "sig_path": str(sig_path),
        "provenance": prov_norm,
        "awseal": parsed,
        "returncode": proc.returncode,
        "error": f"Signature verification failed: {err_detail}",
    }


def register_extension(
    manifest_or_path: Union[Mapping[str, Any], str, Path],
    *,
    verify: bool = True,
    live_wm_smoke: bool = False,
    require_signed: bool = False,
    home: Optional[Union[str, Path]] = None,
    reload_hypr: bool = True,
    include_bundled: bool = True,
    bundled_dir: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Transactionally register an extension.

    Snapshots prior manifest + 95-awnix-extensions.conf + .desktop, writes all 3
    artifacts, runs preflight_extension (and optional live WM smoke gate via
    awnix-doctor --wm-smoke --ext <id> --json), and AUTOMATICALLY ROLLS BACK all
    3 artifacts atomically if verification fails.
    """
    src_path: Optional[Path] = None
    if not isinstance(manifest_or_path, Mapping):
        src_path = Path(manifest_or_path).expanduser()

    raw, load_err = _load_manifest_input(manifest_or_path)
    if load_err is not None or raw is None:
        return {"ok": False, "error": load_err or "Invalid manifest input", "errors": [load_err or "Invalid manifest input"], "rolled_back": False}

    ok, errs, norm = validate_manifest(raw)
    if not ok or norm is None:
        return {
            "ok": False,
            "error": "; ".join(errs),
            "errors": errs,
            "rolled_back": False,
        }

    ext_id = norm["id"]

    sig_res: Optional[Dict[str, Any]] = None
    if require_signed and src_path is None:
        msg = "require_signed=True requires a signed manifest file on disk"
        return {
            "ok": False,
            "id": ext_id,
            "error": msg,
            "errors": [msg],
            "signature": {"ok": False, "status": "unsigned", "signed": False, "error": msg},
            "rolled_back": False,
        }
    if src_path is not None:
        sig_res = verify_extension_signature(src_path, require_signed=require_signed)
        if not sig_res["ok"]:
            err_msg = str(sig_res.get("error") or "Extension signature verification failed")
            return {
                "ok": False,
                "id": ext_id,
                "error": err_msg,
                "errors": [err_msg],
                "signature": sig_res,
                "rolled_back": False,
            }

    # Check cross-extension app_id collision against other registered extensions.
    new_classes = {norm["app_id"].lower()} if norm.get("app_id") else set()
    for other in list_extensions(home=home, include_bundled=include_bundled, bundled_dir=bundled_dir):
        if other["id"] == ext_id:
            continue
        other_app_id = str(other.get("app_id") or "").lower()
        if other_app_id and other_app_id in new_classes:
            msg = f"app_id '{norm['app_id']}' collides with registered extension '{other['id']}'"
            return {"ok": False, "id": ext_id, "error": msg, "errors": [msg], "rolled_back": False}

    mf_path = extension_manifest_path(ext_id, home)
    hypr_path = hypr_rules_path(home)
    desk_path = desktop_entry_path(ext_id, home)

    copy_sig_src: Optional[Path] = None
    copy_sig_dst: Optional[Path] = None
    preserve_src_manifest_bytes: Optional[bytes] = None
    if src_path is not None and sig_res and sig_res.get("status") == "verified" and sig_res.get("sig_path"):
        cand_sig = Path(str(sig_res["sig_path"]))
        if cand_sig.is_file():
            try:
                seal_doc = json.loads(cand_sig.read_text(encoding="utf-8"))
                sealed_files = seal_doc.get("files") if isinstance(seal_doc, dict) else None
                if isinstance(sealed_files, dict) and list(sealed_files.keys()) == [src_path.name] and src_path.name == "extension.json":
                    copy_sig_src = cand_sig
                    copy_sig_dst = mf_path.parent / cand_sig.name
                    preserve_src_manifest_bytes = src_path.read_bytes()
            except Exception:
                pass

    mf_dir_existed = mf_path.parent.exists()
    snap_mf = _snapshot_file(mf_path)
    snap_sig = _snapshot_file(copy_sig_dst) if copy_sig_dst is not None else None
    snap_hypr = _snapshot_file(hypr_path)
    snap_desk = _snapshot_file(desk_path)

    def _rollback() -> None:
        _restore_file(mf_path, snap_mf)
        if copy_sig_dst is not None:
            _restore_file(copy_sig_dst, snap_sig)
        _restore_file(hypr_path, snap_hypr)
        _restore_file(desk_path, snap_desk)
        if not mf_dir_existed and mf_path.parent.is_dir():
            try:
                mf_path.parent.rmdir()
            except OSError:
                pass

    preflight_res: Optional[Dict[str, Any]] = None
    smoke_res: Optional[Dict[str, Any]] = None
    reloaded_before_smoke = False

    try:
        if preserve_src_manifest_bytes is not None and copy_sig_src is not None and copy_sig_dst is not None:
            _atomic_write_bytes(mf_path, preserve_src_manifest_bytes)
            _atomic_write_bytes(copy_sig_dst, copy_sig_src.read_bytes())
        else:
            _atomic_write_text(mf_path, json.dumps(norm, indent=2) + "\n")
        compile_hypr_rules(
            home=home,
            reload=False,
            include_bundled=include_bundled,
            bundled_dir=bundled_dir,
        )
        generate_desktop_entry(norm, home=home)

        if verify:
            preflight_res = preflight_extension(norm)
            if not preflight_res["ok"]:
                _rollback()
                return {
                    "ok": False,
                    "id": ext_id,
                    "error": "; ".join(preflight_res.get("errors") or ["preflight verification failed"]),
                    "errors": list(preflight_res.get("errors") or []),
                    "preflight": preflight_res,
                    "live_wm_smoke": None,
                    "signature": sig_res,
                    "rolled_back": True,
                }

        if live_wm_smoke:
            if reload_hypr:
                reload_hyprland()
                reloaded_before_smoke = True
            smoke_res = _run_live_wm_smoke(ext_id, home=home)
            if not smoke_res.get("ok"):
                _rollback()
                if reloaded_before_smoke:
                    reload_hyprland()
                err_msg = str(smoke_res.get("error") or "live WM smoke gate failed")
                return {
                    "ok": False,
                    "id": ext_id,
                    "error": err_msg,
                    "errors": [err_msg],
                    "preflight": preflight_res,
                    "live_wm_smoke": smoke_res,
                    "signature": sig_res,
                    "rolled_back": True,
                }

        if reload_hypr and not reloaded_before_smoke:
            reload_hyprland()

        return {
            "ok": True,
            "id": ext_id,
            "manifest": norm,
            "manifest_path": str(mf_path),
            "hypr_conf_path": str(hypr_path),
            "desktop_path": str(desk_path),
            "preflight": preflight_res,
            "live_wm_smoke": smoke_res,
            "signature": sig_res,
            "rolled_back": False,
        }
    except Exception as exc:
        _rollback()
        if reloaded_before_smoke:
            reload_hyprland()
        return {
            "ok": False,
            "id": ext_id,
            "error": str(exc),
            "errors": [str(exc)],
            "preflight": preflight_res,
            "live_wm_smoke": smoke_res,
            "signature": sig_res,
            "rolled_back": True,
        }


def unregister_extension(
    ext_id: str,
    *,
    home: Optional[Union[str, Path]] = None,
    reload_hypr: bool = True,
    include_bundled: bool = True,
    bundled_dir: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Unregister a user extension, delete its .desktop entry, and recompile Hyprland rules."""
    if not isinstance(ext_id, str) or not EXT_ID_RE.match(ext_id):
        return {"ok": False, "id": str(ext_id), "error": "Invalid extension id"}

    mf_path = extension_manifest_path(ext_id, home)
    desk_path = desktop_entry_path(ext_id, home)

    removed_mf = False
    if mf_path.is_file():
        mf_path.unlink(missing_ok=True)
        removed_mf = True
        try:
            mf_path.parent.rmdir()
        except OSError:
            pass

    removed_desk = False
    if desk_path.is_file():
        desk_path.unlink(missing_ok=True)
        removed_desk = True

    hypr_path = compile_hypr_rules(
        home=home,
        reload=reload_hypr,
        include_bundled=include_bundled,
        bundled_dir=bundled_dir,
    )

    ok = removed_mf or removed_desk
    res: Dict[str, Any] = {
        "ok": ok,
        "id": ext_id,
        "removed_manifest": removed_mf,
        "removed_desktop": removed_desk,
        "hypr_conf_path": str(hypr_path),
    }
    if not ok:
        res["error"] = f"Extension '{ext_id}' is not installed in user registry"
    return res


def scaffold_extension(
    ext_id: str,
    name: str = "",
    runtime: str = "web-host",
    out_dir: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Scaffold a ready-to-register AitherOS extension directory + extension.json."""
    if not isinstance(ext_id, str) or not EXT_ID_RE.match(ext_id):
        raise ValueError("ext_id must match ^[a-z0-9][a-z0-9-]{1,48}$")
    if runtime not in VALID_RUNTIMES:
        raise ValueError(f"runtime must be one of: {', '.join(VALID_RUNTIMES)}")

    display_name = (name or "").strip() or " ".join(part.capitalize() for part in ext_id.split("-"))
    target_dir = Path(out_dir).expanduser().resolve() if out_dir is not None else (Path.cwd() / ext_id).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    created_files: List[str] = []
    app_id = derive_app_id(ext_id, runtime)
    alt_classes: List[str] = []
    requires: List[Dict[str, str]] = []
    smoke_cmd: Optional[List[str]] = None
    capabilities: List[str] = []

    if runtime == "web-host":
        www_dir = target_dir / "www"
        www_dir.mkdir(parents=True, exist_ok=True)
        index_html = www_dir / "index.html"
        html_content = (
            "<!doctype html>\n"
            "<html lang=\"en\">\n"
            "<head>\n"
            "  <meta charset=\"utf-8\">\n"
            f"  <title>{display_name}</title>\n"
            "  <script src=\"/api/aither/os-sdk.js\"></script>\n"
            "  <style>\n"
            "    body { margin: 0; font-family: Inter, sans-serif; background: var(--bg-deep, #07080B); color: var(--fg, #F1F5F9); display: grid; place-items: center; min-height: 100vh; }\n"
            "    .card { background: var(--bg-surface, #0C0E13); border: 1px solid rgba(255,255,255,0.12); border-top: 2px solid var(--accent, #00E5FF); border-radius: 14px; padding: 24px 28px; max-width: 520px; }\n"
            "  </style>\n"
            "</head>\n"
            "<body>\n"
            "  <main class=\"card\">\n"
            f"    <h1>{display_name}</h1>\n"
            f"    <p>AitherOS Web-Host Extension (<code>{ext_id}</code>)</p>\n"
            "  </main>\n"
            "</body>\n"
            "</html>\n"
        )
        _atomic_write_text(index_html, html_content)
        created_files.append(str(index_html))
        entry = str(www_dir)
        requires = [{"cmd": "python3"}]
        capabilities = ["theme", "clipboard", "notify"]
    elif runtime == "gtk4":
        gtk_seg = ext_id.replace("-", "_")
        if gtk_seg and gtk_seg[0].isdigit():
            gtk_seg = f"_{gtk_seg}"
        gtk_app_id = f"com.aitherium.ext.{gtk_seg}"
        app_id = gtk_app_id
        alt_classes = [f"awnix-ext-{ext_id}"]
        script_path = target_dir / f"{ext_id}.py"
        script_src = (
            "#!/usr/bin/env python3\n"
            f'"""{display_name} — AitherOS GTK4 Extension ({ext_id})."""\n'
            "import sys\n"
            "\n"
            "def main() -> int:\n"
            "    if '--check-runtime' in sys.argv:\n"
            "        print('ok')\n"
            "        return 0\n"
            "    import gi\n"
            "    gi.require_version('Gtk', '4.0')\n"
            "    from gi.repository import Gtk\n"
            f"    app = Gtk.Application(application_id={gtk_app_id!r})\n"
            "    def on_activate(a):\n"
            f"        win = Gtk.ApplicationWindow(application=a, title={display_name!r})\n"
            "        win.set_default_size(960, 640)\n"
            f"        win.set_child(Gtk.Label(label={display_name!r}))\n"
            "        win.present()\n"
            "    app.connect('activate', on_activate)\n"
            "    return int(app.run([]))\n"
            "\n"
            "if __name__ == '__main__':\n"
            "    raise SystemExit(main())\n"
        )
        _atomic_write_text(script_path, script_src)
        script_path.chmod(script_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        created_files.append(str(script_path))
        entry = str(script_path)
        requires = [{"cmd": "python3"}]
        smoke_cmd = [str(script_path), "--check-runtime"]
        capabilities = ["gtk4"]
    elif runtime == "webapp":
        entry = f"https://{ext_id}.example.com/"
        requires = []
        capabilities = ["webapp"]
    else:
        script_path = target_dir / f"run-{ext_id}.sh"
        script_src = (
            "#!/usr/bin/env sh\n"
            "set -eu\n"
            "if [ \"${1:-}\" = \"--check-runtime\" ]; then\n"
            "  echo \"ok\"\n"
            "  exit 0\n"
            "fi\n"
            f"echo \"Launching {display_name} ({ext_id})\"\n"
        )
        _atomic_write_text(script_path, script_src)
        script_path.chmod(script_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        created_files.append(str(script_path))
        entry = str(script_path)
        requires = [{"cmd": "sh"}]
        smoke_cmd = [str(script_path), "--check-runtime"]
        capabilities = []

    raw_manifest: Dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "id": ext_id,
        "name": display_name,
        "role": "app",
        "runtime": runtime,
        "entry": entry,
        "app_id": app_id,
        "alt_classes": alt_classes,
        "window": {
            "floating": True,
            "width": 1120,
            "height": 760,
            "min_width": 640,
            "min_height": 420,
            "center": True,
            "opacity": 1.0,
            "bordersize": 1,
        },
        "single_instance": True,
        "capabilities": capabilities,
        "requires": requires,
        "smoke_cmd": smoke_cmd,
        "desktop_entry": {
            "categories": ["Network", "WebApp"] if runtime == "webapp" else ["Utility"],
            "terminal": False,
            "icon": "applications-other",
            "mime_types": [],
        },
    }

    ok, errs, norm = validate_manifest(raw_manifest)
    if not ok or norm is None:
        raise ValueError(f"Generated scaffold manifest failed validation: {errs}")

    mf_path = target_dir / "extension.json"
    _atomic_write_text(mf_path, json.dumps(norm, indent=2) + "\n")
    created_files.insert(0, str(mf_path))

    return {
        "ok": True,
        "id": ext_id,
        "name": display_name,
        "runtime": runtime,
        "dir": str(target_dir),
        "manifest_path": str(mf_path),
        "files": created_files,
        "manifest": norm,
    }


__all__ = [
    "SCHEMA_VERSION",
    "VALID_ROLES",
    "VALID_RUNTIMES",
    "EXT_ID_RE",
    "derive_app_id",
    "default_bundled_dir",
    "extensions_dir",
    "extension_manifest_path",
    "hypr_rules_path",
    "applications_dir",
    "desktop_entry_path",
    "validate_manifest",
    "render_extension_hypr_rules",
    "compile_hypr_rules",
    "build_launch_argv",
    "generate_desktop_entry",
    "preflight_extension",
    "verify_extension",
    "verify_all_extensions",
    "sign_extension",
    "sign_all_extensions",
    "sign_bundled_manifests",
    "verify_extension_signature",
    "register_extension",
    "unregister_extension",
    "list_extensions",
    "get_extension",
    "scaffold_extension",
    "reload_hyprland",
]
