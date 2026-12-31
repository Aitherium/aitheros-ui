#!/usr/bin/env python3
"""Shared capture, recording, save-destination, staging, and Canvas integration helpers for awnix.

Single source of truth for:
  - ~/.config/awnix/capture-settings.json (default save folders, save_mode, countdown, quality, Canvas sync)
  - Staging & finalization ($XDG_RUNTIME_DIR/awnix-capture-staging -> destination folder + clipboard)
  - Native GTK4 folder & Save-As file picker (works on Hyprland via xdg-desktop-portal-gtk, zero zenity needed)
  - Dual Canvas pinning:
      1. Live AitherOS Desktop Canvas (~/.config/awnix/desktop-canvas.json)
      2. AitherDesk Boards / aither://canvas (~/Aither Boards/capture-board.json)
"""
from __future__ import annotations

import base64
from datetime import datetime
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple
import uuid

SCHEMA_VERSION = 2
VALID_SAVE_MODES = ("review", "prompt", "auto")
VALID_QUALITIES = ("standard", "high", "lossless")
VALID_FORMATS = ("mp4", "gif", "webm", "replay")
VALID_TARGETS = ("screen", "window", "region")


def _rt_dir() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")


def settings_path(home: Optional[Path] = None) -> Path:
    h = home or Path.home()
    return h / ".config" / "awnix" / "capture-settings.json"


def legacy_record_prefs_path(home: Optional[Path] = None) -> Path:
    h = home or Path.home()
    return h / ".config" / "awnix" / "record.json"


def staging_dir(rt_dir: Optional[Path] = None) -> Path:
    d = (rt_dir or _rt_dir()) / "awnix-capture-staging"
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_capture_settings(home: Optional[Path] = None) -> Dict[str, Any]:
    h = home or Path.home()
    return {
        "schema": SCHEMA_VERSION,
        "screenshots_dir": str(h / "Pictures" / "Screenshots"),
        "recordings_dir": str(h / "Videos" / "Recordings"),
        "save_mode": "auto",  # "auto" | "review" | "prompt"
        "open_studio_after_capture": False,
        "copy_to_clipboard": True,
        "countdown_s": 0,  # 0 | 3 | 5
        "quality": "high",  # "standard" | "high" | "lossless"
        "target": "region",
        "mode": "mp4",
        "fps": 60,
        "audio": True,
        "mic": False,
        "cursor": True,
        "auto_open": False,
        "replay_seconds": 30,
        "auto_pin_desktop_canvas": False,
        "auto_pin_desk_board": False,
        "filename_prefix": "awnix",
        "recent_dirs": [],
    }


def _normalize_dir(raw: Any, fallback: Path) -> str:
    s = str(raw or "").strip()
    if not s:
        return str(fallback)
    try:
        return str(Path(s).expanduser())
    except Exception:
        return str(fallback)


