#!/usr/bin/env python3
"""awnix_mesh_controller — Declarative, policy-driven AitherMesh node controller.

Manages three automatic fleet-recovery behaviors from one portable config file
(`~/.aither/mesh-controller.json`) with live state receipts (`~/.local/state/awnix/mesh-controller-state.json`):

1. **Tailscale / Headscale Auto-Rejoin (`tailscale_auto_rejoin`)**:
   When Tailscale is in `NoState` / `NeedsLogin` / `Stopped` and Headscale
   (`headscale_url`) becomes reachable again, automatically runs
   `tailscale up --accept-routes=false` (with cooldown) so the node rejoins
   AitherMesh cleanly without manual `sudo tailscale up`.

2. **Multi-Node RPC Pool (`rpc_pool_mode`: `auto` | `on` | `off`)**:
   Manages `awnix-rpc.service` (`ggml-rpc-server` on `:50054`).
   - `auto`: starts `awnix-rpc.service` ONLY when Tailscale is `Running` with >=1
     online peer AND local GPU VRAM utilization is below `rpc_max_vram_pct`
     (default 60%); stops it when mesh is offline or a local LLM/media job owns
     the GPU (saving ~178 MiB RAM + ~128 MiB VRAM).
   - `on`: keeps `awnix-rpc.service` active.
   - `off`: keeps `awnix-rpc.service` stopped.

3. **Cloud-Outage Failover Standby (`standby_failover_mode`: `auto` | `force_on` | `off`)**:
   Manages the 5 cloud-outage failover clones (`aither-standby-fusion-router`,
   `aither-standby-genesis`, `aither-standby-mcpgateway`,
   `aither-standby-cloudflared`, `aither-standby-api`). Never touches
   `aither-standby-mail.service` (sovereign Proton/AitherMail `:8205`).
   - `auto`: keeps the 5 standby clones running whenever Tailscale is down OR
     none of `primary_peers` are online; once a primary peer stays healthy for
     `standby_return_grace_s` (anti-flap grace window), cleanly stops the 5
     standby clones to reclaim ~450 MiB RAM.
   - `force_on`: keeps all 5 standby clones active (manual failover lock).
   - `off`: keeps all 5 standby clones stopped.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import ssl
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

SCHEMA_VERSION = 1

VALID_RPC_MODES = ("auto", "on", "off")
VALID_STANDBY_MODES = ("auto", "force_on", "off")

STANDBY_FAILOVER_UNITS: Tuple[str, ...] = (
    "aither-standby-fusion-router.service",
    "aither-standby-genesis.service",
    "aither-standby-mcpgateway.service",
    "aither-standby-cloudflared.service",
    "aither-standby-api.service",
)

RPC_SYSTEM_UNIT = "awnix-rpc.service"

DEFAULT_POLICY: Dict[str, Any] = {
    "schema": SCHEMA_VERSION,
    "enabled": True,
    "headscale_url": "https://hs.aitherium.com",
    "primary_peers": ["100.64.0.1", "100.64.0.2"],
    "tailscale_auto_rejoin": True,
    "tailscale_rejoin_cooldown_s": 120,
    "rpc_pool_mode": "auto",
    "rpc_max_vram_pct": 60,
    "standby_failover_mode": "auto",
    "standby_return_grace_s": 90,
    "reconcile_interval_s": 30,
}

_RECONCILE_LOCK = threading.Lock()


def policy_path(home: Optional[Path] = None) -> Path:
    h = home or Path.home()
    return h / ".aither" / "mesh-controller.json"


def state_path(home: Optional[Path] = None) -> Path:
    h = home or Path.home()
    return h / ".local" / "state" / "awnix" / "mesh-controller-state.json"


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def normalize_policy(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    out = dict(DEFAULT_POLICY)
    if not isinstance(raw, dict):
        return out
    if "enabled" in raw:
        out["enabled"] = bool(raw["enabled"])
    hs = str(raw.get("headscale_url") or out["headscale_url"]).strip().rstrip("/")
    if hs.startswith(("http://", "https://")):
        out["headscale_url"] = hs
    peers_raw = raw.get("primary_peers")
    if isinstance(peers_raw, str):
        peers_list = [p.strip() for p in peers_raw.split(",") if p.strip()]
        if peers_list:
            out["primary_peers"] = peers_list
    elif isinstance(peers_raw, list):
        peers_list = [str(p).strip() for p in peers_raw if str(p).strip()]
        if peers_list:
            out["primary_peers"] = peers_list
    if "tailscale_auto_rejoin" in raw:
        out["tailscale_auto_rejoin"] = bool(raw["tailscale_auto_rejoin"])
    for key, lo, hi in (
        ("tailscale_rejoin_cooldown_s", 15, 3600),
        ("rpc_max_vram_pct", 10, 98),
        ("standby_return_grace_s", 0, 3600),
        ("reconcile_interval_s", 10, 600),
    ):
        if key in raw:
            try:
                out[key] = max(lo, min(hi, int(raw[key])))
            except (TypeError, ValueError):
                pass
    rpc_m = str(raw.get("rpc_pool_mode") or out["rpc_pool_mode"]).strip().lower()
    if rpc_m in VALID_RPC_MODES:
        out["rpc_pool_mode"] = rpc_m
    sb_m = str(raw.get("standby_failover_mode") or out["standby_failover_mode"]).strip().lower()
    if sb_m in VALID_STANDBY_MODES:
        out["standby_failover_mode"] = sb_m
    out["schema"] = SCHEMA_VERSION
    return out


def load_policy(*, home: Optional[Path] = None) -> Dict[str, Any]:
    p = policy_path(home)
    if not p.is_file():
        return dict(DEFAULT_POLICY)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        return normalize_policy(raw if isinstance(raw, dict) else {})
    except Exception:
        return dict(DEFAULT_POLICY)


def save_policy(updates: Dict[str, Any], *, home: Optional[Path] = None) -> Dict[str, Any]:
    cur = load_policy(home=home)
    merged = dict(cur)
    if isinstance(updates, dict):
        for k, v in updates.items():
            if v is not None:
                merged[k] = v
    norm = normalize_policy(merged)
    _atomic_write_json(policy_path(home), norm)
    return norm


def load_state(*, home: Optional[Path] = None) -> Dict[str, Any]:
    p = state_path(home)
    if not p.is_file():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def save_state(st: Dict[str, Any], *, home: Optional[Path] = None) -> None:
    try:
        _atomic_write_json(state_path(home), st)
    except Exception:
        pass


def _find_tailscale() -> str:
    for cand in (shutil.which("tailscale"), "/usr/bin/tailscale", "/usr/local/bin/tailscale"):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return ""


def probe_headscale(url: str, timeout: float = 2.5) -> bool:
    """Return True if Headscale responds over HTTPS (any HTTP status, including 200/404)."""
    base = str(url or "").strip().rstrip("/")
    if not base.startswith(("http://", "https://")):
        return False
    ctx = ssl.create_default_context()
    for path in ("/health", "/key?v=152"):
        req = urllib.request.Request(f"{base}{path}", headers={"User-Agent": "awnix-mesh-controller/1"})
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                if int(getattr(resp, "status", 0)) > 0:
                    return True
        except urllib.error.HTTPError as he:
            if 200 <= int(he.code or 0) < 500:
                return True
        except Exception:
            continue
    return False


def probe_tailscale() -> Dict[str, Any]:
    ts = _find_tailscale()
    out: Dict[str, Any] = {
        "installed": bool(ts),
        "backend_state": "NotInstalled" if not ts else "Unknown",
        "running": False,
        "self_ip": "",
        "online_peers": [],
        "peer_ips": {},
    }
    if not ts:
        return out
    try:
        raw = subprocess.check_output([ts, "status", "--json"], text=True, stderr=subprocess.DEVNULL, timeout=4.0)
        d = json.loads(raw)
        bstate = str(d.get("BackendState") or "Unknown")
        out["backend_state"] = bstate
        out["running"] = bstate == "Running"
        s = d.get("Self") or {}
        s_ips = [str(x) for x in (s.get("TailscaleIPs") or []) if "." in str(x)]
        out["self_ip"] = s_ips[0] if s_ips else ""
        online_peers: List[str] = []
        peer_ips: Dict[str, bool] = {}
        for _k, p in (d.get("Peer") or {}).items():
            on = bool(p.get("Online", False))
            host = str(p.get("HostName") or "").strip().lower()
            for ip in (p.get("TailscaleIPs") or []):
                ips = str(ip).strip()
                if "." in ips:
                    peer_ips[ips] = on
                    if on and ips not in online_peers:
                        online_peers.append(ips)
            if host:
                peer_ips[host] = on
        out["online_peers"] = online_peers
        out["peer_ips"] = peer_ips
    except Exception as exc:
        out["error"] = str(exc)[:140]
    return out


def probe_tcp(host: str, port: int, timeout: float = 1.2) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def probe_primary_peers(
    ts_info: Dict[str, Any],
    primary_peers: Sequence[str],
    *,
    tcp_probe: Callable[[str, int], bool] = probe_tcp,
) -> List[str]:
    """Return list of configured primary peers that are live right now."""
    if not ts_info.get("running"):
        return []
    peer_map = ts_info.get("peer_ips") or {}
    healthy: List[str] = []
    for peer in primary_peers:
        key = str(peer).strip()
        if not key:
            continue
        if peer_map.get(key) or peer_map.get(key.lower()):
            # Confirm live socket reachability (Rule 1: never rely on cached online flag alone)
            if tcp_probe(key, 22) or tcp_probe(key, 8001) or tcp_probe(key, 8310) or tcp_probe(key, 443):
                healthy.append(key)
    return healthy


def probe_gpu_vram_pct() -> Optional[int]:
    if not shutil.which("nvidia-smi"):
        return None
    try:
        raw = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=2.0,
        ).strip().splitlines()
        if not raw:
            return None
        parts = [float(x.strip()) for x in raw[0].split(",")[:2]]
        if len(parts) == 2 and parts[1] > 0:
            return int(round((parts[0] / parts[1]) * 100.0))
    except Exception:
        pass
    return None


def _is_unit_active(unit: str, *, system: bool = False) -> bool:
    argv = ["systemctl", "is-active", unit] if system else ["systemctl", "--user", "is-active", unit]
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=4.0, check=False)
        return r.stdout.strip() == "active"
    except Exception:
        return False


def _unit_exists(unit: str, *, system: bool = False) -> bool:
    if system:
        return any((Path(d) / unit).exists() for d in ("/usr/lib/systemd/system", "/etc/systemd/system"))
    h = Path.home()
    return any((p / unit).exists() for p in (h / ".config/systemd/user", Path("/usr/lib/systemd/user")))


def _set_system_unit(unit: str, want_active: bool) -> Tuple[bool, str]:
    verb = "start" if want_active else "stop"
    argv = ["sudo", "-n", "systemctl", verb, unit]
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=15.0, check=False)
        if r.returncode == 0:
            return True, f"system:{verb}:{unit}"
        return False, (r.stderr or r.stdout or f"rc={r.returncode}").strip()[:180]
    except Exception as exc:
        return False, str(exc)[:180]


def _set_user_units(units: Sequence[str], want_active: bool) -> Tuple[bool, str]:
    existing = [u for u in units if _unit_exists(u, system=False)]
    if not existing:
        return True, "no_installed_units"
    verb = "start" if want_active else "stop"
    argv = ["systemctl", "--user", verb, *existing]
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=45.0, check=False)
        if r.returncode == 0:
            return True, f"user:{verb}:{len(existing)}"
        return False, (r.stderr or r.stdout or f"rc={r.returncode}").strip()[:180]
    except Exception as exc:
        return False, str(exc)[:180]


def _run_tailscale_up() -> Tuple[bool, str]:
    ts = _find_tailscale()
    if not ts:
        return False, "tailscale_not_installed"
    for argv in (
        ["sudo", "-n", ts, "up", "--accept-routes=false"],
        [ts, "up", "--accept-routes=false"],
    ):
        try:
            r = subprocess.run(argv, capture_output=True, text=True, timeout=20.0, check=False)
            if r.returncode == 0:
                return True, "tailscale_up_ok"
            err = (r.stderr or r.stdout or "").strip()
            if "sudo:" not in err.lower():
                return False, err[:180] or f"rc={r.returncode}"
        except Exception as exc:
            return False, str(exc)[:180]
    return False, "tailscale_up_failed"


def compute_reconcile_plan(
    policy: Dict[str, Any],
    obs: Dict[str, Any],
    prev_state: Dict[str, Any],
    *,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Pure, deterministic decision function for the Mesh Controller (100% unit-testable)."""
    ts_now = time.time() if now is None else float(now)
    pol = normalize_policy(policy)
    ts_running = bool(obs.get("tailscale_running"))
    bstate = str(obs.get("backend_state") or "Unknown")
    hs_up = bool(obs.get("headscale_reachable"))
    online_peers = list(obs.get("online_peers") or [])
    healthy_primaries = list(obs.get("healthy_primaries") or [])
    gpu_vram_pct = obs.get("gpu_vram_pct")
    rpc_active = bool(obs.get("rpc_active"))
    rpc_installed = bool(obs.get("rpc_installed", True))
    standby_active_count = int(obs.get("standby_active_count") or 0)
    standby_total = int(obs.get("standby_total") or len(STANDBY_FAILOVER_UNITS))

    actions: List[Dict[str, Any]] = []
    next_state = dict(prev_state or {})

    if not pol["enabled"]:
        return {
            "enabled": False,
            "actions": [],
            "next_state": next_state,
            "desired": {"rpc_active": rpc_active, "standby_active": standby_active_count > 0, "tailscale_rejoin": False},
            "reason": "controller_disabled",
        }

    # 1. Tailscale auto-rejoin when Headscale comes back online
    want_rejoin = False
    last_rejoin = float(prev_state.get("last_rejoin_attempt") or 0.0)
    rejoin_cd = float(pol["tailscale_rejoin_cooldown_s"])
    if (
        pol["tailscale_auto_rejoin"]
        and (not ts_running)
        and bstate in ("NoState", "NeedsLogin", "Stopped", "Unknown")
        and hs_up
        and (ts_now - last_rejoin) >= rejoin_cd
    ):
        want_rejoin = True
        actions.append({"kind": "tailscale_rejoin", "reason": f"headscale_reachable_while_{bstate}"})
        next_state["last_rejoin_attempt"] = ts_now

    # 2. Multi-node llama.cpp RPC pool (:50054)
    rpc_mode = pol["rpc_pool_mode"]
    vram_ceiling = int(pol["rpc_max_vram_pct"])
    vram_ok = (gpu_vram_pct is None) or (int(gpu_vram_pct) < vram_ceiling)
    if rpc_mode == "on":
        want_rpc = True
        rpc_reason = "policy_on"
    elif rpc_mode == "off":
        want_rpc = False
        rpc_reason = "policy_off"
    else:
        want_rpc = bool(ts_running and len(online_peers) > 0 and vram_ok)
        if not ts_running or not online_peers:
            rpc_reason = "auto_mesh_offline"
        elif not vram_ok:
            rpc_reason = f"auto_vram_busy_{gpu_vram_pct}pct"
        else:
            rpc_reason = "auto_mesh_online_headroom_ok"

    if rpc_installed and (want_rpc != rpc_active):
        actions.append({
            "kind": "rpc_service",
            "unit": RPC_SYSTEM_UNIT,
            "want_active": want_rpc,
            "reason": rpc_reason,
        })

    # 3. Cloud-outage Failover Standby 5 clones (mail :8205 is NEVER touched)
    sb_mode = pol["standby_failover_mode"]
    grace_s = float(pol["standby_return_grace_s"])
    prim_since = float(prev_state.get("primary_healthy_since") or 0.0)

    if sb_mode == "force_on":
        want_standby = True
        sb_reason = "policy_force_on"
        next_state["primary_healthy_since"] = 0.0
    elif sb_mode == "off":
        want_standby = False
        sb_reason = "policy_off"
        next_state["primary_healthy_since"] = 0.0
    else:
        # auto failover + graceful anti-flap return
        if ts_running and len(healthy_primaries) > 0:
            if prim_since <= 0.0:
                prim_since = ts_now
            next_state["primary_healthy_since"] = prim_since
            elapsed = ts_now - prim_since
            if elapsed >= grace_s:
                want_standby = False
                sb_reason = f"auto_primaries_healthy_{int(elapsed)}s"
            else:
                want_standby = standby_active_count > 0
                sb_reason = f"auto_return_grace_{int(grace_s - elapsed)}s_left"
        else:
            next_state["primary_healthy_since"] = 0.0
            want_standby = True
            sb_reason = "auto_mesh_or_primaries_down"

    if standby_total > 0:
        if want_standby and standby_active_count < standby_total:
            actions.append({
                "kind": "standby_units",
                "units": list(STANDBY_FAILOVER_UNITS),
                "want_active": True,
                "reason": sb_reason,
            })
        elif (not want_standby) and standby_active_count > 0:
            actions.append({
                "kind": "standby_units",
                "units": list(STANDBY_FAILOVER_UNITS),
                "want_active": False,
                "reason": sb_reason,
            })

    return {
        "enabled": True,
        "actions": actions,
        "next_state": next_state,
        "desired": {
            "tailscale_rejoin": want_rejoin,
            "rpc_active": want_rpc,
            "rpc_reason": rpc_reason,
            "standby_active": want_standby,
            "standby_reason": sb_reason,
        },
        "reason": "planned",
    }


