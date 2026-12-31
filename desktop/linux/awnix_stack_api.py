#!/usr/bin/env python3
"""awnix_stack_api — Unified local stack bridge for AitherOS desktop surfaces (:9446 /api/stack/*).

Melts awdesk, awavatar, awask, awdecide, awrise/awroutine, awsettings, AitherBrowser +
Obscura + Chuzz, and Left/Right OS rail attachment modes into ONE fast loopback API
consumed by:
  - awcopilot right-hand rail (`awconnect-next`)
  - awcopilot browser extension (for deconfliction via `chromeOwnership.desktopRailsOwned`)
  - Left Aither rail (`awnix-shell-mode`)
  - `awnix-control-center` (`--tab aither`)
  - `awsh` / `awdesk` CLI verbs
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

for _wm_dir in (Path.home() / ".local" / "bin", Path(__file__).resolve().parent):
    _wm_s = str(_wm_dir)
    if _wm_dir.is_dir() and _wm_s not in sys.path:
        sys.path.insert(0, _wm_s)
try:
    import awnix_wm as _awnix_wm  # type: ignore
except Exception:
    _awnix_wm = None  # type: ignore

try:
    import awnix_awpack_manager as _awpack_mgr  # type: ignore
except Exception:
    _awpack_mgr = None  # type: ignore

AWDESK_URL = (os.environ.get("AWDESK_BRIDGE_URL") or f"http://127.0.0.1:{os.environ.get('AWDESK_BRIDGE_PORT', '47931')}").rstrip("/")
HARNESS_URL = (os.environ.get("AITHER_HARNESS_URL") or "http://127.0.0.1:8362").rstrip("/")
if HARNESS_URL.endswith(":10002"):
    HARNESS_URL = "http://127.0.0.1:8362"
OBSCURA_URL = (os.environ.get("AWDESK_OBSCURA_URL") or "http://127.0.0.1:3000").rstrip("/")
GENESIS_URL = (os.environ.get("AITHER_GENESIS_URL") or os.environ.get("GENESIS_URL") or "http://127.0.0.1:8001").rstrip("/")

CFG_DIR = Path.home() / ".config/awnix"
STATE_DIR = Path.home() / ".local/state/awnix"
AITHER_DIR = Path.home() / ".aither"
RAILS_CFG_PATH = CFG_DIR / "rails.json"
BROWSER_CFG_PATH = CFG_DIR / "browser.json"
DESKTOP_CFG_PATH = Path.home() / ".config/aither/desktop.json"
LAYOUT_MODE_PATH = CFG_DIR / "layout-mode.json"
ATTENTION_LEASE_PATH = STATE_DIR / "attention-lease.json"
ATTENTION_ACK_PATH = STATE_DIR / "attention-acks.json"
AWDECIDE_DB_PATH = Path(os.environ.get("AWDECIDE_DB") or str(AITHER_DIR / "awdecide.db"))
AWASK_DIR = AITHER_DIR / "decisions"
AWRUN_DIR = Path(os.environ.get("AWRUN_DIR") or str(AITHER_DIR / "awrun"))
AWLERT_DIR = Path(os.environ.get("AWLERT_DIR") or str(AITHER_DIR / "awlert"))
BRIEFS_INDEX_PATH = AITHER_DIR / "briefs/index.json"
RT_DIR = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")

VALID_RAIL_MODES = ("desk", "edge", "float")
VALID_BROWSERS = ("aitherbrowser", "chuzz", "chromium")

_AVATAR_CMD_MAP = {
    "toggle": "avatar.toggle",
    "dock": "avatar.dock",
    "frame": "avatar.frame-all",
    "stage": "stage.open",
    "cast": "cast.open",
    "row": "stage.row",
    "arc": "stage.arc",
    "pair": "stage.pair",
    "focus": "stage.focus",
    "reset": "stage.reset",
}


def _genesis_bearer_token() -> str:
    tok = (os.environ.get("AITHER_API_KEY") or "").strip()
    if tok:
        return tok
    auth_file = AITHER_DIR / "auth.json"
    if not auth_file.is_file():
        return ""
    try:
        ad = json.loads(auth_file.read_text(encoding="utf-8", errors="replace"))
        profs = ad.get("profiles") or {}
        active = profs.get(ad.get("active_profile") or "") if isinstance(profs, dict) else None
        return str((active or {}).get("access_token") or ad.get("access_token") or "").strip()
    except Exception:
        return ""


def _http_json(
    method: str,
    url: str,
    body: Optional[Dict[str, Any]] = None,
    *,
    timeout: float = 2.0,
) -> Tuple[bool, Any]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if url.startswith(GENESIS_URL):
        tok = _genesis_bearer_token()
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return True, json.loads(raw) if raw else {}
            except Exception:
                return True, {"raw": raw}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            err = json.loads(raw) if raw else {"error": f"HTTP {e.code}"}
        except Exception:
            err = {"error": raw or f"HTTP {e.code}"}
        return False, err
    except Exception as exc:
        return False, {"error": str(exc)}


def _run_cli(cmd: List[str], *, timeout: float = 4.0) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except FileNotFoundError:
        return 127, "", f"not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout after {timeout}s"
    except Exception as exc:
        return 1, "", str(exc)


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def read_rails_config(path: Optional[Path] = None) -> Dict[str, Any]:
    p = path if path is not None else RAILS_CFG_PATH
    cfg: Dict[str, Any] = {
        "left_mode": "desk",
        "right_mode": "desk",
        "updated_at": 0,
    }
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                if raw.get("left_mode") in VALID_RAIL_MODES:
                    cfg["left_mode"] = raw["left_mode"]
                if raw.get("right_mode") in VALID_RAIL_MODES:
                    cfg["right_mode"] = raw["right_mode"]
                if isinstance(raw.get("updated_at"), (int, float)):
                    cfg["updated_at"] = raw["updated_at"]
        except Exception:
            pass
    return cfg


_AWCOPILOT_CLASSES = (
    "chrome-127.0.0.1__copilot_sidepanel.html-Default",
    "chrome-hlmfknhcfhjjngckfpacgleffckpmphe__sidepanel.html-Default",
)


def _is_awcopilot_client(client: Dict[str, Any]) -> bool:
    cls = str(client.get("class") or "")
    if cls in _AWCOPILOT_CLASSES:
        return True
    return cls.startswith("chrome-") and ("__copilot_sidepanel.html" in cls or "__sidepanel.html" in cls)


def _is_detached_desk_panel_client(client: Dict[str, Any]) -> bool:
    """Match AitherBrowser's detached right assistant/awcopilot panel (`layout.detach-pane` panel)."""
    cls = str(client.get("class") or "").lower()
    if cls != "desk":
        return False
    title = str(client.get("title") or "").strip().lower()
    init_title = str(client.get("initialTitle") or "").strip().lower()
    return any(
        t == "assistant panel — aither"
        or t.startswith("assistant panel —")
        or t == "awcopilot — aither"
        for t in (title, init_title)
    )


def _is_aitherbrowser_client(client: Dict[str, Any]) -> bool:
    cls = str(client.get("class") or "").lower()
    if cls != "desk":
        return False
    title = str(client.get("title") or "")
    init_title = str(client.get("initialTitle") or "")
    return title.endswith("— AitherBrowser") or init_title in ("AitherBrowser", "Aither Browser")


def _read_hypr_clients(run_cli: Optional[Callable[..., Tuple[int, str, str]]] = None) -> List[Dict[str, Any]]:
    if run_cli is None and _awnix_wm is not None:
        return _awnix_wm.list_clients()
    runner = run_cli if run_cli is not None else _run_cli
    rc, out, _ = runner(["hyprctl", "clients", "-j"], timeout=1.5)
    if rc != 0 or not out:
        return []
    try:
        raw = json.loads(out)
    except Exception:
        return []
    return [c for c in raw if isinstance(c, dict)] if isinstance(raw, list) else []


def _read_active_monitor_rect(run_cli: Optional[Callable[..., Tuple[int, str, str]]] = None) -> Tuple[int, int, int, int, int]:
    mx, my, mw, mh, top_h = 0, 0, 1920, 1200, 36
    mons: Any = None
    if run_cli is None and _awnix_wm is not None:
        mons = _awnix_wm.hypr_json(["monitors"])
    else:
        runner = run_cli if run_cli is not None else _run_cli
        mrc, mout, _ = runner(["hyprctl", "monitors", "-j"], timeout=1.5)
        if mrc == 0 and mout:
            try:
                mons = json.loads(mout)
            except Exception:
                mons = None
    if isinstance(mons, list) and mons:
        try:
            mon = next((item for item in mons if isinstance(item, dict) and item.get("focused")), mons[0])
            scale = float(mon.get("scale") or 1.0) or 1.0
            mx = int(mon.get("x") or 0)
            my = int(mon.get("y") or 0)
            mw = int(round(int(mon.get("width") or 1920) / scale))
            mh = int(round(int(mon.get("height") or 1200) / scale))
            res = mon.get("reserved") or []
            if isinstance(res, list) and len(res) >= 2:
                top_h = max(0, int(res[1]))
        except Exception:
            pass
    return mx, my, mw, mh, top_h