def _atomic_write_json(path: Path, payload: Dict[str, Any], *, mode: int = 0o600) -> None:
    """Atomically write JSON with PID-unique temp file and owner-only permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
    try:
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def _normalize_capture_settings(cfg: Dict[str, Any], *, home: Path, schema_version: int) -> Dict[str, Any]:
    out = dict(cfg)
    out["schema"] = max(SCHEMA_VERSION, int(schema_version))
    out["screenshots_dir"] = _normalize_dir(out.get("screenshots_dir"), home / "Pictures" / "Screenshots")
    out["recordings_dir"] = _normalize_dir(out.get("recordings_dir"), home / "Videos" / "Recordings")
    sm = str(out.get("save_mode") or "auto").strip().lower()
    out["save_mode"] = sm if sm in VALID_SAVE_MODES else "auto"
    q = str(out.get("quality") or "high").strip().lower()
    out["quality"] = q if q in VALID_QUALITIES else "high"
    m = str(out.get("mode") or "mp4").strip().lower()
    out["mode"] = m if m in VALID_FORMATS else "mp4"
    t = str(out.get("target") or "region").strip().lower()
    out["target"] = t if t in VALID_TARGETS else "region"
    try:
        cd = int(out.get("countdown_s") or 0)
    except (TypeError, ValueError):
        cd = 0
    out["countdown_s"] = cd if cd in (0, 3, 5) else 0
    try:
        fps = int(out.get("fps") or 60)
    except (TypeError, ValueError):
        fps = 60
    out["fps"] = fps if fps in (30, 60, 120) else 60
    try:
        rsec = int(out.get("replay_seconds") if out.get("replay_seconds") is not None else 30)
    except (TypeError, ValueError):
        rsec = 30
    out["replay_seconds"] = max(5, min(300, rsec))
    out["open_studio_after_capture"] = bool(out.get("open_studio_after_capture", False))
    out["copy_to_clipboard"] = bool(out.get("copy_to_clipboard", True))
    out["audio"] = bool(out.get("audio", True))
    out["mic"] = bool(out.get("mic", False))
    out["cursor"] = bool(out.get("cursor", True))
    out["auto_open"] = bool(out.get("auto_open", False))
    out["auto_pin_desktop_canvas"] = bool(out.get("auto_pin_desktop_canvas", False))
    out["auto_pin_desk_board"] = bool(out.get("auto_pin_desk_board", False))
    prefix = re.sub(r"[^A-Za-z0-9._-]+", "-", str(out.get("filename_prefix") or "awnix")).strip("-") or "awnix"
    out["filename_prefix"] = prefix[:32]
    recent = out.get("recent_dirs")
    if isinstance(recent, list):
        dedup: List[str] = []
        for item in recent:
            ds = str(item or "").strip()
            if ds and ds not in dedup:
                dedup.append(ds)
        out["recent_dirs"] = dedup[:8]
    else:
        out["recent_dirs"] = []
    return out


def load_capture_settings(home: Optional[Path] = None) -> Dict[str, Any]:
    h = home or Path.home()
    cfg = default_capture_settings(home=h)
    # Seed from legacy record.json first if present
    rec_p = legacy_record_prefs_path(home=h)
    if rec_p.is_file():
        try:
            old = json.loads(rec_p.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(old, dict):
                for k in ("target", "mode", "fps", "audio", "mic", "cursor", "auto_open", "replay_seconds"):
                    if k in old:
                        cfg[k] = old[k]
        except Exception:
            pass

    sp = settings_path(home=h)
    migrated_v2 = False
    effective_schema = SCHEMA_VERSION
    if sp.is_file():
        try:
            raw = json.loads(sp.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(raw, dict):
                cfg.update(raw)
                try:
                    raw_schema = int(raw.get("schema") or 1)
                except (TypeError, ValueError):
                    raw_schema = 1
                if raw_schema < SCHEMA_VERSION:
                    # One-time migration off legacy schema=1 intrusive auto-popup defaults
                    if (
                        str(raw.get("save_mode") or "").strip().lower() == "review"
                        and bool(raw.get("open_studio_after_capture", True))
                    ):
                        cfg["save_mode"] = "auto"
                        cfg["open_studio_after_capture"] = False
                        cfg["auto_open"] = False
                    effective_schema = SCHEMA_VERSION
                    migrated_v2 = True
                elif raw_schema > SCHEMA_VERSION:
                    # Preserve newer schema version cleanly without downgrading forward fields
                    effective_schema = raw_schema
        except Exception:
            pass

    cfg = _normalize_capture_settings(cfg, home=h, schema_version=effective_schema)
    if migrated_v2:
        try:
            _atomic_write_json(sp, cfg)
        except OSError:
            pass
    return cfg


def save_capture_settings(updates: Dict[str, Any], *, home: Optional[Path] = None) -> Dict[str, Any]:
    h = home or Path.home()
    cur = load_capture_settings(home=h)
    keep_schema = max(SCHEMA_VERSION, int(cur.get("schema") or SCHEMA_VERSION))
    known_keys = set(default_capture_settings(home=h).keys())
    if isinstance(updates, dict):
        for k, v in updates.items():
            if k in known_keys and k != "schema":
                cur[k] = v
    normalized = _normalize_capture_settings(cur, home=h, schema_version=keep_schema)
    sp = settings_path(home=h)
    _atomic_write_json(sp, normalized)

    # Mirror recorder fields into legacy record.json so all existing callers stay synced
    rec_p = legacy_record_prefs_path(home=h)
    try:
        rec_payload = {
            "target": normalized["target"],
            "mode": normalized["mode"],
            "fps": normalized["fps"],
            "audio": normalized["audio"],
            "mic": normalized["mic"],
            "cursor": normalized["cursor"],
            "auto_open": normalized["open_studio_after_capture"],
            "replay_seconds": normalized["replay_seconds"],
        }
        _atomic_write_json(rec_p, rec_payload)
    except OSError:
        pass
    return normalized


def record_recent_dir(folder: str, *, home: Optional[Path] = None) -> None:
    clean = str(Path(folder).expanduser())
    cfg = load_capture_settings(home=home)
    rec = [d for d in cfg.get("recent_dirs", []) if d != clean]
    rec.insert(0, clean)
    save_capture_settings({"recent_dirs": rec[:8]}, home=home)


def sanitize_filename(raw: str, default_ext: str) -> str:
    ext = default_ext if default_ext.startswith(".") else f".{default_ext}"
    base = Path(str(raw or "").strip()).name
    if not base:
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        return f"awnix-{ts}{ext}"
    cleaned = re.sub(r"[^A-Za-z0-9._ -]+", "_", base).strip(" .")
    if not cleaned:
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        return f"awnix-{ts}{ext}"
    if not cleaned.lower().endswith(ext.lower()):
        cleaned = f"{Path(cleaned).stem}{ext}"
    return cleaned[:140]


def make_unique_path(dest_dir: Path, filename: str) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    cand = dest_dir / filename
    if not cand.exists():
        return cand
    stem = cand.stem
    suf = cand.suffix
    for i in range(1, 1000):
        c2 = dest_dir / f"{stem}-{i}{suf}"
        if not c2.exists():
            return c2
    return dest_dir / f"{stem}-{uuid.uuid4().hex[:6]}{suf}"


def is_staged_path(path: Path, *, rt_dir: Optional[Path] = None) -> bool:
    try:
        sd = ((rt_dir or _rt_dir()) / "awnix-capture-staging").resolve()
        rp = path.resolve()
        return rp == sd or sd in rp.parents
    except OSError:
        return False


def stage_capture_file(
    src_path: Path,
    *,
    kind: str = "image",
    ext: Optional[str] = None,
    prefix: str = "awnix",
    rt_dir: Optional[Path] = None,
) -> Path:
    """Copy/move a freshly captured screenshot or recording into the staging area for Review Studio."""
    sd = staging_dir(rt_dir=rt_dir)
    # Prune old staged files older than 24h so /run/user stays tidy
    now = time.time()
    try:
        for old in sd.iterdir():
            if old.is_file() and (now - old.stat().st_mtime) > 86400:
                old.unlink(missing_ok=True)
    except OSError:
        pass
    suf = ext or src_path.suffix or (".png" if kind == "image" else ".mp4")
    if not suf.startswith("."):
        suf = f".{suf}"
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    safe_pref = re.sub(r"[^A-Za-z0-9._-]+", "-", str(prefix or "awnix")).strip("-") or "awnix"
    dst = make_unique_path(sd, f"{safe_pref}-{ts}{suf}")
    if src_path.resolve() != dst.resolve():
        shutil.copy2(src_path, dst)
    return dst


def commit_media_file(
    src_path: Path,
    *,
    dest_dir: Optional[str] = None,
    filename: Optional[str] = None,
    kind: str = "image",
    home: Optional[Path] = None,
    remove_if_staged: bool = True,
    rt_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Commit a staged or saved media file to the configured/chosen save folder."""
    h = home or Path.home()
    cfg = load_capture_settings(home=h)
    default_dir = Path(cfg["screenshots_dir"] if kind == "image" else cfg["recordings_dir"]).expanduser()
    target_dir = Path(dest_dir).expanduser() if (dest_dir and str(dest_dir).strip()) else default_dir
    target_dir.mkdir(parents=True, exist_ok=True)

    ext = src_path.suffix or (".png" if kind == "image" else ".mp4")
    if filename and str(filename).strip():
        fname = sanitize_filename(str(filename), ext)
    else:
        fname = sanitize_filename(src_path.name, ext)

    # If saving into same path in place, keep it as-is
    candidate = target_dir / fname
    same_file = False
    try:
        if candidate.exists() and candidate.resolve() == src_path.resolve():
            same_file = True
    except OSError:
        pass

    final_path = candidate if same_file else make_unique_path(target_dir, fname)
    if not same_file:
        tmp = final_path.with_suffix(final_path.suffix + ".tmp")
        shutil.copy2(src_path, tmp)
        os.replace(tmp, final_path)
        if remove_if_staged and is_staged_path(src_path, rt_dir=rt_dir):
            try:
                src_path.unlink(missing_ok=True)
            except OSError:
                pass

    # Mirror screenshots into ~/Screenshots for legacy consumers when saving to default folder
    if kind == "image" and target_dir.resolve() == (h / "Pictures" / "Screenshots").resolve():
        try:
            scr_mirror = h / "Screenshots"
            scr_mirror.mkdir(parents=True, exist_ok=True)
            shutil.copy2(final_path, scr_mirror / final_path.name)
        except OSError:
            pass

    if str(target_dir) not in (cfg["screenshots_dir"], cfg["recordings_dir"]):
        try:
            record_recent_dir(str(target_dir), home=h)
        except Exception:
            pass

    return {
        "ok": True,
        "path": str(final_path.resolve()),
        "dir": str(final_path.parent.resolve()),
        "name": final_path.name,
        "size": int(final_path.stat().st_size) if final_path.is_file() else 0,
    }