def collect_live_observation(policy: Dict[str, Any], *, probe_hs: bool = True) -> Dict[str, Any]:
    ts_info = probe_tailscale()
    hs_up = probe_headscale(policy["headscale_url"]) if (probe_hs and not ts_info.get("running")) else bool(ts_info.get("running"))
    healthy_primaries = probe_primary_peers(ts_info, policy.get("primary_peers") or [])
    gpu_vram_pct = probe_gpu_vram_pct()
    rpc_inst = _unit_exists(RPC_SYSTEM_UNIT, system=True)
    rpc_act = _is_unit_active(RPC_SYSTEM_UNIT, system=True) if rpc_inst else False
    sb_installed = [u for u in STANDBY_FAILOVER_UNITS if _unit_exists(u, system=False)]
    sb_active = [u for u in sb_installed if _is_unit_active(u, system=False)]
    return {
        "tailscale_installed": bool(ts_info.get("installed")),
        "tailscale_running": bool(ts_info.get("running")),
        "backend_state": str(ts_info.get("backend_state") or "Unknown"),
        "self_ip": str(ts_info.get("self_ip") or ""),
        "online_peers": list(ts_info.get("online_peers") or []),
        "headscale_reachable": bool(hs_up),
        "healthy_primaries": healthy_primaries,
        "gpu_vram_pct": gpu_vram_pct,
        "rpc_installed": rpc_inst,
        "rpc_active": rpc_act,
        "standby_installed": sb_installed,
        "standby_active": sb_active,
        "standby_active_count": len(sb_active),
        "standby_total": len(sb_installed),
    }