def reconcile_right_mode_live(
    cfg: Dict[str, Any],
    *,
    run_cli: Optional[Callable[..., Tuple[int, str, str]]] = None,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Reconcile stale persisted right_mode when the detached AitherBrowser panel was manually closed/re-docked."""
    out = dict(cfg)
    if out.get("right_mode") not in ("edge", "float"):
        return out
    now = time.time() if now_ts is None else float(now_ts)
    updated_at = float(out.get("updated_at") or 0.0)
    if updated_at > 0 and (now - updated_at) < 2.0:
        return out
    clients = _read_hypr_clients(run_cli)
    if not clients:
        return out
    has_standalone = any(_is_awcopilot_client(c) and c.get("address") for c in clients)
    has_detached = any(_is_detached_desk_panel_client(c) and c.get("address") for c in clients)
    has_browser = any(_is_aitherbrowser_client(c) and c.get("address") for c in clients)
    if has_browser and not has_standalone and not has_detached:
        out["right_mode"] = "desk"
    return out


def apply_right_rail_mode_live(
    mode: str,
    *,
    run_cli: Optional[Callable[..., Tuple[int, str, str]]] = None,
    http_json: Optional[Callable[..., Tuple[bool, Any]]] = None,
    sleep_fn: Optional[Callable[[float], None]] = None,
) -> List[str]:
    """Apply right_mode ('desk' | 'edge' | 'float') directly via awdesk pane detach/attach + awnix_wm/Hyprland."""
    m = str(mode or "").strip().lower()
    if m not in VALID_RAIL_MODES:
        return []
    http_fn = http_json if http_json is not None else _http_json
    sleeper = sleep_fn if sleep_fn is not None else time.sleep
    clients = _read_hypr_clients(run_cli)
    if not clients:
        return []
    standalone = [c for c in clients if _is_awcopilot_client(c) and c.get("address")]
    detached_panels = [c for c in clients if _is_detached_desk_panel_client(c) and c.get("address")]
    browsers = [c for c in clients if _is_aitherbrowser_client(c) and c.get("address")]

    actions: List[str] = []
    cmds: List[str] = []

    if m == "desk":
        if standalone:
            ws_ids = set()
            for cp in standalone:
                addr = str(cp["address"])
                if cp.get("pinned"):
                    cmds.append(f"pin address:{addr}")
                if cp.get("floating") and not (_awnix_wm is not None and _awnix_wm.is_special_workspace(cp)):
                    cmds.append(f"settiled address:{addr}")
                ws = (cp.get("workspace") or {}).get("id")
                if isinstance(ws, int) and ws > 0:
                    ws_ids.add(ws)
            for c in browsers:
                ws = (c.get("workspace") or {}).get("id")
                if ws in ws_ids and c.get("floating") and not (_awnix_wm is not None and _awnix_wm.is_special_workspace(c)):
                    cmds.append(f"settiled address:{c['address']}")
        if detached_panels or (not standalone and browsers):
            ok, _ = http_fn(
                "POST",
                f"{AWDESK_URL}/commands/run",
                {"id": "layout.attach-pane", "arg": "panel"},
                timeout=1.5,
            )
            if ok:
                actions.append("awdesk:layout.attach-pane:panel")
    else:
        targets = list(standalone) + list(detached_panels)
        freshly_detached = False
        if not targets and browsers:
            ok, _ = http_fn(
                "POST",
                f"{AWDESK_URL}/commands/run",
                {"id": "layout.detach-pane", "arg": "panel"},
                timeout=1.5,
            )
            if ok:
                actions.append("awdesk:layout.detach-pane:panel")
                for _ in range(16):
                    sleeper(0.06)
                    polled = _read_hypr_clients(run_cli)
                    found = [c for c in polled if _is_detached_desk_panel_client(c) and c.get("address")]
                    if found:
                        targets = found
                        freshly_detached = True
                        break
        if not targets:
            return actions

        if m == "edge":
            mx, my, mw, mh, top_h = _read_active_monitor_rect(run_cli)
            rw = max(360, min(440, mw // 4))
            rh = max(480, mh - top_h - 12)
            rx = mx + max(0, mw - rw)
            ry = my + top_h
            for cp in targets:
                addr = str(cp["address"])
                if not cp.get("floating"):
                    cmds.append(f"setfloating address:{addr}")
                cmds.append(f"resizewindowpixel exact {rw} {rh},address:{addr}")
                cmds.append(f"movewindowpixel exact {rx} {ry},address:{addr}")
                if not cp.get("pinned"):
                    cmds.append(f"pin address:{addr}")
                if freshly_detached or _is_detached_desk_panel_client(cp):
                    cmds.append(f"focuswindow address:{addr}")
        else:  # float
            mon_rect: Optional[Tuple[int, int, int, int, int]] = None
            for cp in targets:
                addr = str(cp["address"])
                was_pinned = bool(cp.get("pinned"))
                was_floating = bool(cp.get("floating"))
                if was_pinned:
                    cmds.append(f"pin address:{addr}")
                if not was_floating:
                    cmds.append(f"setfloating address:{addr}")
                if freshly_detached or _is_detached_desk_panel_client(cp):
                    sz = cp.get("size") or [0, 0]
                    cw = int(sz[0] or 0) if len(sz) >= 1 else 0
                    ch = int(sz[1] or 0) if len(sz) >= 2 else 0
                    if freshly_detached or was_pinned or not was_floating or cw < 340 or ch < 440:
                        if mon_rect is None:
                            mon_rect = _read_active_monitor_rect(run_cli)
                        mx, my, mw, mh, top_h = mon_rect
                        fw = max(400, min(460, mw // 4))
                        fh = max(560, min(860, int((mh - top_h) * 0.76)))
                        fx = mx + max(24, mw - fw - 56)
                        fy = my + top_h + max(24, (mh - top_h - fh) // 2)
                        cmds.append(f"resizewindowpixel exact {fw} {fh},address:{addr}")
                        cmds.append(f"movewindowpixel exact {fx} {fy},address:{addr}")
                    cmds.append(f"focuswindow address:{addr}")

    if cmds:
        if run_cli is None and _awnix_wm is not None:
            _awnix_wm.hypr_batch([f"dispatch {cmd}" for cmd in cmds])
        else:
            runner = run_cli if run_cli is not None else _run_cli
            for cmd in cmds:
                runner(["hyprctl", "dispatch", *cmd.split(" ", 1)], timeout=1.2)
    return actions + cmds


def _signal_shell_rails(cfg: Optional[Dict[str, Any]] = None) -> List[str]:
    """Apply right_mode directly via awdesk + Hyprland so Desk/Edge/Float works whether or not awnix-shell-mode is running."""
    if isinstance(cfg, dict) and cfg.get("right_mode") in VALID_RAIL_MODES:
        return apply_right_rail_mode_live(str(cfg["right_mode"]))
    return []


def set_rails_mode(payload: Dict[str, Any], path: Optional[Path] = None) -> Tuple[int, Dict[str, Any]]:
    cur = read_rails_config(path=path)
    if path is None:
        cur = reconcile_right_mode_live(cur)
    side = str(payload.get("side") or "").strip().lower()
    mode = str(payload.get("mode") or "").strip().lower()
    if side in ("left", "right", "both", "all"):
        targets = ["left", "right"] if side in ("both", "all") else [side]
        for s in targets:
            k = f"{s}_mode"
            if mode == "toggle":
                cur[k] = VALID_RAIL_MODES[(VALID_RAIL_MODES.index(cur[k]) + 1) % len(VALID_RAIL_MODES)]
            elif mode in VALID_RAIL_MODES:
                cur[k] = mode
            else:
                return 400, {"ok": False, "error": f"invalid rail mode '{mode}'"}
    else:
        for k in ("left_mode", "right_mode"):
            if k in payload:
                v = str(payload[k] or "").strip().lower()
                if v == "toggle":
                    cur[k] = VALID_RAIL_MODES[(VALID_RAIL_MODES.index(cur[k]) + 1) % len(VALID_RAIL_MODES)]
                elif v in VALID_RAIL_MODES:
                    cur[k] = v
                else:
                    return 400, {"ok": False, "error": f"invalid {k} '{v}'"}
    cur["updated_at"] = round(time.time(), 3)
    _atomic_write_json(path if path is not None else RAILS_CFG_PATH, cur)
    applied: List[str] = []
    if path is None:
        applied = _signal_shell_rails(cur)
    return 200, {"ok": True, **cur, "applied": applied}


def read_browser_status(cfg_path: Optional[Path] = None) -> Dict[str, Any]:
    p = cfg_path if cfg_path is not None else BROWSER_CFG_PATH
    cfg: Dict[str, Any] = {
        "default": "aitherbrowser",
        "agent_engine": "obscura",
        "secondary": "chuzz",
        "obscura_url": OBSCURA_URL,
    }
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update(raw)
        except Exception:
            pass
    obs_ok, obs = _http_json("GET", f"{AWDESK_URL}/obscura/status", timeout=1.5)
    chuzz_bin = shutil.which("chuzz-gui") or (
        str(Path.home() / ".local/bin/chuzz-gui")
        if (Path.home() / ".local/bin/chuzz-gui").is_file()
        else ""
    )
    xdg_def = ""
    if shutil.which("xdg-settings"):
        rc, out, _ = _run_cli(["xdg-settings", "get", "default-web-browser"], timeout=1.5)
        if rc == 0:
            xdg_def = out
    return {
        "ok": True,
        "default": cfg.get("default", "aitherbrowser"),
        "xdg_default": xdg_def or "aither-browser.desktop",
        "agent_engine": cfg.get("agent_engine", "obscura"),
        "secondary": cfg.get("secondary", "chuzz"),
        "chuzz_installed": bool(chuzz_bin),
        "chuzz_bin": chuzz_bin,
        "obscura": obs if obs_ok and isinstance(obs, dict) else {"ok": False, "reachable": False, "url": OBSCURA_URL},
    }


def _read_zen_state() -> Tuple[bool, bool]:
    """Return (is_zen_mode, zen_bottom_dock_owned)."""
    zen = False
    bottom_dock = False
    if DESKTOP_CFG_PATH.is_file():
        try:
            raw = json.loads(DESKTOP_CFG_PATH.read_text(encoding="utf-8"))
            lm = str(raw.get("layout_mode") or "").strip().lower()
            mods = raw.get("modules") if isinstance(raw.get("modules"), dict) else {}
            zen = lm in ("zen", "minimal") or (
                not mods.get("left_rail", True) and not mods.get("mmo_hotbar", True)
            )
            bottom_dock = bool(mods.get("bottom_dock", zen)) and not bool(raw.get("bottom_dock_user_disabled", False))
        except Exception:
            pass
    return zen, bottom_dock


def _desktop_rails_running() -> bool:
    for pf in (RT_DIR / "awnix-shell-left.pid", RT_DIR / "awnix-shell-right-handle.pid"):
        if pf.is_file():
            try:
                pid = int(pf.read_text(encoding="utf-8").strip())
                if pid > 1 and Path(f"/proc/{pid}").exists():
                    return True
            except Exception:
                continue
    return False


_AWDECIDE_SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    key TEXT NOT NULL,
    kind TEXT NOT NULL,
    value TEXT,
    probability REAL NOT NULL,
    backend TEXT NOT NULL,
    state_sha TEXT NOT NULL,
    outcome INTEGER,
    brier REAL,
    resolved_at REAL
);
CREATE INDEX IF NOT EXISTS idx_decisions_resolved ON decisions(resolved_at);
"""


def _attention_fingerprint(source: str, kind: str, key: str) -> str:
    raw = f"{source.strip().lower()}|{kind.strip().lower()}|{key.strip().lower()}".encode("utf-8", "replace")
    return hashlib.sha256(raw).hexdigest()[:16]


def sync_awask_to_awdecide(
    *,
    decisions_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Idempotently mirror ~/.aither/decisions/d-*.json into ~/.aither/awdecide.db.

    Fixes the chronic 'awdecide Brier Ledger: resolved 0 / pending 0' split by
    recording open awask cards as pending rows and answered/closed cards as
    resolved Brier claims (comparing the owner's chosen key against the card's
    recommended/default prior). Safe to call on every poll — pure idempotent
    INSERT/UPDATE keyed by card id.
    """
    ddir = decisions_dir if decisions_dir is not None else AWASK_DIR
    dbp = db_path if db_path is not None else AWDECIDE_DB_PATH
    synced_new = 0
    synced_resolved = 0
    if not ddir.is_dir():
        return {"ok": True, "synced_new": 0, "synced_resolved": 0, "db": str(dbp)}
    try:
        dbp.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(dbp), timeout=2.0)
        con.executescript(_AWDECIDE_SCHEMA)
        existing = {
            row[0]: (row[1], row[2])
            for row in con.execute("SELECT id, outcome, probability FROM decisions").fetchall()
        }
        # First pass: compute empirical Laplace-smoothed per-bucket approval rates across
        # historical cards so priors stay calibrated against actual owner behavior.
        bucket_stats: Dict[str, List[int]] = {}
        card_records: List[Tuple[str, Dict[str, Any], float]] = []
        for fp in sorted(ddir.glob("d-*.json")):
            try:
                card = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                continue
            if not isinstance(card, dict):
                continue
            cid = str(card.get("id") or fp.stem).strip()
            if not cid:
                continue
            card_records.append((cid, card, fp.stat().st_mtime))
            st_pre = str(card.get("status") or "open").strip().lower()
            kd_pre = str(card.get("kind") or "decision").strip().lower()
            opts_pre = [o for o in (card.get("options") or []) if isinstance(o, dict)]
            has_rec = any(o.get("recommended") for o in opts_pre)
            bkey = "credential" if kd_pre == "credential" else ("recommended" if has_rec else "plain")
            if st_pre in ("answered", "cancelled", "expired"):
                rec_k = next((str(o.get("key") or "").strip() for o in opts_pre if o.get("recommended")), "")
                p_val = rec_k or str(card.get("default_key") or card.get("default") or "approve").strip()
                a_ch = str(card.get("answered_choice") or card.get("answer") or "").strip()
                hit = 0
                if st_pre == "answered":
                    if kd_pre == "credential" or not a_ch or not p_val or a_ch.lower() == p_val.lower():
                        hit = 1
                st_pair = bucket_stats.setdefault(bkey, [0, 0])
                st_pair[0] += hit
                st_pair[1] += 1

        def _calibrated_prior(bkey: str) -> float:
            hits, total = bucket_stats.get(bkey, [0, 0])
            if total >= 3:
                return round(max(0.05, min(0.95, (hits + 0.5) / (total + 1.0))), 4)
            return {"credential": 0.40, "recommended": 0.52, "plain": 0.14}.get(bkey, 0.20)

        for cid, card, mtime in card_records:
            status = str(card.get("status") or "open").strip().lower()
            kind = str(card.get("kind") or "decision").strip().lower()
            title = str(card.get("title") or card.get("headline") or cid).strip()
            dedupe_key = str(card.get("dedupe_key") or title[:80]).strip()
            opts = [o for o in (card.get("options") or []) if isinstance(o, dict)]
            rec_key = ""
            for o in opts:
                if o.get("recommended"):
                    rec_key = str(o.get("key") or "").strip()
                    break
            prior_val = rec_key or str(card.get("default_key") or card.get("default") or "approve").strip()
            bkey = "credential" if kind == "credential" else ("recommended" if rec_key else "plain")
            prior_p = _calibrated_prior(bkey)
            created_ts = float(card.get("created_at") or mtime)
            state_sha = hashlib.sha256(f"{cid}:{title}:{prior_val}".encode("utf-8", "replace")).hexdigest()[:16]

            ans_choice = str(card.get("answered_choice") or card.get("answer") or "").strip()
            ans_at = card.get("answered_at") or card.get("closed_at") or card.get("updated_at")
            outcome: Optional[int] = None
            brier: Optional[float] = None
            resolved_at: Optional[float] = None
            if status == "answered":
                if kind == "credential":
                    outcome = 1
                elif ans_choice and prior_val:
                    outcome = 1 if ans_choice.lower() == prior_val.lower() else 0
                else:
                    outcome = 1
                brier = (prior_p - outcome) ** 2
                resolved_at = float(ans_at) if isinstance(ans_at, (int, float)) else time.time()
            elif status in ("cancelled", "expired"):
                outcome = 0
                brier = (prior_p - 0) ** 2
                resolved_at = float(ans_at) if isinstance(ans_at, (int, float)) else time.time()

            if cid not in existing:
                con.execute(
                    "INSERT OR IGNORE INTO decisions "
                    "(id, ts, key, kind, value, probability, backend, state_sha, outcome, brier, resolved_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (cid, created_ts, dedupe_key, kind, prior_val, prior_p, "awask-bridge",
                     state_sha, outcome, brier, resolved_at),
                )
                synced_new += 1
                if outcome is not None:
                    synced_resolved += 1
            else:
                prev_out, prev_prob = existing[cid]
                if prev_out is None and outcome is not None:
                    con.execute(
                        "UPDATE decisions SET probability=?, outcome=?, brier=?, resolved_at=? WHERE id=?",
                        (prior_p, outcome, brier, resolved_at, cid),
                    )
                    synced_resolved += 1
                elif prev_out is not None and abs(float(prev_prob or 0) - prior_p) > 0.05:
                    new_brier = (prior_p - int(prev_out)) ** 2
                    con.execute(
                        "UPDATE decisions SET probability=?, brier=? WHERE id=? AND backend='awask-bridge'",
                        (prior_p, new_brier, cid),
                    )
        con.commit()
        con.close()
    except Exception as exc:
        return {"ok": False, "error": str(exc), "db": str(dbp)}
    return {"ok": True, "synced_new": synced_new, "synced_resolved": synced_resolved, "db": str(dbp)}


def read_attention_lease(path: Optional[Path] = None) -> Dict[str, Any]:
    """Read which UI surface currently holds primary interactive Decision focus."""
    p = path if path is not None else ATTENTION_LEASE_PATH
    default_surface = "awcopilot"
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                exp = float(raw.get("expires_at") or 0)
                if exp <= 0 or exp > time.time():
                    return {
                        "primary_surface": str(raw.get("surface") or default_surface),
                        "compact_left_rail": bool(raw.get("compact_left_rail", True)),
                        "suppress_desk_toasts": bool(raw.get("suppress_desk_toasts", True)),
                        "updated_at": raw.get("updated_at", 0),
                        "expires_at": exp,
                    }
        except Exception:
            pass
    return {
        "primary_surface": default_surface,
        "compact_left_rail": True,
        "suppress_desk_toasts": True,
        "updated_at": 0,
        "expires_at": 0,
    }


def set_attention_lease(payload: Dict[str, Any], path: Optional[Path] = None) -> Tuple[int, Dict[str, Any]]:
    surface = str(payload.get("surface") or "awcopilot").strip().lower()
    if surface not in ("awcopilot", "awdesk", "left_rail", "awsh", "portal", "none"):
        return 400, {"ok": False, "error": f"invalid attention surface '{surface}'"}
    ttl = max(30, min(int(payload.get("ttl_s") or 600), 86400))
    now = time.time()
    rec = {
        "surface": surface,
        "compact_left_rail": bool(payload.get("compact_left_rail", surface == "awcopilot")),
        "suppress_desk_toasts": bool(payload.get("suppress_desk_toasts", surface in ("awcopilot", "left_rail"))),
        "updated_at": round(now, 3),
        "expires_at": round(now + ttl, 3),
    }
    _atomic_write_json(path if path is not None else ATTENTION_LEASE_PATH, rec)
    return 200, {"ok": True, **rec}


def _read_attention_acks(path: Optional[Path] = None) -> Dict[str, float]:
    p = path if path is not None else ATTENTION_ACK_PATH
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                now = time.time()
                return {str(k): float(v) for k, v in raw.items() if isinstance(v, (int, float)) and float(v) > now}
        except Exception:
            pass
    return {}


def ack_attention_item(payload: Dict[str, Any], path: Optional[Path] = None) -> Tuple[int, Dict[str, Any]]:
    fp = str(payload.get("fingerprint") or payload.get("id") or "").strip()
    if not fp:
        return 400, {"ok": False, "error": "fingerprint or id required"}
    ttl = max(60, min(int(payload.get("ttl_s") or 3600), 7 * 86400))
    acks = _read_attention_acks(path=path)
    acks[fp] = round(time.time() + ttl, 3)
    _atomic_write_json(path if path is not None else ATTENTION_ACK_PATH, acks)
    return 200, {"ok": True, "fingerprint": fp, "muted_until": acks[fp]}


def get_decisions_payload() -> Dict[str, Any]:
    """Return merged awask Decision Cards + synced awdecide Brier reliability summary."""
    sync_awask_to_awdecide()
    cards: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_fps: set[str] = set()
    for base, path in ((AWDESK_URL, "/decisions"), (HARNESS_URL, "/decisions")):
        ok, data = _http_json("GET", f"{base}{path}", timeout=1.5)
        if not ok:
            continue
        items = data.get("decisions") if isinstance(data, dict) else (data if isinstance(data, list) else [])
        for c in items or []:
            if not isinstance(c, dict):
                continue
            cid = str(c.get("id") or "").strip()
            fp = _attention_fingerprint("awask", str(c.get("kind") or "decision"), str(c.get("dedupe_key") or c.get("title") or cid))
            if (cid and cid in seen_ids) or fp in seen_fps:
                continue
            if cid:
                seen_ids.add(cid)
            seen_fps.add(fp)
            cards.append({**c, "fingerprint": fp, "source_brick": "awask"})

    reliability_text = ""
    reliability_json: Dict[str, Any] = {}
    reliability_ok = False
    awdecide_bin = shutil.which("awdecide") or str(Path.home() / ".local/bin/awdecide")
    if Path(awdecide_bin).is_file():
        rc, out, err = _run_cli([awdecide_bin, "reliability"], timeout=3.0)
        reliability_ok = rc == 0
        reliability_text = out or err
        if rc == 0 and out:
            try:
                parsed = json.loads(out)
                if isinstance(parsed, dict):
                    reliability_json = parsed
            except Exception:
                pass
    return {
        "ok": True,
        "decisions": cards,
        "count": len(cards),
        "awdecide": {
            "installed": Path(awdecide_bin).is_file(),
            "ok": reliability_ok,
            "reliability": reliability_text,
            "summary": reliability_json,
        },
    }


def get_attention_payload() -> Dict[str, Any]:
    """Unified deduplicated Attention Bus merging awask + awdecide + awlert + failing awrise wakes."""
    decs = get_decisions_payload()
    routines = get_routines_payload()
    lease = read_attention_lease()
    acks = _read_attention_acks()

    items: List[Dict[str, Any]] = []
    seen_fps: set[str] = set()
    for c in decs.get("decisions") or []:
        fp = str(c.get("fingerprint") or _attention_fingerprint("awask", str(c.get("kind") or "decision"), str(c.get("id") or "")))
        seen_fps.add(fp)
        items.append({
            "id": str(c.get("id") or ""),
            "fingerprint": fp,
            "kind": str(c.get("kind") or "decision"),
            "source": "awask",
            "urgency": str(c.get("urgency") or "normal"),
            "title": str(c.get("title") or c.get("summary") or c.get("id") or "Decision"),
            "summary": str(c.get("summary") or ""),
            "created_at": c.get("created_at"),
            "options": c.get("options") or [],
            "acked": fp in acks,
            "action_surface": lease["primary_surface"],
        })

    # Coalesce failing awrise wakes into deduplicated alert items (1 per failing wake)
    for r in routines.get("routines") or []:
        fails = int(r.get("consecutive_failures") or 0)
        if fails <= 0:
            continue
        name = str(r.get("name") or "wake")
        fp = _attention_fingerprint("awrise", "wake_failure", name)
        if fp in seen_fps:
            continue
        seen_fps.add(fp)
        items.append({
            "id": f"wake:{name}",
            "fingerprint": fp,
            "kind": "wake_failure",
            "source": "awrise",
            "urgency": "high" if fails >= 3 else "normal",
            "title": f"Wake '{name}' failing ({fails}x)",
            "summary": str(r.get("last_reason") or r.get("last_state") or "failure")[:180],
            "created_at": r.get("last_started"),
            "options": [],
            "acked": fp in acks,
            "action_surface": lease["primary_surface"],
        })

    # Merge pending Genesis expedition gates into the unified Attention Bus
    ok_exp, exp_data = _http_json("GET", f"{GENESIS_URL}/expedition/list", timeout=1.5)
    if ok_exp and isinstance(exp_data, dict):
        exps = exp_data.get("expeditions") or exp_data.get("items") or []
        for ex in (exps if isinstance(exps, list) else [])[:10]:
            if not isinstance(ex, dict):
                continue
            eid = str(ex.get("id") or ex.get("expedition_id") or "").strip()
            if not eid or int(ex.get("pending_gates") or 0) <= 0:
                continue
            ok_g, gdata = _http_json("GET", f"{GENESIS_URL}/expedition/{eid}/decisions", timeout=1.5)
            gates = (gdata.get("decisions") or gdata.get("gates") or []) if ok_g and isinstance(gdata, dict) else []
            for g in (gates if isinstance(gates, list) else [])[:5]:
                if not isinstance(g, dict) or str(g.get("status") or "pending").lower() not in ("pending", "open"):
                    continue
                gid = str(g.get("id") or g.get("gate_id") or f"{eid}:gate")
                fp = _attention_fingerprint("genesis", "expedition_gate", gid)
                if fp in seen_fps:
                    continue
                seen_fps.add(fp)
                items.append({
                    "id": gid,
                    "fingerprint": fp,
                    "kind": "expedition_gate",
                    "source": "genesis",
                    "urgency": "high",
                    "title": str(g.get("title") or f"Expedition gate {eid}"),
                    "summary": str(g.get("summary") or g.get("reason") or "")[:180],
                    "created_at": g.get("created_at"),
                    "options": g.get("options") or [],
                    "acked": fp in acks,
                    "action_surface": lease["primary_surface"],
                })

    awlert_status: Dict[str, Any] = {"installed": False, "awdit_ok": False}
    awlert_bin = shutil.which("awlert") or str(Path.home() / ".local/bin/awlert")
    if Path(awlert_bin).is_file():
        rc, out, _ = _run_cli([awlert_bin, "status"], timeout=2.5)
        if rc == 0 and out:
            try:
                parsed = json.loads(out)
                if isinstance(parsed, dict):
                    awlert_status = {"installed": True, **parsed}
            except Exception:
                awlert_status = {"installed": True, "awdit_ok": False}

    active_items = [it for it in items if not it.get("acked")]
    return {
        "ok": True,
        "count": len(active_items),
        "total_count": len(items),
        "decision_count": decs["count"],
        "failing_wakes": routines["failing_count"],
        "items": active_items,
        "decisions": decs["decisions"],
        "awdecide": decs["awdecide"],
        "awlert": awlert_status,
        "lease": lease,
    }


def get_work_payload() -> Dict[str, Any]:
    """Instant (<50ms) unified local-first work stream: awrun + awflow + awrise + tracked threads."""
    rows: List[Dict[str, Any]] = []

    # 1. Active & failing awrise wakes (surface failing wakes first so EXPEDITIONS · RUNS never hides failures!)
    routines = get_routines_payload()
    failing_wakes = [r for r in (routines.get("routines") or []) if int(r.get("consecutive_failures") or 0) > 0]
    for r in failing_wakes[:6]:
        name = str(r.get("name") or "wake")
        fails = int(r.get("consecutive_failures") or 0)
        rows.append({
            "id": f"wake:{name}",
            "full_id": f"wake:{name}",
            "kind": "awrise",
            "title": name,
            "owner": "awrise",
            "pending_gates": 0,
            "status_raw": "failing",
            "status": f"failing {fails}x · every {r.get('every') or '?'}",
            "url": "http://127.0.0.1:9446/expeditions",
        })

    # 2. Live awrun queue (direct file read — <5ms, never spawns slow subprocesses)
    awrun_counts = {"queued": 0, "running": 0, "suspended": 0, "done": 0}
    if AWRUN_DIR.is_dir():
        for bucket in ("running", "claimed", "queued", "suspended"):
            bdir = AWRUN_DIR / bucket
            if not bdir.is_dir():
                continue
            for jf in sorted(bdir.glob("*.json"))[:10]:
                try:
                    rec = json.loads(jf.read_text(encoding="utf-8", errors="replace"))
                except Exception:
                    continue
                if not isinstance(rec, dict):
                    continue
                rid = str(rec.get("id") or jf.stem)
                st = "running" if bucket == "claimed" else bucket
                awrun_counts[st] = awrun_counts.get(st, 0) + 1
                rows.append({
                    "id": rid[:12],
                    "full_id": rid,
                    "kind": "awrun",
                    "title": str(rec.get("name") or rec.get("command") or rid)[:96],
                    "owner": str(rec.get("owner") or "awrun"),
                    "pending_gates": 0,
                    "status_raw": st,
                    "status": f"awrun · {st} · p{rec.get('priority', 50)}",
                    "url": "http://127.0.0.1:9446/expeditions",
                })

    # 3. Live awflow journals (/data/workflows and ~/.aither/flows)
    awflow_count = 0
    for fdir in (Path("/data/workflows"), AITHER_DIR / "flows"):
        if not fdir.is_dir():
            continue
        for jf in sorted(fdir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:8]:
            awflow_count += 1
            fid = jf.stem
            rows.append({
                "id": fid[:12],
                "full_id": fid,
                "kind": "awflow",
                "title": fid,
                "owner": "awflow",
                "pending_gates": 0,
                "status_raw": "journaled",
                "status": "awflow · journaled",
                "url": "http://127.0.0.1:9446/expeditions",
            })

    # 4. Upcoming scheduled awrise wakes (next due soonest) when no failures dominate
    healthy_wakes = sorted(
        [r for r in (routines.get("routines") or []) if r.get("enabled", True) and int(r.get("consecutive_failures") or 0) == 0],
        key=lambda r: float(r.get("due_in_s") if r.get("due_in_s") is not None else 999999),
    )
    for r in healthy_wakes[:4]:
        name = str(r.get("name") or "wake")
        due_s = r.get("due_in_s")
        due_lbl = f"due {int(due_s // 60)}m" if isinstance(due_s, (int, float)) and due_s >= 60 else (f"due {int(due_s)}s" if isinstance(due_s, (int, float)) else "scheduled")
        rows.append({
            "id": f"wake:{name}",
            "full_id": f"wake:{name}",
            "kind": "awrise",
            "title": name,
            "owner": "awrise",
            "pending_gates": 0,
            "status_raw": "scheduled",
            "status": f"wake · {r.get('last_state') or 'ready'} · {due_lbl}",
            "url": "http://127.0.0.1:9446/expeditions",
        })

    return {
        "ok": True,
        "count": len(rows),
        "failing_wakes": len(failing_wakes),
        "awrun": awrun_counts,
        "awflow_count": awflow_count,
        "awrise_count": routines["count"],
        "items": rows,
    }


def get_notebooks_payload() -> Dict[str, Any]:
    """Offline-first local Agent Notebooks (.anb) index + seal status."""
    rows: List[Dict[str, Any]] = []
    readable = False
    if BRIEFS_INDEX_PATH.is_file():
        try:
            raw = json.loads(BRIEFS_INDEX_PATH.read_text(encoding="utf-8", errors="replace"))
            readable = True
            entries = raw.get("entries") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
            if isinstance(entries, dict):
                entries = list(entries.values())
            for e in (entries or [])[:50]:
                if isinstance(e, dict):
                    rows.append(e)
        except Exception:
            pass
    nb_dir = AITHER_DIR / "notebooks"
    local_anb = sorted(nb_dir.glob("*.anb.json"), key=lambda p: p.stat().st_mtime, reverse=True) if nb_dir.is_dir() else []
    seen_nb = {str(r.get("notebook") or r.get("id") or "") for r in rows}
    for fp in local_anb[:30]:
        try:
            doc = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            continue
        nid = str(doc.get("id") or fp.stem.replace(".anb", ""))
        if nid in seen_nb:
            continue
        seen_nb.add(nid)
        rows.append({
            "notebook": nid,
            "name": str(doc.get("name") or nid),
            "created": str(doc.get("created_at") or ""),
            "status": str(doc.get("status") or "sealed" if doc.get("seal") else "local"),
            "sealed": bool(doc.get("seal")),
            "source_kind": str(doc.get("source_kind") or "local"),
            "genesis_notebook_id": doc.get("genesis_notebook_id"),
            "awshare": doc.get("awshare"),
            "path": str(fp),
        })
    # Merge live Genesis notebooks (:8001/notebooks/) so remote & local notebooks share one list
    genesis_count = 0
    ok_gn, gn_data = _http_json("GET", f"{GENESIS_URL}/notebooks/", timeout=1.5)
    if ok_gn:
        glist = gn_data.get("notebooks") if isinstance(gn_data, dict) else (gn_data if isinstance(gn_data, list) else [])
        for gn in (glist if isinstance(glist, list) else [])[:30]:
            if not isinstance(gn, dict):
                continue
            gid = str(gn.get("id") or gn.get("notebook_id") or "").strip()
            if not gid or gid in seen_nb:
                continue
            genesis_count += 1
            seen_nb.add(gid)
            rows.append({
                "notebook": gid,
                "name": str(gn.get("name") or gid),
                "created": str(gn.get("created_at") or gn.get("updated_at") or ""),
                "status": str(gn.get("status") or "genesis"),
                "sealed": bool((gn.get("metadata") or {}).get("seal")),
                "source_kind": "genesis",
                "genesis_notebook_id": gid,
            })
    return {
        "ok": True,
        "index_path": str(BRIEFS_INDEX_PATH),
        "index_readable": readable,
        "genesis_count": genesis_count,
        "count": len(rows),
        "notebooks": rows[:50],
    }


def replay_notebook_action(payload: Dict[str, Any], notebook_id: str = "") -> Tuple[int, Dict[str, Any]]:
    """Replay a sealed .anb notebook via awrun replay (or Genesis /notebooks/{id}/replay)."""
    nid = (notebook_id or str(payload.get("notebook_id") or payload.get("id") or "")).strip()
    if not nid or not re.match(r"^[A-Za-z0-9._:-]{1,128}$", nid):
        return 400, {"ok": False, "error": "valid notebook_id required"}
    awrun_bin = shutil.which("awrun") or str(Path.home() / ".local/bin/awrun")
    if Path(awrun_bin).is_file():
        cmd = [awrun_bin, "replay", nid, "--json"]
        if payload.get("local_only"):
            cmd.append("--local-only")
        rc, out, err = _run_cli(cmd, timeout=8.0)
        if out:
            try:
                parsed = json.loads(out)
                if isinstance(parsed, dict):
                    return (200 if parsed.get("ok") else 400), parsed
            except Exception:
                pass
        return (200 if rc == 0 else 500), {"ok": rc == 0, "notebook_id": nid, "output": out, "error": err}
    ok, res = _http_json("POST", f"{GENESIS_URL}/notebooks/{nid}/replay", {"base_run_id": "", "variables": {}, "keep_variant": True}, timeout=8.0)
    return (200 if ok else 502), {"ok": ok, "mode": "genesis", "notebook_id": nid, "result": res}


def get_kno_payload(query: str = "") -> Dict[str, Any]:
    """Offline Aither World lookup via awkno CLI."""
    awkno_bin = shutil.which("awkno") or str(Path.home() / ".local/bin/awkno")
    if not Path(awkno_bin).is_file():
        return {"ok": False, "installed": False, "query": query, "output": "awkno not installed"}
    q = (query or "").strip()
    cmd = [awkno_bin, "-k", q] if q else [awkno_bin, "--list"]
    rc, out, err = _run_cli(cmd, timeout=4.0)
    return {
        "ok": rc == 0,
        "installed": True,
        "query": q,
        "output": (out or err)[:4000],
    }


def get_audit_payload() -> Dict[str, Any]:
    """Live awdit hash-chain + awseal pubkey + awlert verification summary."""
    awlert_bin = shutil.which("awlert") or str(Path.home() / ".local/bin/awlert")
    awseal_bin = shutil.which("awseal") or str(Path.home() / ".local/bin/awseal")
    status: Dict[str, Any] = {}
    tail_lines: List[str] = []
    if Path(awlert_bin).is_file():
        rc, out, _ = _run_cli([awlert_bin, "status"], timeout=2.5)
        if rc == 0 and out:
            try:
                status = json.loads(out)
            except Exception:
                pass
        rc2, out2, _ = _run_cli([awlert_bin, "tail", "-n", "10"], timeout=2.5)
        if rc2 == 0 and out2:
            tail_lines = [l for l in out2.splitlines() if l.strip()][-10:]
    pubkey = str(status.get("awseal_pubkey") or "")
    if not pubkey and Path(awseal_bin).is_file():
        rc, out, _ = _run_cli([awseal_bin, "pubkey"], timeout=2.0)
        if rc == 0:
            pubkey = out.strip()
    decs_brier = get_decisions_payload().get("awdecide", {}).get("summary", {})
    return {
        "ok": True,
        "awdit_ok": bool(status.get("awdit_ok", False)),
        "awdit_records": status.get("awdit_records"),
        "awseal_pubkey": pubkey,
        "awlert": status,
        "awdecide": decs_brier,
        "brier_warning": bool(decs_brier and not decs_brier.get("beats_base_rate", True)),
        "recent": tail_lines,
    }


def get_twins_payload() -> Dict[str, Any]:
    """Live managed agent digital twins (Genesis /v1/agent/managed/twins + awrun ps)."""
    deployments: List[Dict[str, Any]] = []
    dep_dir = AWRUN_DIR / "deployments"
    if dep_dir.is_dir():
        for jf in sorted(dep_dir.glob("*.json")):
            try:
                rec = json.loads(jf.read_text(encoding="utf-8", errors="replace"))
                if isinstance(rec, dict):
                    deployments.append(rec)
            except Exception:
                continue
    genesis_twins: List[Dict[str, Any]] = []
    ok_gt, gt_data = _http_json("GET", f"{GENESIS_URL}/v1/agent/managed/twins", timeout=1.5)
    if ok_gt:
        raw_t = gt_data.get("twins") if isinstance(gt_data, dict) else (gt_data if isinstance(gt_data, list) else [])
        for tw in (raw_t if isinstance(raw_t, list) else [])[:30]:
            if isinstance(tw, dict):
                genesis_twins.append({**tw, "source": "genesis"})
    ws_active: Dict[str, Any] = {}
    ws_file = AITHER_DIR / "active-workspace.json"
    if ws_file.is_file():
        try:
            ws_active = json.loads(ws_file.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            pass
    return {
        "ok": True,
        "count": len(deployments) + len(genesis_twins),
        "deployments": deployments,
        "genesis_twins": genesis_twins,
        "genesis_count": len(genesis_twins),
        "active_workspace": ws_active,
    }


def answer_decision(payload: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    cid = str(payload.get("id") or "").strip()
    choice = str(payload.get("choice") or "").strip()
    note = str(payload.get("note") or "").strip()
    if not cid or not choice:
        return 400, {"ok": False, "error": "id and choice required"}

    # Try awdesk bridge first (works without extension pairing), then harness daemon (:8362)
    body = {"id": cid, "choice": choice, "note": note}
    for url in (
        f"{AWDESK_URL}/decisions/{cid}/answer",
        f"{AWDESK_URL}/decisions/answer",
        f"{HARNESS_URL}/decisions/{cid}/answer",
    ):
        ok, res = _http_json("POST", url, body, timeout=2.5)
        if ok:
            sync_awask_to_awdecide()
            return 200, {"ok": True, "delivered": True, "result": res}

    # Final fallback: awask CLI if installed
    awask_bin = shutil.which("awask") or str(Path.home() / ".local/bin/awask")
    if Path(awask_bin).is_file():
        cmd = [awask_bin, "answer", cid, choice]
        if note:
            cmd.extend(["--note", note])
        rc, out, err = _run_cli(cmd, timeout=4.0)
        if rc == 0:
            sync_awask_to_awdecide()
            return 200, {"ok": True, "delivered": True, "output": out}
        return 502, {"ok": False, "error": err or out or "awask failed"}
    return 502, {"ok": False, "error": "could not deliver decision answer to awdesk or harness"}


def get_routines_payload() -> Dict[str, Any]:
    """Return live awrise/awroutine schedules."""
    awrise_bin = shutil.which("awrise") or str(Path.home() / ".local/bin/awrise")
    routines: List[Dict[str, Any]] = []
    if Path(awrise_bin).is_file():
        rc, out, _ = _run_cli([awrise_bin, "list", "--json"], timeout=3.5)
        if rc == 0 and out:
            try:
                parsed = json.loads(out)
                if isinstance(parsed, dict):
                    for name, meta in parsed.items():
                        if isinstance(meta, dict):
                            routines.append({"name": name, **meta})
                elif isinstance(parsed, list):
                    routines = [x for x in parsed if isinstance(x, dict)]
            except Exception:
                pass
    if not routines:
        ok, data = _http_json("GET", f"{AWDESK_URL}/wakes", timeout=1.5)
        if ok and isinstance(data, dict):
            raw = data.get("wakes") or data.get("jobs") or []
            if isinstance(raw, list):
                routines = [x for x in raw if isinstance(x, dict)]
    failing = [r for r in routines if int(r.get("consecutive_failures") or 0) > 0]
    return {
        "ok": True,
        "installed": Path(awrise_bin).is_file(),
        "count": len(routines),
        "failing_count": len(failing),
        "routines": routines,
    }


def run_routine_action(payload: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    action = str(payload.get("action") or "").strip().lower()
    name = str(payload.get("name") or "").strip()
    if action not in ("run", "enable", "disable", "explain"):
        return 400, {"ok": False, "error": "action must be run|enable|disable|explain"}
    if not name or not re.match(r"^[A-Za-z0-9._:-]{1,96}$", name):
        return 400, {"ok": False, "error": "invalid routine name"}
    awrise_bin = shutil.which("awrise") or str(Path.home() / ".local/bin/awrise")
    if not Path(awrise_bin).is_file():
        return 503, {"ok": False, "error": "awrise not installed"}
    if action == "run":
        subprocess.Popen(
            [awrise_bin, "run", name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return 200, {"ok": True, "action": "run", "name": name, "started": True}
    rc, out, err = _run_cli([awrise_bin, action, name], timeout=4.0)
    return (200 if rc == 0 else 500), {"ok": rc == 0, "action": action, "name": name, "output": out, "error": err}


def get_settings_payload() -> Dict[str, Any]:
    """Return live awsettings key/value entries and sync status."""
    awsettings_bin = shutil.which("awsettings") or str(Path.home() / ".local/bin/awsettings")
    items: List[Dict[str, str]] = []
    status_lines: List[str] = []
    installed = Path(awsettings_bin).is_file()
    if installed:
        rc, out, _ = _run_cli([awsettings_bin, "list"], timeout=3.0)
        if rc == 0 and out:
            for ln in out.splitlines():
                if "=" in ln:
                    k, v = ln.split("=", 1)
                    items.append({"key": k.strip(), "value": v.strip()})
        _, st_out, st_err = _run_cli([awsettings_bin, "status"], timeout=3.0)
        status_lines = [s for s in (st_out + "\n" + st_err).splitlines() if s.strip()][:6]
    return {
        "ok": True,
        "installed": installed,
        "items": items,
        "status": status_lines,
    }


def run_settings_action(payload: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    action = str(payload.get("action") or "").strip().lower()
    awsettings_bin = shutil.which("awsettings") or str(Path.home() / ".local/bin/awsettings")
    if action == "open":
        cc = Path.home() / ".local/bin/awnix-control-center"
        if cc.is_file():
            subprocess.Popen([str(cc), "--tab", "aither"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            return 200, {"ok": True, "opened": "awnix-control-center"}
        ok, res = _http_json("POST", f"{AWDESK_URL}/commands/run", {"id": "settings.open"}, timeout=2.0)
        return (200 if ok else 502), {"ok": ok, "result": res}
    if action == "sync":
        ok, res = _http_json("POST", f"{AWDESK_URL}/commands/run", {"id": "aw.settings.sync"}, timeout=2.5)
        return (200 if ok else 502), {"ok": ok, "result": res}
    if action == "set":
        key = str(payload.get("key") or "").strip()
        val = str(payload.get("value") or "").strip()
        if not key or not re.match(r"^[A-Za-z0-9._-]{1,96}$", key):
            return 400, {"ok": False, "error": "invalid setting key"}
        if not Path(awsettings_bin).is_file():
            return 503, {"ok": False, "error": "awsettings not installed"}
        rc, out, err = _run_cli([awsettings_bin, "set", key, val], timeout=4.0)
        return (200 if rc == 0 else 500), {"ok": rc == 0, "key": key, "value": val, "output": out, "error": err}
    return 400, {"ok": False, "error": "action must be set|sync|open"}


def run_avatar_action(payload: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    action = str(payload.get("action") or "").strip().lower()
    if action == "speak":
        text = str(payload.get("text") or "").strip()
        if not text:
            return 400, {"ok": False, "error": "text required"}
        ok, res = _http_json("POST", f"{AWDESK_URL}/speak", {"text": text}, timeout=3.0)
        return (200 if ok else 502), {"ok": ok, "result": res}
    cid = _AVATAR_CMD_MAP.get(action)
    if not cid:
        return 400, {"ok": False, "error": f"unknown avatar action '{action}'"}
    ok, res = _http_json("POST", f"{AWDESK_URL}/commands/run", {"id": cid}, timeout=2.5)
    return (200 if ok else 502), {"ok": ok, "command": cid, "result": res}


def run_browser_action(payload: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    action = str(payload.get("action") or "open").strip().lower()
    url = str(payload.get("url") or "").strip()
    if action == "default":
        engine = str(payload.get("engine") or "").strip().lower()
        if engine not in VALID_BROWSERS:
            return 400, {"ok": False, "error": f"engine must be one of {VALID_BROWSERS}"}
        cur = read_browser_status()
        cfg = {
            "default": engine,
            "agent_engine": cur.get("agent_engine", "obscura"),
            "secondary": cur.get("secondary", "chuzz"),
            "obscura_url": OBSCURA_URL,
        }
        _atomic_write_json(BROWSER_CFG_PATH, cfg)
        return 200, {"ok": True, **cfg}
    if action == "obscura-sync":
        ok, res = _http_json("POST", f"{AWDESK_URL}/obscura/sync-session", {}, timeout=3.0)
        return (200 if ok else 502), {"ok": ok, "result": res}
    if action == "obscura-chrome":
        ok, res = _http_json("POST", f"{AWDESK_URL}/obscura/sync-from-chrome", {}, timeout=3.0)
        return (200 if ok else 502), {"ok": ok, "result": res}
    if action == "chuzz":
        chuzz_bin = shutil.which("chuzz-gui") or str(Path.home() / ".local/bin/chuzz-gui")
        if not Path(chuzz_bin).is_file():
            return 404, {"ok": False, "error": "chuzz-gui not found"}
        cmd = [chuzz_bin, url] if url else [chuzz_bin]
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return 200, {"ok": True, "launched": "chuzz-gui", "url": url}
    if action == "open":
        if url:
            ok, res = _http_json("POST", f"{AWDESK_URL}/browser/open", {"url": url}, timeout=2.5)
            return (200 if ok else 502), {"ok": ok, "result": res}
        ok, res = _http_json("POST", f"{AWDESK_URL}/commands/run", {"id": "browser.open"}, timeout=2.5)
        return (200 if ok else 502), {"ok": ok, "result": res}
    return 400, {"ok": False, "error": f"unknown browser action '{action}'"}


def _get_awpack_mgr() -> Any:
    global _awpack_mgr
    if _awpack_mgr is not None:
        return _awpack_mgr
    try:
        import awnix_awpack_manager as mod  # type: ignore
        _awpack_mgr = mod
    except Exception:
        _awpack_mgr = None
    return _awpack_mgr


def get_awpack_status_payload(
    *,
    live: bool = False,
    sync: bool = False,
    tier: Optional[str] = None,
) -> Dict[str, Any]:
    """Return signed `awpack` status, `aw*` stack inventory, and `awcode` presence."""
    mgr = _get_awpack_mgr()
    if mgr is None:
        return {
            "ok": False,
            "awpack_available": False,
            "updates_count": 0,
            "updates": [],
            "packages": [],
            "awcode": {"name": "awcode", "installed": False, "status": "not_installed"},
            "error": "awnix_awpack_manager module not available",
        }
    return mgr.get_awpack_status(live=bool(live), sync=bool(sync), tier=tier)


def run_awpack_check(payload: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    mgr = _get_awpack_mgr()
    if mgr is None:
        return 503, {"ok": False, "error": "awnix_awpack_manager module not available"}
    sync = bool(payload.get("sync", True))
    pkg = str(payload.get("package") or "").strip() or None
    kind = str(payload.get("kind") or "").strip() or None
    notify = bool(payload.get("notify", True))
    tier = str(payload.get("tier") or "").strip() or None
    res = mgr.check_updates(sync=sync, package=pkg, kind=kind, notify=notify, save_cache=True)
    if tier:
        res = mgr.filter_status_for_tier(res, tier=tier)
    if not res.get("ok") and not res.get("awpack_available", True):
        return 503, res
    return (200 if res.get("ok") else 502), res


def run_awpack_upgrade(payload: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    mgr = _get_awpack_mgr()
    if mgr is None:
        return 503, {"ok": False, "error": "awnix_awpack_manager module not available"}
    raw_pkgs = payload.get("packages")
    pkgs: Optional[List[str]] = None
    if isinstance(raw_pkgs, list):
        pkgs = [str(p).strip() for p in raw_pkgs if str(p).strip()]
    pkg = str(payload.get("package") or "").strip() or None
    kind = str(payload.get("kind") or "").strip() or None
    apply_flag = bool(payload.get("apply", False))
    dry_run = payload.get("dry_run")
    if dry_run is not None:
        dry_run = bool(dry_run)
    execute = bool(payload.get("execute", True))
    res = mgr.upgrade_packages(
        packages=pkgs,
        package=pkg,
        kind=kind,
        apply=apply_flag,
        dry_run=dry_run,
        execute=execute,
    )
    if not res.get("ok"):
        err = str(res.get("error") or "")
        if "Invalid package" in err or "required" in err:
            return 400, res
        if not res.get("available", True):
            return 503, res
        return 500, res
    return 200, res


def run_awpack_hold(payload: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    mgr = _get_awpack_mgr()
    if mgr is None:
        return 503, {"ok": False, "error": "awnix_awpack_manager module not available"}
    pkg = str(payload.get("package") or payload.get("name") or "").strip()
    if not pkg:
        return 400, {"ok": False, "error": "package is required"}
    action = str(payload.get("action") or "").strip().lower()
    if action == "unhold":
        want_hold = False
    elif action == "hold":
        want_hold = True
    else:
        want_hold = bool(payload.get("hold", True))
    version = str(payload.get("version") or "*").strip()
    res = mgr.hold_package(pkg, hold=want_hold, version=version)
    if not res.get("ok"):
        err = str(res.get("error") or "")
        if "Invalid" in err or "required" in err:
            return 400, res
        if not res.get("available", True):
            return 503, res
        return 500, res
    return 200, res


def run_awpack_rollback(payload: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    mgr = _get_awpack_mgr()
    if mgr is None:
        return 503, {"ok": False, "error": "awnix_awpack_manager module not available"}
    pkg = str(payload.get("package") or payload.get("name") or "").strip()
    if not pkg:
        return 400, {"ok": False, "error": "package is required"}
    dry_run = bool(payload.get("dry_run", False))
    execute = bool(payload.get("execute", True))
    res = mgr.rollback_package(pkg, dry_run=dry_run, execute=execute)
    if not res.get("ok"):
        err = str(res.get("error") or "")
        if "Invalid" in err or "required" in err:
            return 400, res
        if not res.get("available", True):
            return 503, res
        return 500, res
    return 200, res


def get_stack_summary() -> Dict[str, Any]:
    """Single aggregated snapshot of the unified AitherOS local stack for all desktop & browser surfaces."""
    desk_ok, desk_health = _http_json("GET", f"{AWDESK_URL}/health", timeout=1.5)
    _, desk_desktop = _http_json("GET", f"{AWDESK_URL}/desktop/status", timeout=1.5)
    decs = get_decisions_payload()
    routines = get_routines_payload()
    work = get_work_payload()
    notebooks = get_notebooks_payload()
    audit = get_audit_payload()
    twins = get_twins_payload()
    lease = read_attention_lease()
    settings = get_settings_payload()
    browser = read_browser_status()
    awpack_snap = get_awpack_status_payload(live=False)
    rails = reconcile_right_mode_live(read_rails_config())
    zen_mode, zen_dock = _read_zen_state()
    rails_running = _desktop_rails_running()
    stage = (desk_health.get("stage") or {}) if isinstance(desk_health, dict) else {}
    return {
        "ok": True,
        "awdesk": {
            "online": bool(desk_ok and isinstance(desk_health, dict) and desk_health.get("ok")),
            "url": AWDESK_URL,
            "phase": ((desk_health.get("lastState") or {}).get("phase") if isinstance(desk_health, dict) else None),
            "activity": ((desk_health.get("lastState") or {}).get("activity") if isinstance(desk_health, dict) else None),
            "memory_mb": ((desk_health.get("memory") or {}).get("totalMb") if isinstance(desk_health, dict) else None),
            "desktop": desk_desktop if isinstance(desk_desktop, dict) else {},
        },
        "awavatar": {
            "cli_installed": bool(shutil.which("awavatar")),
            "desk_avatar": desk_health.get("avatar") if isinstance(desk_health, dict) else None,
            "on_stage": stage.get("onStage") or [],
            "speaking": bool(stage.get("speaking")),
        },
        "awcode": awpack_snap.get("awcode") or {"name": "awcode", "installed": False, "status": "not_installed"},
        "awpack": {
            "available": bool(awpack_snap.get("awpack_available", False)),
            "repo_signed_verified": bool(awpack_snap.get("repo_signed_verified", False)),
            "total_packages": int(awpack_snap.get("total_packages") or 0),
            "installed_count": int(awpack_snap.get("installed_count") or 0),
            "updates_count": int(awpack_snap.get("updates_count") or 0),
            "held_count": int(awpack_snap.get("held_count") or 0),
            "yanked_count": int(awpack_snap.get("yanked_count") or 0),
            "by_kind": awpack_snap.get("by_kind") or {},
            "updated_at": awpack_snap.get("updated_at") or 0.0,
        },
        "decisions": {
            "open_count": decs["count"],
            "cards": decs["decisions"][:12],
            "awdecide": decs["awdecide"],
        },
        "attention": {
            "primary_surface": lease["primary_surface"],
            "compact_left_rail": lease["compact_left_rail"],
            "suppress_desk_toasts": lease["suppress_desk_toasts"],
            "open_decisions": decs["count"],
            "failing_wakes": routines["failing_count"],
        },
        "work": {
            "count": work["count"],
            "failing_wakes": work["failing_wakes"],
            "awrun": work["awrun"],
            "awflow_count": work["awflow_count"],
            "awrise_count": work["awrise_count"],
            "items": work["items"][:12],
        },
        "notebooks": {
            "count": notebooks["count"],
            "index_readable": notebooks["index_readable"],
            "recent": notebooks["notebooks"][:8],
        },
        "audit": {
            "awdit_ok": audit["awdit_ok"],
            "awdit_records": audit["awdit_records"],
            "awseal_pubkey": audit["awseal_pubkey"][:16] if audit["awseal_pubkey"] else "",
        },
        "twins": {
            "count": twins["count"],
            "deployments": twins["deployments"][:8],
        },
        "routines": {
            "installed": routines["installed"],
            "count": routines["count"],
            "failing_count": routines["failing_count"],
            "items": routines["routines"][:20],
        },
        "settings": settings,
        "browser": browser,
        "rails": {
            **rails,
            "running": rails_running,
        },
        "chromeOwnership": {
            "desktopRailsOwned": bool(rails_running or desk_ok),
            "zenMode": zen_mode,
            "zenTaskbarOwned": bool(zen_mode and zen_dock),
            "suppressExtensionLivingOsDock": True,
            "primaryDecisionSurface": lease["primary_surface"],
            "compactLeftRail": lease["compact_left_rail"],
            "host": "awnix",
        },
    }


def dispatch_get(path: str, query: str = "") -> Optional[Tuple[int, Dict[str, Any]]]:
    if path == "/api/stack/summary":
        return 200, get_stack_summary()
    if path == "/api/stack/attention":
        return 200, get_attention_payload()
    if path == "/api/stack/work":
        return 200, get_work_payload()
    if path == "/api/stack/notebooks":
        return 200, get_notebooks_payload()
    if path == "/api/stack/kno":
        import urllib.parse as _up
        qs = _up.parse_qs(query or "")
        q = (qs.get("q") or [""])[0]
        return 200, get_kno_payload(q)
    if path == "/api/stack/audit":
        return 200, get_audit_payload()
    if path == "/api/stack/twins":
        return 200, get_twins_payload()
    if path == "/api/stack/decisions":
        return 200, get_decisions_payload()
    if path == "/api/stack/routines":
        return 200, get_routines_payload()
    if path == "/api/stack/settings":
        return 200, get_settings_payload()
    if path == "/api/stack/browser":
        return 200, read_browser_status()
    if path == "/api/stack/rails":
        return 200, {"ok": True, **reconcile_right_mode_live(read_rails_config()), "running": _desktop_rails_running()}
    if path == "/api/stack/awpack/status":
        import urllib.parse as _up
        qs = _up.parse_qs(query or "")
        live = str((qs.get("live") or ["0"])[0]).strip().lower() in ("1", "true", "yes")
        sync = str((qs.get("sync") or ["0"])[0]).strip().lower() in ("1", "true", "yes")
        tier = (qs.get("tier") or [""])[0].strip() or None
        return 200, get_awpack_status_payload(live=live, sync=sync, tier=tier)
    if path == "/api/stack/awcode":
        st = get_awpack_status_payload(live=False)
        return 200, {"ok": True, **(st.get("awcode") or {"name": "awcode", "installed": False, "status": "not_installed"})}
    return None


def dispatch_post(path: str, data: Dict[str, Any]) -> Optional[Tuple[int, Dict[str, Any]]]:
    if path == "/api/stack/awpack/check":
        return run_awpack_check(data)
    if path == "/api/stack/awpack/upgrade":
        return run_awpack_upgrade(data)
    if path == "/api/stack/awpack/hold":
        return run_awpack_hold(data)
    if path == "/api/stack/awpack/rollback":
        return run_awpack_rollback(data)
    if path == "/api/stack/attention/lease":
        return set_attention_lease(data)
    if path == "/api/stack/attention/ack":
        return ack_attention_item(data)
    if path == "/api/stack/notebooks/replay":
        return replay_notebook_action(data)
    if path.startswith("/api/stack/notebooks/") and path.endswith("/replay"):
        nid = path[len("/api/stack/notebooks/"):-len("/replay")].strip("/")
        return replay_notebook_action(data, notebook_id=nid)
    if path == "/api/stack/kno":
        return 200, get_kno_payload(str(data.get("q") or data.get("query") or ""))
    if path == "/api/stack/desk/cmd":
        cid = str(data.get("id") or "").strip()
        if not cid:
            return 400, {"ok": False, "error": "id required"}
        body: Dict[str, Any] = {"id": cid}
        if data.get("arg") is not None:
            body["arg"] = str(data["arg"])
        if isinstance(data.get("args"), dict) and data["args"]:
            body["args"] = data["args"]
        ok, res = _http_json("POST", f"{AWDESK_URL}/commands/run", body, timeout=2.5)
        return (200 if ok else 502), {"ok": ok, "id": cid, "result": res}
    if path == "/api/stack/avatar":
        return run_avatar_action(data)
    if path == "/api/stack/decisions/answer":
        return answer_decision(data)
    if path == "/api/stack/routines/action":
        return run_routine_action(data)
    if path == "/api/stack/settings/action":
        return run_settings_action(data)
    if path == "/api/stack/browser/action":
        return run_browser_action(data)
    if path == "/api/stack/rails/mode":
        return set_rails_mode(data)
    return None