def pin_to_desktop_canvas(
    media_path: Path,
    *,
    title: str = "",
    home: Optional[Path] = None,
    ensure_running: bool = False,
) -> Dict[str, Any]:
    """Pin an image or recording card directly onto the live AitherOS Desktop Canvas."""
    h = home or Path.home()
    p = media_path.resolve()
    if not p.is_file():
        return {"ok": False, "error": "Media file does not exist"}

    state_p = h / ".config" / "awnix" / "desktop-canvas.json"
    state_p.parent.mkdir(parents=True, exist_ok=True)
    state: Dict[str, Any] = {"strokes": [], "notes": [], "pins": [], "bead_space": False, "globe_enabled": False}
    if state_p.is_file():
        try:
            loaded = json.loads(state_p.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(loaded, dict):
                state.update(loaded)
        except Exception:
            pass

    pins = list(state.get("pins") or [])
    ext = p.suffix.lower()
    is_img = ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")
    pin_id = uuid.uuid4().hex[:8]
    offset = (len(pins) % 6) * 34
    pin_obj: Dict[str, Any] = {
        "id": pin_id,
        "kind": "image" if is_img else "link",
        "x": 420 + offset,
        "y": 110 + offset,
        "path": str(p),
        "target": str(p),
        "name": (title or p.name)[:48],
        "zoomed": False,
        "pinned_at": time.time(),
    }
    pins.append(pin_obj)
    state["pins"] = pins
    _atomic_write_json(state_p, state)

    started = False
    if ensure_running:
        try:
            r = subprocess.run(
                ["systemctl", "--user", "is-active", "awnix-desktop-canvas.service"],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            if r.stdout.strip() != "active":
                subprocess.Popen(
                    ["systemctl", "--user", "start", "awnix-desktop-canvas.service"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                started = True
        except Exception:
            pass

    return {
        "ok": True,
        "pin_id": pin_id,
        "canvas_state": str(state_p),
        "started_service": started,
        "kind": pin_obj["kind"],
    }


def pin_to_aither_board(
    media_path: Path,
    *,
    title: str = "",
    board_title: str = "Capture Board",
    home: Optional[Path] = None,
) -> Dict[str, Any]:
    """Embed a screenshot (or video frame) into AitherDesk's ~/Aither Boards/capture-board.json (aither://canvas)."""
    h = home or Path.home()
    p = media_path.resolve()
    if not p.is_file():
        return {"ok": False, "error": "Media file does not exist"}

    ext = p.suffix.lower()
    raw_bytes: Optional[bytes] = None
    mime = "image/png"
    if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        raw_bytes = p.read_bytes()
        mime = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".gif": "image/gif",
        }.get(ext, "image/png")
    elif ext in (".mp4", ".webm", ".mkv", ".mov") and shutil.which("ffmpeg"):
        # Extract poster frame so video recordings can also land on AitherBoard
        r = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", "0.2", "-i", str(p), "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
            capture_output=True,
            timeout=8.0,
            check=False,
        )
        if r.returncode == 0 and r.stdout:
            raw_bytes = r.stdout
            mime = "image/png"

    if not raw_bytes:
        return {"ok": False, "error": "Could not encode image for AitherBoard"}

    # Probe image size for clean card sizing
    img_w, img_h = 560, 360
    try:
        from PIL import Image  # type: ignore
        import io
        with Image.open(io.BytesIO(raw_bytes)) as im:
            ow, oh = im.size
            scale = min(1.0, 640.0 / max(1, ow), 440.0 / max(1, oh))
            img_w = max(180, int(round(ow * scale)))
            img_h = max(120, int(round(oh * scale)))
    except Exception:
        pass

    boards_dir = h / "Aither Boards"
    boards_dir.mkdir(parents=True, exist_ok=True)
    board_id = "capture-board"
    board_file = boards_dir / f"{board_id}.json"
    now_ms = int(time.time() * 1000)
    board_doc: Dict[str, Any] = {
        "version": 2,
        "id": board_id,
        "kind": "board",
        "title": board_title,
        "createdAt": now_ms,
        "updatedAt": now_ms,
        "open": True,
        "visible": True,
        "bounds": {"x": 140, "y": 90, "width": 1180, "height": 760},
        "items": [],
        "text": "",
        "pins": [],
        "view": {"scale": 1, "x": 0, "y": 0},
        "windowView": {"x": 0, "y": 0},
        "grid": 16,
        "snap": True,
    }
    if board_file.is_file():
        try:
            loaded = json.loads(board_file.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(loaded, dict):
                board_doc.update(loaded)
        except Exception:
            pass

    items = list(board_doc.get("items") or [])
    n = len(items)
    col = n % 3
    row = n // 3
    data_url = f"data:{mime};base64,{base64.b64encode(raw_bytes).decode('ascii')}"
    item_id = f"cap-{uuid.uuid4().hex[:8]}"
    items.append(
        {
            "id": item_id,
            "type": "image",
            "x": 40 + col * 380,
            "y": 40 + row * 300,
            "w": img_w,
            "h": img_h,
            "dataUrl": data_url,
            "name": p.name[:120],
        }
    )
    board_doc["items"] = items
    board_doc["updatedAt"] = now_ms
    board_doc["open"] = True
    board_doc["visible"] = True

    _atomic_write_json(board_file, board_doc)
    return {
        "ok": True,
        "board_file": str(board_file),
        "board_id": board_id,
        "item_id": item_id,
        "item_count": len(items),
    }


def _gtk_dialog_script(mode: str, initial_dir: str, suggested_name: str = "") -> str:
    return f"""
import json, os, sys
from pathlib import Path
os.environ.setdefault("GDK_DISABLE", "vulkan")
os.environ.setdefault("GSK_RENDERER", "cairo")
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk

result = {{"ok": False, "path": ""}}
mode = {mode!r}
init_dir = {initial_dir!r}
sug_name = {suggested_name!r}

app = Gtk.Application(application_id="com.aitherium.awnix.picker", flags=Gio.ApplicationFlags.NON_UNIQUE)

def on_activate(a):
    win = Gtk.ApplicationWindow(application=a, title="Select Destination")
    win.set_default_size(1, 1)
    win.set_decorated(False)
    win.set_opacity(0.0)
    win.present()

    dlg = Gtk.FileDialog()
    dlg.set_title("Choose Save Folder" if mode == "folder" else "Save Capture As")
    dpath = Path(init_dir).expanduser()
    if dpath.is_dir():
        dlg.set_initial_folder(Gio.File.new_for_path(str(dpath)))
    if mode == "save" and sug_name:
        dlg.set_initial_name(sug_name)

    def _done_folder(d, res):
        try:
            f = d.select_folder_finish(res)
            if f is not None:
                p = f.get_path()
                if p:
                    result["ok"] = True
                    result["path"] = p
        except Exception:
            pass
        win.close()
        a.quit()

    def _done_save(d, res):
        try:
            f = d.save_finish(res)
            if f is not None:
                p = f.get_path()
                if p:
                    result["ok"] = True
                    result["path"] = p
        except Exception:
            pass
        win.close()
        a.quit()

    def _open():
        if mode == "folder":
            dlg.select_folder(win, None, _done_folder)
        else:
            dlg.save(win, None, _done_save)
        return False

    GLib.idle_add(_open)

app.connect("activate", on_activate)
app.run([])
print(json.dumps(result))
"""


def pick_folder_native(initial_dir: str = "", *, timeout: float = 120.0) -> Optional[str]:
    """Open a native GTK4 folder selection dialog (Hyprland portal-safe) and return chosen path or None."""
    init = str(Path(initial_dir).expanduser()) if initial_dir else str(Path.home())
    try:
        r = subprocess.run(
            [sys.executable, "-c", _gtk_dialog_script("folder", init)],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        for ln in reversed((r.stdout or "").splitlines()):
            ln = ln.strip()
            if ln.startswith("{"):
                doc = json.loads(ln)
                if doc.get("ok") and doc.get("path"):
                    return str(doc["path"])
    except Exception:
        pass
    return None


def pick_save_file_native(initial_dir: str = "", suggested_name: str = "capture.png", *, timeout: float = 120.0) -> Optional[str]:
    """Open a native GTK4 Save-As dialog and return chosen file path or None."""
    init = str(Path(initial_dir).expanduser()) if initial_dir else str(Path.home())
    try:
        r = subprocess.run(
            [sys.executable, "-c", _gtk_dialog_script("save", init, suggested_name)],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        for ln in reversed((r.stdout or "").splitlines()):
            ln = ln.strip()
            if ln.startswith("{"):
                doc = json.loads(ln)
                if doc.get("ok") and doc.get("path"):
                    return str(doc["path"])
    except Exception:
        pass
    return None