def get_controller_status(*, home: Optional[Path] = None, probe_hs: bool = True) -> Dict[str, Any]:
    pol = load_policy(home=home)
    prev = load_state(home=home)
    obs = collect_live_observation(pol, probe_hs=probe_hs)
    plan = compute_reconcile_plan(pol, obs, prev)
    return {
        "ok": True,
        "policy_path": str(policy_path(home)),
        "policy": pol,
        "observation": obs,
        "desired": plan["desired"],
        "pending_actions": plan["actions"],
        "last_reconcile_at": prev.get("last_reconcile_at"),
        "last_actions": prev.get("last_actions") or [],
    }


def reconcile_mesh_controller(*, dry_run: bool = False, home: Optional[Path] = None) -> Dict[str, Any]:
    with _RECONCILE_LOCK:
        pol = load_policy(home=home)
        prev = load_state(home=home)
        obs = collect_live_observation(pol, probe_hs=True)
        now = time.time()
        plan = compute_reconcile_plan(pol, obs, prev, now=now)
        executed: List[Dict[str, Any]] = []

        if not dry_run:
            for act in plan["actions"]:
                kind = act.get("kind")
                ok_a = False
                detail = ""
                if kind == "tailscale_rejoin":
                    ok_a, detail = _run_tailscale_up()
                elif kind == "rpc_service":
                    ok_a, detail = _set_system_unit(str(act.get("unit") or RPC_SYSTEM_UNIT), bool(act.get("want_active")))
                elif kind == "standby_units":
                    ok_a, detail = _set_user_units(act.get("units") or STANDBY_FAILOVER_UNITS, bool(act.get("want_active")))
                executed.append({**act, "ok": ok_a, "detail": detail})

            next_st = dict(plan["next_state"])
            next_st["last_reconcile_at"] = now
            if executed:
                next_st["last_actions"] = executed[-12:]
            save_state(next_st, home=home)

            # Re-read fast local unit states after applying actions
            if executed:
                obs = collect_live_observation(pol, probe_hs=False)

        return {
            "ok": True,
            "dry_run": dry_run,
            "policy_path": str(policy_path(home)),
            "policy": pol,
            "observation": obs,
            "desired": plan["desired"],
            "planned_actions": plan["actions"],
            "executed_actions": executed,
        }


def start_background_reconciler(stop_event: Optional[threading.Event] = None) -> threading.Thread:
    """Start a lightweight daemon thread that reconciles mesh policy on its configured interval."""
    ev = stop_event or threading.Event()

    def _loop() -> None:
        # Initial settle delay on service boot
        if ev.wait(8.0):
            return
        while not ev.is_set():
            interval = 30
            try:
                pol = load_policy()
                interval = max(10, min(600, int(pol.get("reconcile_interval_s") or 30)))
                if pol.get("enabled", True):
                    reconcile_mesh_controller(dry_run=False)
            except Exception:
                pass
            if ev.wait(float(interval)):
                break

    th = threading.Thread(target=_loop, daemon=True, name="awnix-mesh-controller")
    th.start()
    return th


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="AitherMesh declarative node controller")
    ap.add_argument("cmd", nargs="?", default="status", choices=["status", "reconcile"])
    ap.add_argument("--dry-run", action="store_true")
    ns = ap.parse_args()
    res = reconcile_mesh_controller(dry_run=ns.dry_run) if ns.cmd == "reconcile" else get_controller_status()
    print(json.dumps(res, indent=2))
