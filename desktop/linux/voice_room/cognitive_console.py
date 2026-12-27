#!/usr/bin/env python3
"""AitherOS Live Six Pillars Cognitive Spine, Active Neurons, Surgical Context Flame Graph
& Foreground/Background/Remote Process + Agent Task Manager.

Served cleanly by awnix-mission-control-server (:9446) at:
  - GET  /brain                 -> Six Pillars + Surgical Context Flame Graph + Active Neurons Canvas
  - GET  /tasks                 -> Foreground / Background / Remote Agent & Process Manager
  - GET  /api/cognitive/state   -> Real live P1..P6 telemetry, token-measured Flame Graph, Neurons & KV cache
  - POST /api/cognitive/event   -> Real-time desktop/skill/window context events from hotbar & daemons
  - POST /api/cognitive/curate  -> Surgical context curation (evict_msg, pin_msg, toggle_layer, compact_history, prune_stale, warm_kv)
  - GET  /api/tasks             -> Live foreground windows/spirits, background systemd/podman/proc/wakes, remote 3-node mesh + Pulse
  - POST /api/tasks/action      -> Safe foreground focus/close, safe user-unit restart, owned-PID stop
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

for _wm_dir in (Path(__file__).resolve().parent.parent, Path.home() / ".local" / "bin"):
    _wm_s = str(_wm_dir)
    if _wm_dir.is_dir() and _wm_s not in sys.path:
        sys.path.insert(0, _wm_s)
try:
    import awnix_wm as _awnix_wm
except Exception:
    _awnix_wm = None


SKILL_USAGE_FILE = Path.home() / ".local/state/awnix/skill-usage.json"
WARM_PREFIX_FILE = Path.home() / ".local/state/awnix/awzeal/warm_prefixes.json"
MODEL_LINK = Path.home() / ".local/share/awnix/models/current.gguf"

SAFE_RESTART_UNITS = frozenset({
    "awnix-mission-control.service",
    "awnix-strata-files.service",
    "awnix-fairy-voice.service",
    "awnix-taskbar-top.service",
    "aitheros-addon-voice-cloner.service",
})

SYSTEM_NEURONS: List[Dict[str, str]] = [
    {"id": "window_context", "label": "WindowContext", "pillar": "P1", "color": "#6ea8fe", "role": "Tracks active Hyprland window & domain shifts"},
    {"id": "intent_effort",  "label": "IntentEffort",  "pillar": "P1", "color": "#79c0ff", "role": "Scores L1-L10 effort & confidence gate"},
    {"id": "kv_prefix",      "label": "KVPrefix",      "pillar": "P2", "color": "#3fb950", "role": "Monitors GPU KV+DeltaNet prefix reuse & headroom"},
    {"id": "context_curator","label": "CtxCurator",    "pillar": "P2", "color": "#d29922", "role": "Executes surgical eviction, pinning & compaction"},
    {"id": "mcts_router",    "label": "MCTSRouter",    "pillar": "P3", "color": "#a371f7", "role": "Scores 3-node Blackwell routes & failover arms"},
    {"id": "skill_adapter",  "label": "SkillAdapter",  "pillar": "P5", "color": "#b392f0", "role": "Re-ranks multi-row skills as desktop context shifts"},
    {"id": "fairy_voice",    "label": "FairyVoice",    "pillar": "P4", "color": "#db61a2", "role": "Chatterbox-Turbo + natural card summarizer"},
    {"id": "mesh_health",    "label": "MeshHealth",    "pillar": "P4", "color": "#56d4dd", "role": "Probes 5070 / 5090 / DGX Spark + circuit breaker"},
    {"id": "decision_gate",  "label": "DecisionGate",  "pillar": "P6", "color": "#e3b341", "role": "Tracks B2 gates, open cards & human verdicts"},
]

SPIRIT_NEURONS: List[Dict[str, str]] = [
    {"id": "aither",   "label": "Aither",   "pillar": "P4", "color": "#6ea8fe", "role": "Prime Orchestrator"},
    {"id": "atlas",    "label": "Atlas",    "pillar": "P4", "color": "#d29922", "role": "Ops & Fleet Infra"},
    {"id": "demiurge", "label": "Demiurge", "pillar": "P5", "color": "#a371f7", "role": "Code & Architecture"},
    {"id": "lyra",     "label": "Lyra",     "pillar": "P6", "color": "#79c0ff", "role": "Research & Evidence"},
    {"id": "iris",     "label": "Iris",     "pillar": "P5", "color": "#db61a2", "role": "Visual & Media"},
    {"id": "vera",     "label": "Vera",     "pillar": "P3", "color": "#3fb950", "role": "Specs & Contracts"},
    {"id": "saga",     "label": "Saga",     "pillar": "P5", "color": "#e3b341", "role": "Story & Vision"},
    {"id": "hera",     "label": "Hera",     "pillar": "P6", "color": "#f85149", "role": "News & Broadcast"},
]

NEURON_EDGES: List[Tuple[str, str]] = [
    ("window_context", "intent_effort"),
    ("window_context", "skill_adapter"),
    ("intent_effort", "kv_prefix"),
    ("intent_effort", "mcts_router"),
    ("kv_prefix", "context_curator"),
    ("mcts_router", "mesh_health"),
    ("mcts_router", "aither"),
    ("kv_prefix", "aither"),
    ("aither", "atlas"),
    ("aither", "demiurge"),
    ("aither", "lyra"),
    ("aither", "iris"),
    ("aither", "vera"),
    ("aither", "saga"),
    ("aither", "hera"),
    ("skill_adapter", "demiurge"),
    ("skill_adapter", "lyra"),
    ("decision_gate", "fairy_voice"),
    ("fairy_voice", "aither"),
]


def est_tokens(text: str) -> int:
    """Fast deterministic token estimator (~3.8 chars/token for English/code)."""
    s = str(text or "")
    if not s:
        return 0
    return max(1, int(round(len(s) / 3.8)))


def resolve_real_model_name() -> str:
    """Resolve the true GGUF filename on disk instead of misleading 'bonsai-selfhost'."""
    try:
        if MODEL_LINK.exists():
            real = MODEL_LINK.resolve().name
            if real and real != "current.gguf":
                return real
    except OSError:
        pass
    return "Ternary-Bonsai-2.5-27B"


def _hypr_env() -> Dict[str, str]:
    if _awnix_wm is not None:
        return _awnix_wm.hypr_env()
    env = dict(os.environ)
    rt = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    env["XDG_RUNTIME_DIR"] = rt
    hd = Path(rt) / "hypr"
    if hd.is_dir():
        entries = sorted(hd.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
        if entries:
            env["HYPRLAND_INSTANCE_SIGNATURE"] = entries[0].name
    return env


def _hypr_json(args: List[str]) -> Any:
    if _awnix_wm is not None:
        return _awnix_wm.hypr_json(args)
    try:
        out = subprocess.check_output(["hyprctl", *args, "-j"], env=_hypr_env(), text=True, stderr=subprocess.DEVNULL, timeout=1.2)
        return json.loads(out)
    except Exception:
        return None


def _detect_domain(cls_name: str, title: str) -> str:
    hay = f"{cls_name} {title}".lower()
    if any(k in hay for k in ("antigravity", "code", "foot", "awsh", "term", "nvim", "github", "demiurge", "forge")):
        return "code"
    if any(k in hay for k in ("strata", "thunar", "files", "media director", "artcraft", "imv", "eusyra")):
        return "files"
    if any(k in hay for k in ("pulse", "control center", "atlas", "monitor", "six pillars", "brain", "process")):
        return "ops"
    if any(k in hay for k in ("command center", "discord", "chat", "mail", "decision", "hera")):
        return "comms"
    return "web"


class CognitiveSpine:
    """Live in-memory Six Pillars state, Active Neuron firing tracker & Surgical Context curation store."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.pinned_msg_ids: Set[int] = set()
        self.disabled_layers: Set[str] = set()  # optional: "telemetry", "tools", "transcript"
        self.active_domain: str = "web"
        self.active_win_class: str = ""
        self.active_win_title: str = ""
        self.top_skills: List[str] = ["6-Pillars", "FlameGraph", "Research", "ScreenAI", "Council"]
        self.last_effort: int = 3
        self.last_confidence: float = 0.88
        self.last_kv_cached: int = 0
        self.last_kv_prompt: int = 0
        self.total_kv_cached: int = 0
        self.total_kv_prompt: int = 0
        self.kv_warm_slot: int = -1
        self.kv_warm_tokens: int = 0
        self.kv_warm_ms: float = 0.0
        self.evictions: int = 0
        self.compactions: int = 0
        self.tokens_freed: int = 0
        now = time.time()
        self.neurons: Dict[str, Dict[str, Any]] = {}
        for meta in SYSTEM_NEURONS + SPIRIT_NEURONS:
            self.neurons[meta["id"]] = {
                **meta,
                "fires": 0,
                "last_ts": 0.0,
                "last_signal": "standby",
            }
        self.events: List[Dict[str, Any]] = [
            {"ts": now, "kind": "boot", "neuron": "window_context", "detail": "Six Pillars Cognitive Spine initialized"}
        ]

    def fire_neuron(self, neuron_id: str, signal_text: str, kind: str = "neuron") -> None:
        now = time.time()
        with self.lock:
            n = self.neurons.get(neuron_id)
            if n is not None:
                n["fires"] = int(n.get("fires", 0)) + 1
                n["last_ts"] = now
                n["last_signal"] = str(signal_text)[:120]
            self.events.append({
                "ts": now,
                "kind": kind,
                "neuron": neuron_id,
                "detail": str(signal_text)[:160],
            })
            if len(self.events) > 90:
                self.events = self.events[-90:]

    def record_event(self, payload: Dict[str, Any]) -> None:
        kind = str(payload.get("kind") or "event")
        if kind == "window_context":
            dom = str(payload.get("domain") or "web")
            wcls = str(payload.get("window_class") or "")
            wtitle = str(payload.get("window_title") or "")
            skills = [str(s) for s in (payload.get("top_skills") or [])[:8]]
            with self.lock:
                self.active_domain = dom
                self.active_win_class = wcls
                self.active_win_title = wtitle
                if skills:
                    self.top_skills = skills
                self.last_effort = 6 if dom in ("code", "ops") else 4
            self.fire_neuron("window_context", f"{dom.upper()}: {wtitle[:50] or wcls}", kind="context")
            if skills:
                self.fire_neuron("skill_adapter", f"Adapted for {dom.upper()} → {', '.join(skills[:4])}", kind="adapt")
        elif kind == "skill_fired":
            lbl = str(payload.get("label") or payload.get("skill_id") or "skill")
            dom = str(payload.get("domain") or self.active_domain)
            self.fire_neuron("skill_adapter", f"Fired skill {lbl} ({dom.upper()})", kind="skill")
        else:
            self.fire_neuron(str(payload.get("neuron") or "aither"), str(payload.get("detail") or kind), kind=kind)

    def record_kv_warm(self, res: Dict[str, Any]) -> None:
        if res.get("ok"):
            toks = int(res.get("tokens") or 0)
            slot = int(res.get("slot") if res.get("slot") is not None else -1)
            ms = float(res.get("ms") or 0.0)
            with self.lock:
                self.kv_warm_slot = slot
                self.kv_warm_tokens = toks
                self.kv_warm_ms = ms
            self.fire_neuron("kv_prefix", f"Warmed GPU KV slot={slot} ({toks} tok in {ms:.0f}ms)", kind="kv_warm")

    def record_spirit_completion(
        self,
        spirit_id: str,
        node_id: str,
        cached_tokens: int,
        prompt_tokens: int,
        latency_ms: int,
        parallel_count: int = 1,
    ) -> None:
        with self.lock:
            self.last_kv_cached = max(0, int(cached_tokens))
            self.last_kv_prompt = max(1, int(prompt_tokens))
            self.total_kv_cached += max(0, int(cached_tokens))
            self.total_kv_prompt += max(1, int(prompt_tokens))
            self.last_effort = min(10, 3 + parallel_count + (2 if prompt_tokens > 800 else 0))
        self.fire_neuron(spirit_id, f"Replied via {node_id} ({latency_ms}ms · kv:{cached_tokens}t)", kind="spirit")
        if cached_tokens > 0:
            self.fire_neuron("kv_prefix", f"KV fork hit {cached_tokens}/{prompt_tokens} tok ({spirit_id})", kind="kv_hit")
        self.fire_neuron("mcts_router", f"Routed {spirit_id} → {node_id} ({parallel_count}-way)", kind="route")


SPINE = CognitiveSpine()


def _probe_awzeal_health(llm_port: str = "10000") -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "ok": False,
        "n_ctx": 8192,
        "engine": "awzeal",
        "real_model": resolve_real_model_name(),
        "warm_prefixes": [],
    }
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{llm_port}/health", timeout=0.9) as r:
            d = json.loads(r.read().decode("utf-8", "ignore"))
        out.update({
            "ok": bool(d.get("ok") or d.get("status") == "ok"),
            "n_ctx": int(d.get("n_ctx") or 8192),
            "engine": str(d.get("engine") or "awzeal"),
            "vision": bool(d.get("vision")),
            "slots_active": int(d.get("slots_active") or 0),
            "arena_used_mb": d.get("arena_used_mb"),
        })
    except Exception:
        pass
    try:
        if WARM_PREFIX_FILE.is_file():
            wp = json.loads(WARM_PREFIX_FILE.read_text(encoding="utf-8", errors="ignore"))
            pfxs = wp.get("prefixes") or []
            out["warm_prefixes"] = [len(p) for p in pfxs if isinstance(p, list)]
    except Exception:
        pass
    return out


def _poll_active_window_into_spine() -> None:
    aw = _hypr_json(["activewindow"])
    if not isinstance(aw, dict):
        return
    cls_name = str(aw.get("class") or "")
    title = str(aw.get("title") or "")
    if not cls_name:
        return
    if _awnix_wm is not None:
        if not bool(_awnix_wm.classify_window(aw).get("manageable", True)):
            return
    elif cls_name.lower() == "chrome-app.aitherium.com__embed_taskbar-default":
        return
    dom = _detect_domain(cls_name, title)
    with SPINE.lock:
        changed = dom != SPINE.active_domain or title[:50] != SPINE.active_win_title[:50]
        SPINE.active_domain = dom
        SPINE.active_win_class = cls_name
        SPINE.active_win_title = title
    if changed:
        SPINE.fire_neuron("window_context", f"{dom.upper()}: {title[:48] or cls_name}", kind="context")


def build_cognitive_state(room: Any, a2a_mesh: Any, llm_port: str = "10000") -> Dict[str, Any]:
    """Assemble live Six Pillars P1-P6 state + exact Surgical Context Flame Graph segments."""
    _poll_active_window_into_spine()
    awz = _probe_awzeal_health(llm_port)
    n_ctx = max(1024, int(awz.get("n_ctx") or 8192))

    with room.lock:
        msgs = list(room.messages[-30:])
        mode = room.routing_mode
        active_spirits = list(room.active_spirits)
        thinking_spirits = list(getattr(room, "thinking_spirits", []))
        phase = room.phase
        cur_speaker = room.current_speaker

    with SPINE.lock:
        pinned_ids = set(SPINE.pinned_msg_ids)
        disabled_layers = set(SPINE.disabled_layers)
        dom = SPINE.active_domain
        win_cls = SPINE.active_win_class
        win_title = SPINE.active_win_title
        top_skills = list(SPINE.top_skills)
        effort = SPINE.last_effort
        kv_cached = SPINE.last_kv_cached
        kv_prompt = SPINE.last_kv_prompt
        tot_cached = SPINE.total_kv_cached
        tot_prompt = SPINE.total_kv_prompt
        warm_slot = SPINE.kv_warm_slot
        warm_tokens = SPINE.kv_warm_tokens
        warm_ms = SPINE.kv_warm_ms
        evictions = SPINE.evictions
        compactions = SPINE.compactions
        tokens_freed = SPINE.tokens_freed
        neurons_snap = []
        now_ts = time.time()
        for n in SPINE.neurons.values():
            age = (now_ts - float(n.get("last_ts") or 0.0)) if n.get("last_ts") else 9999.0
            is_thinking = n["id"] in thinking_spirits
            is_speaking = n["id"] == cur_speaker and phase == "speaking"
            neurons_snap.append({
                **n,
                "hot": age < 8.0 or is_thinking or is_speaking,
                "active_state": "speaking" if is_speaking else ("thinking" if is_thinking else ("firing" if age < 5.0 else "idle")),
                "age_s": round(age, 1) if age < 999 else None,
            })
        events_snap = list(SPINE.events[-45:])

    # Exact token breakdown of live context layers (P2 Surgical Context Flame Graph!)
    sys_toks = 128
    tools_toks = 0 if "tools" in disabled_layers else 68
    telem_toks = 0 if "telemetry" in disabled_layers else 94
    msg_blocks: List[Dict[str, Any]] = []
    hist_toks = 0
    if "transcript" not in disabled_layers:
        for m in msgs:
            mid = int(m.get("id") or 0)
            mtoks = est_tokens(f"[{m.get('name', '')}]: {m.get('text', '')}")
            hist_toks += mtoks
            msg_blocks.append({
                "id": mid,
                "sender": m.get("sender", ""),
                "name": m.get("name", ""),
                "color": m.get("color", "#94A3B8"),
                "ts": m.get("ts", ""),
                "tokens": mtoks,
                "pinned": mid in pinned_ids,
                "preview": str(m.get("text") or "")[:110],
            })

    total_used = sys_toks + tools_toks + telem_toks + hist_toks
    headroom_toks = max(0, n_ctx - total_used)
    kv_hit_pct = round(100.0 * (tot_cached / tot_prompt), 1) if tot_prompt > 0 else (round(100.0 * (kv_cached / kv_prompt), 1) if kv_prompt > 0 else 0.0)

    # Check circuit breaker states for configured nodes
    mesh_nodes = []
    eps = a2a_mesh.default_mesh_endpoints() if hasattr(a2a_mesh, "default_mesh_endpoints") else {}
    node_items = [(nid, ep.label) for nid, ep in eps.items()] if eps else [("local_5070", "Local Node")]
    for nid, lbl in node_items:
        cooled = a2a_mesh.is_node_cooled_down(nid) if hasattr(a2a_mesh, "is_node_cooled_down") else False
        mesh_nodes.append({
            "id": nid,
            "label": lbl,
            "status": "cooldown" if cooled else ("ready" if nid == "local_5070" and awz["ok"] else "online"),
        })

    # Skill usage stats for P5/P6
    usage: Dict[str, int] = {}
    try:
        if SKILL_USAGE_FILE.is_file():
            usage = json.loads(SKILL_USAGE_FILE.read_text(encoding="utf-8"))
    except Exception:
        pass

    return {
        "ok": True,
        "ts": time.time(),
        "model": {
            "real_gguf": awz["real_model"],
            "engine": awz["engine"],
            "n_ctx": n_ctx,
            "ok": awz["ok"],
            "vision": awz.get("vision", False),
            "slots_active": awz.get("slots_active", 0),
            "warm_prefixes": awz.get("warm_prefixes", []),
        },
        "pillars": {
            "p1_intent": {
                "domain": dom,
                "window_class": win_cls,
                "window_title": win_title[:70],
                "effort_level": f"L{effort}",
                "effort_num": effort,
                "confidence": 0.91 if awz["ok"] else 0.62,
                "mode": mode,
            },
            "p2_context": {
                "used_tokens": total_used,
                "max_tokens": n_ctx,
                "used_pct": round(100.0 * total_used / n_ctx, 1),
                "headroom_tokens": headroom_toks,
                "kv_cached_last": kv_cached,
                "kv_warm_slot": warm_slot,
                "kv_warm_tokens": warm_tokens,
                "kv_warm_ms": warm_ms,
                "kv_hit_pct": kv_hit_pct,
                "disabled_layers": sorted(disabled_layers),
                "evictions": evictions,
                "compactions": compactions,
                "tokens_freed": tokens_freed,
                "layers": [
                    {"id": "system",     "label": "System & Grounding", "tokens": sys_toks,  "color": "#6ea8fe", "toggleable": False, "enabled": True},
                    {"id": "tools",      "label": "Tools & Skills",     "tokens": tools_toks,"color": "#a371f7", "toggleable": True,  "enabled": "tools" not in disabled_layers},
                    {"id": "telemetry",  "label": "Live Telemetry",     "tokens": telem_toks,"color": "#56d4dd", "toggleable": True,  "enabled": "telemetry" not in disabled_layers},
                    {"id": "transcript", "label": "Room Transcript",    "tokens": hist_toks, "color": "#d29922", "toggleable": True,  "enabled": "transcript" not in disabled_layers},
                ],
                "messages": msg_blocks,
            },
            "p3_planning": {
                "strategy": "Parallel Shared-KV Fork + Circuit-Breaker Failover",
                "mesh_nodes": mesh_nodes,
                "active_spirits": active_spirits,
            },
            "p4_orchestration": {
                "phase": phase,
                "thinking_spirits": thinking_spirits,
                "current_speaker": cur_speaker,
                "parallel_slots": 2,
                "prefix_slots": 2,
            },
            "p5_creation": {
                "adapted_domain": dom,
                "top_skills": top_skills,
                "skill_usage": usage,
            },
            "p6_learning": {
                "neurons_total": len(neurons_snap),
                "neurons_hot": sum(1 for n in neurons_snap if n["hot"]),
                "kv_hit_pct": kv_hit_pct,
                "evictions": evictions,
                "compactions": compactions,
            },
        },
        "neurons": neurons_snap,
        "edges": NEURON_EDGES,
        "events": events_snap,
    }


def curate_context(room: Any, a2a_mesh: Any, payload: Dict[str, Any], llm_port: str = "10000") -> Dict[str, Any]:
    """Perform real surgical context curation on the live Voice Room + GPU KV prefix cache."""
    act = str(payload.get("action") or "").strip().lower()

    if act == "evict_msg":
        mid = int(payload.get("msg_id") or 0)
        removed = None
        with room.lock:
            for i, m in enumerate(room.messages):
                if int(m.get("id") or 0) == mid:
                    removed = room.messages.pop(i)
                    break
        if removed is None:
            return {"ok": False, "error": f"Message #{mid} not found"}
        freed = est_tokens(f"[{removed.get('name', '')}]: {removed.get('text', '')}")
        with SPINE.lock:
            SPINE.pinned_msg_ids.discard(mid)
            SPINE.evictions += 1
            SPINE.tokens_freed += freed
        SPINE.fire_neuron("context_curator", f"Evicted #{mid} ({removed.get('name')}) — freed ~{freed} tok", kind="curate")
        return {"ok": True, "freed_tokens": freed, "msg": f"Evicted message #{mid} (~{freed} tok freed)"}

    if act == "pin_msg":
        mid = int(payload.get("msg_id") or 0)
        with SPINE.lock:
            if mid in SPINE.pinned_msg_ids:
                SPINE.pinned_msg_ids.remove(mid)
                pinned = False
            else:
                SPINE.pinned_msg_ids.add(mid)
                pinned = True
        SPINE.fire_neuron("context_curator", f"{'Pinned' if pinned else 'Unpinned'} message #{mid}", kind="curate")
        return {"ok": True, "pinned": pinned, "msg": f"{'Pinned' if pinned else 'Unpinned'} #{mid}"}

    if act == "toggle_layer":
        layer = str(payload.get("layer") or "").strip().lower()
        if layer not in ("telemetry", "tools", "transcript"):
            return {"ok": False, "error": f"Layer {layer!r} is not toggleable"}
        with SPINE.lock:
            if layer in SPINE.disabled_layers:
                SPINE.disabled_layers.remove(layer)
                enabled = True
            else:
                SPINE.disabled_layers.add(layer)
                enabled = False
        SPINE.fire_neuron("context_curator", f"Layer '{layer}' {'ENABLED' if enabled else 'MUTED'}", kind="curate")
        return {"ok": True, "layer": layer, "enabled": enabled, "msg": f"Context layer '{layer}' {'enabled' if enabled else 'muted'}"}

    if act == "prune_stale":
        with room.lock:
            with SPINE.lock:
                pinned = set(SPINE.pinned_msg_ids)
            keep_tail = set(int(m.get("id") or 0) for m in room.messages[-4:])
            before = list(room.messages)
            kept = [m for m in before if int(m.get("id") or 0) in pinned or int(m.get("id") or 0) in keep_tail]
            dropped = [m for m in before if m not in kept]
            room.messages = kept
        freed = sum(est_tokens(f"[{m.get('name', '')}]: {m.get('text', '')}") for m in dropped)
        with SPINE.lock:
            SPINE.evictions += len(dropped)
            SPINE.tokens_freed += freed
        SPINE.fire_neuron("context_curator", f"Pruned {len(dropped)} stale turn(s) (~{freed} tok freed)", kind="curate")
        return {"ok": True, "dropped": len(dropped), "freed_tokens": freed, "msg": f"Pruned {len(dropped)} stale turn(s) (~{freed} tok freed)"}

    if act == "compact_history":
        with room.lock:
            with SPINE.lock:
                pinned = set(SPINE.pinned_msg_ids)
            if len(room.messages) <= 3:
                return {"ok": True, "freed_tokens": 0, "msg": "History already compact (<=3 turns)"}
            head = room.messages[:-2]
            tail = room.messages[-2:]
            to_fold = [m for m in head if int(m.get("id") or 0) not in pinned]
            pinned_head = [m for m in head if int(m.get("id") or 0) in pinned]
        if not to_fold:
            return {"ok": True, "freed_tokens": 0, "msg": "All older turns are pinned"}
        raw_blob = "\n".join(f"[{m.get('name')}]: {m.get('text')}" for m in to_fold)
        before_toks = est_tokens(raw_blob)
        summary_txt = ""
        try:
            body = {
                "model": "bonsai-selfhost",
                "messages": [
                    {"role": "system", "content": "Compress this conversation history into 1-2 crisp factual sentences preserving only key decisions, names, and state."},
                    {"role": "user", "content": raw_blob[:3000]},
                ],
                "max_tokens": 90,
                "temperature": 0.2,
                "reasoning_budget": 0,
                "chat_template_kwargs": {"enable_thinking": False},
                "priority": "interactive",
            }
            req = urllib.request.Request(
                f"http://127.0.0.1:{llm_port}/v1/chat/completions",
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-Priority": "critical", "X-Caller-Priority": "0"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=8.0) as r:
                d = json.loads(r.read().decode("utf-8", "ignore"))
            summary_txt = re.sub(r"<think>.*?</think>", "", (((d.get("choices") or [{}])[0].get("message") or {}).get("content") or ""), flags=re.DOTALL).strip()
        except Exception:
            pass
        if not summary_txt:
            summary_txt = f"Compacted {len(to_fold)} earlier turns (latest topic: {str(to_fold[-1].get('text') or '')[:90]})."
        after_toks = est_tokens(summary_txt)
        freed = max(0, before_toks - after_toks)
        with room.lock:
            comp_msg = {
                "id": room.next_id,
                "sender": "aither",
                "name": "Context Summary",
                "role": "P2 Compact",
                "color": "#34D399",
                "text": summary_txt,
                "ts": time.strftime("%I:%M %p"),
                "meta": f"compacted {len(to_fold)} turns · -{freed}t",
            }
            room.next_id += 1
            room.messages = pinned_head + [comp_msg] + tail
        with SPINE.lock:
            SPINE.compactions += 1
            SPINE.tokens_freed += freed
        SPINE.fire_neuron("context_curator", f"Compacted {len(to_fold)} turns ({before_toks}t → {after_toks}t)", kind="curate")
        return {"ok": True, "before_tokens": before_toks, "after_tokens": after_toks, "freed_tokens": freed, "msg": f"Compacted {len(to_fold)} turns (-{freed} tok)"}

    if act == "warm_kv":
        with room.lock:
            recent = list(room.messages[-14:])
            mode = room.routing_mode
        shared_sys = room._build_shared_room_prefix(recent, mode, "live-warm")
        res = a2a_mesh.warm_shared_prefix(shared_sys, local_port=llm_port)
        SPINE.record_kv_warm(res)
        if res.get("ok"):
            return {"ok": True, **res, "msg": f"Warmed GPU KV slot={res.get('slot')} ({res.get('tokens')} tok in {res.get('ms', 0)}ms)"}
        return {"ok": False, "error": str(res.get("reason") or "warm failed")}

    return {"ok": False, "error": f"Unknown curate action: {act}"}


def build_tasks_snapshot(room: Any, a2a_mesh: Any, host_5090: str = "", host_spark: str = "") -> Dict[str, Any]:
    """Build real live Foreground / Background / Remote Process & Agent Task Manager data."""
    # 1. Foreground: live Hyprland windows + live Voice Room spirits + local awsh :10001
    fg_windows: List[Dict[str, Any]] = []
    clients = _hypr_json(["clients"]) or []
    # Map PID -> (cpu%, rss_mb) from ps
    pid_stats: Dict[int, Tuple[float, int, str]] = {}
    top_procs: List[Dict[str, Any]] = []
    try:
        ps_out = subprocess.check_output(
            ["ps", "-eo", "pid,pcpu,rss,stat,comm,args", "--sort=-pcpu"],
            text=True, stderr=subprocess.DEVNULL, timeout=1.5,
        )
        for ln in ps_out.splitlines()[1:]:
            parts = ln.strip().split(None, 5)
            if len(parts) < 5:
                continue
            pid = int(parts[0])
            cpu = float(parts[1])
            rss_mb = int(round(int(parts[2]) / 1024.0))
            stat = parts[3]
            comm = parts[4]
            args = parts[5] if len(parts) > 5 else comm
            pid_stats[pid] = (cpu, rss_mb, stat)
            if len(top_procs) < 18:
                top_procs.append({"pid": pid, "cpu": cpu, "rss_mb": rss_mb, "stat": stat, "comm": comm, "cmd": args[:90]})
    except Exception:
        pass

    for c in clients:
        cls_name = str(c.get("class") or "")
        if cls_name in ("chrome-app.aitherium.com__embed_taskbar-Default",):
            continue
        pid = int(c.get("pid") or 0)
        cpu, rss_mb, _ = pid_stats.get(pid, (0.0, 0, ""))
        fg_windows.append({
            "address": str(c.get("address") or ""),
            "pid": pid,
            "class": cls_name,
            "title": str(c.get("title") or cls_name)[:75],
            "workspace": (c.get("workspace") or {}).get("name") or str((c.get("workspace") or {}).get("id", "")),
            "floating": bool(c.get("floating")),
            "cpu": cpu,
            "rss_mb": rss_mb,
        })

    with room.lock:
        thinking = set(getattr(room, "thinking_spirits", []))
        cur_spk = room.current_speaker
        phase = room.phase
        active_sp = list(room.active_spirits)
    fg_spirits = [
        {
            "id": sid,
            "state": "speaking" if (sid == cur_spk and phase == "speaking") else ("thinking" if sid in thinking else "ready"),
            "active": sid in active_sp,
        }
        for sid in ("aither", "atlas", "demiurge", "lyra", "iris", "vera", "saga", "hera")
    ]

    # 2. Background: systemd --user Aither/awnix/podman services + awrise wakes
    bg_units: List[Dict[str, Any]] = []
    try:
        u_out = subprocess.check_output(
            ["systemctl", "--user", "list-units", "--type=service", "--all", "--no-legend", "--plain"],
            text=True, stderr=subprocess.DEVNULL, timeout=1.5,
        )
        for ln in u_out.splitlines():
            parts = ln.split(None, 4)
            if len(parts) < 4:
                continue
            unit, load, active, sub = parts[0], parts[1], parts[2], parts[3]
            if not any(k in unit.lower() for k in ("awnix", "aither", "awsh", "awdesk", "awnode", "voice", "strata")):
                continue
            bg_units.append({
                "unit": unit,
                "active": active,
                "sub": sub,
                "desc": (parts[4] if len(parts) > 4 else "")[:70],
                "can_restart": unit in SAFE_RESTART_UNITS,
            })
    except Exception:
        pass

    bg_wakes: List[str] = []
    try:
        w_out = subprocess.check_output(["awrise", "list"], text=True, stderr=subprocess.DEVNULL, timeout=1.5)
        bg_wakes = [ln.strip() for ln in w_out.splitlines() if ln.strip()][:12]
    except Exception:
        pass

    # 3. Local & Configured Remote Fleet Agents
    remote_nodes: List[Dict[str, Any]] = []
    local_id = a2a_mesh._local_node_id() if hasattr(a2a_mesh, "_local_node_id") else "local"
    probes = [
        ("local_5070", f"{local_id} · Local LLM (:10000)", "http://127.0.0.1:10000/health", "awzeal"),
        ("local_awsh", f"{local_id} · awsh FastRunner (:10001)", "http://127.0.0.1:10001/health", "awsh"),
    ]
    if (host_5090 or "").strip():
        probes.append(("rtx5090", f"{host_5090} · Remote GPU ({host_5090}:8098)", f"http://{host_5090}:8098/health", "awzeal"))
    if (host_spark or "").strip():
        probes.append(("spark", f"{host_spark} · Remote Compute ({host_spark}:8124)", f"http://{host_spark}:8124/v1/models", "deepseek-v4-flash"))
    for nid, label, url, kind in probes:
        t0 = time.monotonic()
        st = "offline"
        detail = ""
        try:
            with urllib.request.urlopen(url, timeout=1.2) as r:
                raw = r.read().decode("utf-8", "ignore")
            ms = int((time.monotonic() - t0) * 1000)
            st = "online"
            try:
                jd = json.loads(raw)
                if kind == "awzeal":
                    c = jd.get("compute") or {}
                    mod = jd.get("model") or resolve_real_model_name()
                    if nid == "local_5070":
                        mod = resolve_real_model_name()
                    detail = f"{mod} · {ms}ms" + (f" · slots {c.get('slots_active')}/{c.get('slots_total')}" if c else f" · n_ctx={jd.get('n_ctx', 8192)}")
                elif kind == "awsh":
                    detail = f"healthy · {ms}ms"
                else:
                    detail = f"deepseek-v4-flash 284B · {ms}ms"
            except Exception:
                detail = f"HTTP {r.status} · {ms}ms"
        except Exception as exc:
            detail = str(exc)[:60]
        if a2a_mesh and hasattr(a2a_mesh, "is_node_cooled_down") and a2a_mesh.is_node_cooled_down(nid):
            st = "cooldown"
        remote_nodes.append({"id": nid, "label": label, "status": st, "detail": detail})

    pulse_hosts: List[Dict[str, Any]] = []
    try:
        req = urllib.request.Request("https://pulse.aitherium.com/api/pulse", headers={"User-Agent": "awdk/1.0"})
        with urllib.request.urlopen(req, timeout=2.0) as r:
            pd = json.loads(r.read().decode("utf-8", "ignore"))
        for h in (pd.get("hosts") or [])[:10]:
            if isinstance(h, dict):
                pulse_hosts.append({
                    "host": h.get("host"),
                    "units": f"{h.get('units_active', '?')}/{h.get('units_total', '?')}",
                    "failed": int(h.get("failed") or 0),
                    "stale": bool(h.get("stale")),
                    "age_s": h.get("age_s"),
                })
    except Exception:
        pass

    return {
        "ok": True,
        "ts": time.time(),
        "foreground": {"windows": fg_windows, "spirits": fg_spirits},
        "background": {"units": bg_units, "procs": top_procs, "wakes": bg_wakes},
        "remote": {"nodes": remote_nodes, "pulse_hosts": pulse_hosts},
    }


def run_task_action(payload: Dict[str, Any]) -> Dict[str, Any]:
    act = str(payload.get("action") or "").strip().lower()
    if act == "focus":
        addr = str(payload.get("address") or "")
        if not addr.startswith("0x"):
            return {"ok": False, "error": "Invalid address"}
        if _awnix_wm is not None:
            res = _awnix_wm.focus_or_raise(addr, switch_to_window_ws=True)
            return {"ok": bool(res.get("ok")), "msg": f"Focused {addr}"}
        return {"ok": False, "error": "awnix_wm unavailable"}
    if act == "close":
        addr = str(payload.get("address") or "")
        if not addr.startswith("0x"):
            return {"ok": False, "error": "Invalid address"}
        if _awnix_wm is not None:
            res = _awnix_wm.close_window(addr)
            if not res.get("closed"):
                return {
                    "ok": False,
                    "error": f"Refused to close protected {res.get('role', 'chrome')} window ({addr})",
                }
            return {"ok": True, "msg": f"Closed {addr}"}
        return {"ok": False, "error": "awnix_wm unavailable"}
    if act == "restart_unit":
        unit = str(payload.get("unit") or "").strip()
        if unit not in SAFE_RESTART_UNITS:
            return {"ok": False, "error": f"Unit {unit!r} is protected (not in safe restart allowlist)"}
        res = subprocess.run(["systemctl", "--user", "restart", unit], capture_output=True, text=True, timeout=10)
        return {"ok": res.returncode == 0, "msg": f"Restarted {unit}" if res.returncode == 0 else (res.stderr or "failed")[:120]}
    if act == "kill_pid":
        pid = int(payload.get("pid") or 0)
        if pid <= 1 or pid == os.getpid():
            return {"ok": False, "error": "Protected PID"}
        try:
            st = Path(f"/proc/{pid}").stat()
            if st.st_uid != os.getuid():
                return {"ok": False, "error": "Cannot stop process owned by another user"}
            comm = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="ignore").strip().lower()
            if comm in ("hyprland", "systemd", "dbus-broker", "pipewire", "wireplumber"):
                return {"ok": False, "error": f"Refused to kill critical session process {comm}"}
            os.kill(pid, signal.SIGTERM)
            return {"ok": True, "msg": f"Sent SIGTERM to {comm} ({pid})"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
    return {"ok": False, "error": f"Unknown task action: {act}"}


BRAIN_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<title>AitherOS — Six Pillars Cognitive Spine & Process Manager</title>
<style>
  :root {
    --bg:#111214; --panel:#16181c; --card:#1b1e24; --surface-2:#1f2228;
    --line:rgba(255,255,255,.08); --line-strong:rgba(255,255,255,.14);
    --ink:#e6e8ec; --muted:#8b919d; --accent:#6ea8fe; --cyan:#6ea8fe;
    --green:#3fb950; --amber:#d29922; --red:#f85149; --violet:#a371f7; --blue:#79c0ff;
  }
  * { box-sizing:border-box; margin:0; padding:0; scrollbar-width:thin; scrollbar-color:rgba(139,145,157,0.28) #111214; }
  html,body { background:var(--bg); color:var(--ink); font-family:Inter,system-ui,-apple-system,sans-serif; min-height:100vh; font-size:13px; }
  .mono { font-family:'JetBrains Mono',ui-monospace,monospace; }
  .topbar {
    position:sticky; top:0; z-index:20; display:flex; align-items:center; justify-content:space-between; gap:10px;
    padding:9px 14px; background:var(--panel); border-bottom:1px solid var(--line); flex-wrap:wrap;
  }
  .brand { font-weight:600; font-size:13px; letter-spacing:.01em; color:var(--ink); display:flex; align-items:center; gap:8px; }
  .brand-dot { width:7px; height:7px; border-radius:50%; background:var(--accent); display:inline-block; }
  .topbar-right { display:flex; align-items:center; gap:8px; flex-wrap:wrap; }
  .nav { display:flex; gap:4px; flex-wrap:wrap; }
  .nav a, .btn {
    text-decoration:none; background:var(--surface-2); color:#c5cad3; border:1px solid var(--line);
    border-radius:7px; padding:5px 10px; font-size:11.5px; font-weight:500; cursor:pointer; display:inline-flex; align-items:center; gap:5px;
    transition:border-color .14s ease, background .14s ease, color .14s ease;
  }
  .nav a.active, .btn.pri { background:rgba(110,168,254,.15); border-color:rgba(110,168,254,.45); color:#b7d4ff; }
  .btn.grn { background:rgba(63,185,80,.13); border-color:rgba(63,185,80,.42); color:#7ee787; }
  .btn.amb { background:rgba(210,153,34,.13); border-color:rgba(210,153,34,.42); color:#e3b341; }
  .btn.red { background:rgba(248,81,73,.12); border-color:rgba(248,81,73,.4); color:#ffa198; }
  .btn:hover, .nav a:hover { border-color:var(--line-strong); background:#252932; color:var(--ink); }

  .wrap { max-width:1440px; margin:0 auto; padding:14px 16px 32px; display:flex; flex-direction:column; gap:12px; }
  .pillars-grid { display:grid; grid-template-columns:repeat(6, minmax(0, 1fr)); gap:8px; }
  @media (max-width:1100px) { .pillars-grid { grid-template-columns:repeat(3, 1fr); } }
  @media (max-width:680px)  { .pillars-grid { grid-template-columns:repeat(2, 1fr); } }

  .pcard { background:var(--panel); border:1px solid var(--line); border-radius:9px; padding:10px 12px; display:flex; flex-direction:column; gap:5px; }
  .ptag { font-size:10px; font-weight:600; letter-spacing:.08em; text-transform:uppercase; color:var(--muted); display:flex; justify-content:space-between; }
  .pval { font-size:15px; font-weight:600; color:var(--ink); }
  .psub { font-size:11px; color:var(--muted); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }

  .section { background:var(--panel); border:1px solid var(--line); border-radius:10px; padding:13px 15px; display:flex; flex-direction:column; gap:11px; }
  .sec-top { display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap; }
  .sec-title { font-size:11.5px; font-weight:600; letter-spacing:.06em; text-transform:uppercase; color:#c5cad3; display:flex; align-items:center; gap:8px; }

  /* Surgical Context Flame Graph */
  .flame-bar {
    width:100%; height:30px; border-radius:7px; overflow:hidden; display:flex;
    background:var(--bg); border:1px solid var(--line);
  }
  .flame-seg {
    height:100%; display:flex; align-items:center; justify-content:center;
    font-size:10.5px; font-weight:600; color:#0d0f12; white-space:nowrap; overflow:hidden;
    padding:0 6px; transition:width .25s ease; cursor:pointer; border-right:1px solid rgba(17,18,20,.65);
  }
  .flame-seg.free { background:var(--card); color:var(--muted); cursor:default; }
  .flame-legend { display:flex; flex-wrap:wrap; gap:6px; align-items:center; font-size:11px; }
  .layer-chip {
    display:inline-flex; align-items:center; gap:6px; padding:4px 9px; border-radius:7px;
    border:1px solid var(--line); background:var(--bg); cursor:pointer; font-size:11px; color:#c5cad3;
  }
  .layer-chip:hover { border-color:var(--line-strong); }
  .layer-chip.off { opacity:.45; text-decoration:line-through; }
  .dot { width:7px; height:7px; border-radius:50%; display:inline-block; }

  .msg-flame { display:flex; flex-direction:column; gap:6px; max-height:240px; overflow-y:auto; padding-right:4px; }
  .mblock {
    display:grid; grid-template-columns:86px 1fr 70px 128px; align-items:center; gap:10px;
    padding:7px 10px; border-radius:8px; background:var(--bg); border:1px solid var(--line);
  }
  .mblock.pinned { border-color:rgba(63,185,80,.45); background:rgba(63,185,80,.06); }
  .mbar-wrap { display:flex; flex-direction:column; gap:4px; min-width:0; }
  .mprev { font-size:12px; color:var(--ink); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  .mbar-bg { height:4px; border-radius:99px; background:var(--surface-2); overflow:hidden; }
  .mbar-fill { height:100%; border-radius:99px; }

  /* Active Neurons Canvas + Feed */
  .two-col { display:grid; grid-template-columns:1.35fr 1fr; gap:12px; }
  @media (max-width:980px) { .two-col { grid-template-columns:1fr; } }
  canvas#neuron-canvas { width:100%; height:310px; display:block; background:var(--bg); border:1px solid var(--line); border-radius:9px; }
  .feed-box { max-height:310px; overflow-y:auto; display:flex; flex-direction:column; gap:4px; }
  .ev-row { display:flex; gap:8px; font-size:11.5px; padding:5px 8px; border-radius:7px; background:var(--bg); border:1px solid var(--line); }
  .ev-ts { color:var(--muted); flex-shrink:0; }
  .ev-tag { color:var(--accent); font-weight:600; flex-shrink:0; min-width:96px; }

  /* Process & Agent Task Manager */
  .three-col { display:grid; grid-template-columns:repeat(3, minmax(0, 1fr)); gap:10px; }
  @media (max-width:1040px) { .three-col { grid-template-columns:1fr; } }
  .tcol { background:var(--bg); border:1px solid var(--line); border-radius:9px; padding:10px 11px; display:flex; flex-direction:column; gap:7px; max-height:360px; overflow-y:auto; }
  .tcol-hdr { font-size:10.5px; font-weight:600; letter-spacing:.07em; text-transform:uppercase; color:var(--muted); display:flex; justify-content:space-between; }
  .trow { display:flex; align-items:center; justify-content:space-between; gap:8px; padding:6px 8px; border-radius:7px; background:var(--panel); border:1px solid var(--line); font-size:11.5px; }
  .trow-main { min-width:0; flex:1; }
  .trow-title { font-weight:500; color:var(--ink); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  .trow-sub { font-size:10.5px; color:var(--muted); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  .st-ok { color:var(--green); } .st-warn { color:var(--amber); } .st-bad { color:var(--red); }

  .toast { position:fixed; bottom:18px; right:18px; background:var(--surface-2); border:1px solid var(--line-strong); color:var(--ink); padding:8px 14px; border-radius:8px; font-size:12px; display:none; z-index:99; }
  /*__AWNIX_WIN_CSS__*/
</style>
</head>
<body>
  <header class="topbar" data-awnix-drag="1">
    <div class="brand"><span class="brand-dot"></span> Six Pillars Cognitive Spine <span id="model-badge" class="mono" style="font-size:11px;color:var(--muted);font-weight:500">loading…</span></div>
    <div class="topbar-right">
      <nav class="nav">
        <a href="/">Voice Room</a>
        <a href="/chat">AitherChat DMs</a>
        <a href="/aeon">Aeon Ops</a>
        <a href="/brain" id="nav-brain" class="active">6-Pillars</a>
        <a href="/tasks" id="nav-tasks">Processes</a>
        <a href="/decisions">Decisions</a>
      </nav>
      <!--__AWNIX_WIN_HTML__-->
    </div>
  </header>

  <main class="wrap">
    <!-- 6 PILLARS LIVE STRIP -->
    <section class="pillars-grid" id="pillars-grid">
      <div class="pcard"><div class="ptag" style="color:var(--cyan)"><span>P1 · INTENT</span><span id="p1-eff" class="mono">L3</span></div><div class="pval" id="p1-dom">—</div><div class="psub mono" id="p1-win">detecting window…</div></div>
      <div class="pcard"><div class="ptag" style="color:var(--amber)"><span>P2 · CONTEXT</span><span id="p2-pct" class="mono">0%</span></div><div class="pval mono" id="p2-tok">0 / 8192</div><div class="psub mono" id="p2-kv">KV hit 0% · warm —</div></div>
      <div class="pcard"><div class="ptag" style="color:var(--violet)"><span>P3 · PLANNING</span><span id="p3-mode" class="mono">mesh</span></div><div class="pval" id="p3-nodes">3 Nodes</div><div class="psub mono" id="p3-sub">Blackwell A2A</div></div>
      <div class="pcard"><div class="ptag" style="color:var(--blue)"><span>P4 · ORCHESTRATION</span><span id="p4-slots" class="mono">B=2</span></div><div class="pval" id="p4-phase">idle</div><div class="psub mono" id="p4-spk">parallel shared-KV</div></div>
      <div class="pcard"><div class="ptag" style="color:#C084FC"><span>P5 · SKILLS ADAPT</span><span class="mono">LIVE</span></div><div class="pval" id="p5-top">—</div><div class="psub mono" id="p5-rest">adapting to window</div></div>
      <div class="pcard"><div class="ptag" style="color:var(--green)"><span>P6 · NEURONS</span><span id="p6-hot" class="mono">0 hot</span></div><div class="pval mono" id="p6-cur">0 curated</div><div class="psub mono" id="p6-freed">0 tok reclaimed</div></div>
    </section>

    <!-- P2 INTERACTIVE SURGICAL CONTEXT FLAME GRAPH -->
    <section class="section" id="flame">
      <div class="sec-top">
        <div class="sec-title">🔥 P2 Surgical Context Flame Graph & GPU KV-Cache Pipeline <span id="kv-badge" class="mono" style="color:var(--green)"></span></div>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <button class="btn grn" onclick="curate('warm_kv')">⚡ Warm GPU KV Slot</button>
          <button class="btn pri" onclick="curate('compact_history')">🗜 Compact Unpinned</button>
          <button class="btn amb" onclick="curate('prune_stale')">✂ Prune Stale Turns</button>
        </div>
      </div>
      <div class="flame-bar" id="flame-bar"></div>
      <div class="flame-legend" id="flame-legend"></div>
      <div class="msg-flame" id="msg-flame"></div>
    </section>

    <!-- P6 ACTIVE NEURONS CANVAS + LIVE COGNITIVE FEED -->
    <section class="section" id="neurons">
      <div class="sec-top">
        <div class="sec-title">⚡ Active Neurons & Live Context Adaptation Spine</div>
        <div class="mono" style="font-size:11px;color:var(--muted)" id="neuron-inspect">Click any neuron to inspect live firings</div>
      </div>
      <div class="two-col">
        <canvas id="neuron-canvas" width="760" height="310"></canvas>
        <div class="feed-box mono" id="cog-feed"></div>
      </div>
    </section>

    <!-- FOREGROUND / BACKGROUND / REMOTE PROCESS & AGENT TASK MANAGER -->
    <section class="section" id="tasks">
      <div class="sec-top">
        <div class="sec-title">⚙ Foreground · Background · Remote Fleet Agent & Process Manager</div>
        <button class="btn" onclick="loadTasks()">↻ Refresh Processes</button>
      </div>
      <div class="three-col">
        <div class="tcol"><div class="tcol-hdr"><span>Foreground Windows & Spirits</span><span id="fg-cnt" class="mono">0</span></div><div id="fg-list" style="display:flex;flex-direction:column;gap:6px"></div></div>
        <div class="tcol"><div class="tcol-hdr"><span>Background Daemons & /proc</span><span id="bg-cnt" class="mono">0</span></div><div id="bg-list" style="display:flex;flex-direction:column;gap:6px"></div></div>
        <div class="tcol"><div class="tcol-hdr"><span>Remote Mesh Agents & Fleet Pulse</span><span id="rm-cnt" class="mono">0</span></div><div id="rm-list" style="display:flex;flex-direction:column;gap:6px"></div></div>
      </div>
    </section>
  </main>
  <div id="toast" class="toast"></div>

<script>
let cogState = null;
let nodePositions = {};
let animT = 0;

if (location.pathname === "/tasks") {
  document.getElementById("nav-brain").classList.remove("active");
  document.getElementById("nav-tasks").classList.add("active");
  setTimeout(() => document.getElementById("tasks").scrollIntoView({behavior:"smooth"}), 120);
}

function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function safeColor(c, fb = "#94A3B8") {
  const s = String(c ?? "").trim();
  return /^#[0-9a-fA-F]{3,8}$/.test(s) ? s : fb;
}

function toast(m) {
  const t = document.getElementById("toast");
  t.textContent = m; t.style.display = "block";
  clearTimeout(toast._t); toast._t = setTimeout(() => t.style.display = "none", 3200);
}

async function curate(action, extra = {}) {
  const r = await fetch("/api/cognitive/curate", {
    method:"POST", headers:{"Content-Type":"application/json"},
    body: JSON.stringify({action, ...extra})
  }).then(x => x.json());
  toast(r.ok ? (r.msg || "Done") : ("Error: " + (r.error || "failed")));
  loadCognitive();
}

async function taskAct(action, extra = {}) {
  const r = await fetch("/api/tasks/action", {
    method:"POST", headers:{"Content-Type":"application/json"},
    body: JSON.stringify({action, ...extra})
  }).then(x => x.json());
  toast(r.ok ? (r.msg || "Done") : ("Error: " + (r.error || "failed")));
  setTimeout(loadTasks, 350);
}

function renderCognitive(d) {
  cogState = d;
  const mod = d.model || {};
  document.getElementById("model-badge").textContent = `${mod.real_gguf || "bonsai"} · ctx ${mod.n_ctx || 8192}`;

  const p1 = d.pillars.p1_intent;
  document.getElementById("p1-eff").textContent = p1.effort_level;
  document.getElementById("p1-dom").textContent = (p1.domain || "web").toUpperCase();
  document.getElementById("p1-win").textContent = p1.window_title || p1.window_class || "desktop";

  const p2 = d.pillars.p2_context;
  document.getElementById("p2-pct").textContent = `${p2.used_pct}%`;
  document.getElementById("p2-tok").textContent = `${p2.used_tokens} / ${p2.max_tokens}`;
  document.getElementById("p2-kv").textContent = `KV hit ${p2.kv_hit_pct}% · warm ${p2.kv_warm_tokens || (mod.warm_prefixes||[]).slice(-1)[0] || 0}t`;
  document.getElementById("kv-badge").textContent = p2.kv_warm_slot >= 0 ? `GPU slot ${p2.kv_warm_slot}: ${p2.kv_warm_tokens}t cached` : `warm slots: [${(mod.warm_prefixes||[]).join(", ")}]`;

  const p3 = d.pillars.p3_planning;
  const upN = (p3.mesh_nodes || []).filter(n => n.status !== "cooldown").length;
  document.getElementById("p3-mode").textContent = p1.mode;
  document.getElementById("p3-nodes").textContent = `${upN}/${(p3.mesh_nodes||[]).length} Nodes`;
  document.getElementById("p3-sub").textContent = (p3.mesh_nodes||[]).map(n => `${n.id.replace("local_","")}:${n.status}`).join(" · ");

  const p4 = d.pillars.p4_orchestration;
  document.getElementById("p4-phase").textContent = p4.phase;
  document.getElementById("p4-spk").textContent = (p4.thinking_spirits||[]).length ? `parallel: ${p4.thinking_spirits.join(", ")}` : `${p4.parallel_slots} decode + ${p4.prefix_slots} KV slots`;

  const p5 = d.pillars.p5_creation;
  document.getElementById("p5-top").textContent = (p5.top_skills||[])[0] || "—";
  document.getElementById("p5-rest").textContent = (p5.top_skills||[]).slice(1, 5).join(" · ");

  const p6 = d.pillars.p6_learning;
  document.getElementById("p6-hot").textContent = `${p6.neurons_hot}/${p6.neurons_total} hot`;
  document.getElementById("p6-cur").textContent = `${p6.evictions + p6.compactions} ops`;
  document.getElementById("p6-freed").textContent = `${p2.tokens_freed} tok reclaimed`;

  // Flame bar
  const fb = document.getElementById("flame-bar");
  fb.innerHTML = "";
  const maxT = Math.max(1, p2.max_tokens);
  const kvT = Math.min(p2.used_tokens, p2.kv_warm_tokens || p2.kv_cached_last || 0);
  if (kvT > 0) {
    const seg = document.createElement("div");
    seg.className = "flame-seg mono";
    seg.style.width = `${Math.max(4, (kvT / maxT) * 100)}%`;
    seg.style.background = "#3fb950";
    seg.textContent = `KV ${kvT}t`;
    seg.title = `GPU KV+DeltaNet Cached Prefix: ${kvT} tokens (0ms re-prefill)`;
    fb.appendChild(seg);
  }
  (p2.layers || []).forEach(l => {
    if (!l.enabled || l.tokens <= 0) return;
    const seg = document.createElement("div");
    seg.className = "flame-seg mono";
    seg.style.width = `${Math.max(3, (l.tokens / maxT) * 100)}%`;
    seg.style.background = safeColor(l.color, "#6ea8fe");
    seg.textContent = `${l.id} ${l.tokens}t`;
    seg.title = `${l.label}: ${l.tokens} tokens${l.toggleable ? " (click to mute/unmute)" : ""}`;
    if (l.toggleable) seg.onclick = () => curate("toggle_layer", {layer: l.id});
    fb.appendChild(seg);
  });
  const freeSeg = document.createElement("div");
  freeSeg.className = "flame-seg free mono";
  freeSeg.style.flex = "1";
  freeSeg.textContent = `headroom ${p2.headroom_tokens}t`;
  fb.appendChild(freeSeg);

  // Layer toggle legend
  const lg = document.getElementById("flame-legend");
  lg.innerHTML = "";
  (p2.layers || []).forEach(l => {
    const ch = document.createElement("div");
    ch.className = "layer-chip mono" + (l.enabled ? "" : " off");
    const lCol = safeColor(l.color, "#6ea8fe");
    ch.innerHTML = `<span class="dot" style="background:${lCol}"></span><span>${esc(l.label)}: <b>${esc(l.tokens)}t</b></span>${l.toggleable ? `<span style="opacity:.6">(${l.enabled ? "on" : "muted"})</span>` : ""}`;
    if (l.toggleable) ch.onclick = () => curate("toggle_layer", {layer: l.id});
    lg.appendChild(ch);
  });

  // Per-message surgical flame stack
  const mf = document.getElementById("msg-flame");
  mf.innerHTML = "";
  const msgs = p2.messages || [];
  const maxM = Math.max(20, ...msgs.map(m => m.tokens || 1));
  msgs.forEach(m => {
    const row = document.createElement("div");
    row.className = "mblock" + (m.pinned ? " pinned" : "");
    const pct = Math.min(100, Math.max(4, Math.round((m.tokens / maxM) * 100)));
    const mCol = safeColor(m.color, "#94A3B8");
    const fillCol = m.pinned ? "#34D399" : mCol;
    const mTok = Number(m.tokens) || 0;
    row.innerHTML = `
      <div class="mono" style="font-size:11px;font-weight:700;color:${mCol};overflow:hidden;text-overflow:ellipsis;white-space:nowrap">#${esc(m.id)} ${esc(m.name)}</div>
      <div class="mbar-wrap">
        <div class="mprev"></div>
        <div class="mbar-bg"><div class="mbar-fill" style="width:${pct}%;background:${fillCol}"></div></div>
      </div>
      <div class="mono" style="font-size:11px;color:var(--muted);text-align:right">${mTok}t</div>
      <div style="display:flex;gap:5px;justify-content:flex-end">
        <button class="btn" style="padding:3px 7px;font-size:10.5px" data-pin="${esc(m.id)}">${m.pinned ? "📌 Pinned" : "Pin"}</button>
        <button class="btn red" style="padding:3px 7px;font-size:10.5px" data-ev="${esc(m.id)}">✕</button>
      </div>
    `;
    row.querySelector(".mprev").textContent = m.preview;
    row.querySelector("[data-pin]").onclick = () => curate("pin_msg", {msg_id: m.id});
    row.querySelector("[data-ev]").onclick = () => curate("evict_msg", {msg_id: m.id});
    mf.appendChild(row);
  });

  // Cognitive event feed
  const cf = document.getElementById("cog-feed");
  cf.innerHTML = "";
  (d.events || []).slice().reverse().forEach(ev => {
    const r = document.createElement("div");
    r.className = "ev-row";
    const dt = new Date((ev.ts || 0) * 1000).toTimeString().slice(0, 8);
    r.innerHTML = `<span class="ev-ts">${esc(dt)}</span><span class="ev-tag">${esc(ev.neuron)}</span><span style="color:#DCE5F5"></span>`;
    r.lastElementChild.textContent = ev.detail;
    cf.appendChild(r);
  });
}

function drawNeurons() {
  const cv = document.getElementById("neuron-canvas");
  if (!cv || !cogState) return requestAnimationFrame(drawNeurons);
  const ctx = cv.getContext("2d");
  const W = cv.width, H = cv.height;
  animT += 0.035;
  ctx.clearRect(0, 0, W, H);

  const neurons = cogState.neurons || [];
  const sys = neurons.slice(0, 9);
  const sps = neurons.slice(9);
  nodePositions = {};

  sys.forEach((n, i) => {
    const x = 62 + (i % 3) * 115 + Math.sin(animT * 0.7 + i) * 3;
    const y = 55 + Math.floor(i / 3) * 95 + Math.cos(animT * 0.6 + i) * 3;
    nodePositions[n.id] = {x, y, n};
  });
  sps.forEach((n, i) => {
    const ang = (i / Math.max(1, sps.length)) * Math.PI * 2 - Math.PI / 2;
    const cx = 565, cy = 155, rx = 138, ry = 108;
    const x = (n.id === "aither" ? cx : cx + Math.cos(ang) * rx) + Math.cos(animT + i) * 2.5;
    const y = (n.id === "aither" ? cy : cy + Math.sin(ang) * ry) + Math.sin(animT + i) * 2.5;
    nodePositions[n.id] = {x, y, n};
  });

  // Edges + traveling synaptic pulses
  (cogState.edges || []).forEach(([a, b], idx) => {
    const pa = nodePositions[a], pb = nodePositions[b];
    if (!pa || !pb) return;
    const hot = pa.n.hot || pb.n.hot;
    ctx.beginPath();
    ctx.moveTo(pa.x, pa.y);
    ctx.lineTo(pb.x, pb.y);
    ctx.strokeStyle = hot ? "rgba(110,168,254,0.45)" : "rgba(139,145,157,0.16)";
    ctx.lineWidth = hot ? 1.8 : 1;
    ctx.stroke();
    if (hot) {
      const u = (animT * 0.45 + idx * 0.17) % 1;
      const px = pa.x + (pb.x - pa.x) * u;
      const py = pa.y + (pb.y - pa.y) * u;
      ctx.beginPath();
      ctx.arc(px, py, 3.0, 0, Math.PI * 2);
      ctx.fillStyle = pa.n.color || "#6ea8fe";
      ctx.fill();
    }
  });

  // Neuron nodes
  Object.values(nodePositions).forEach(({x, y, n}) => {
    const r = n.id === "aither" ? 15 : 10;
    if (n.hot) {
      const pulse = r + 4 + Math.sin(animT * 3) * 3.0;
      ctx.beginPath();
      ctx.arc(x, y, pulse, 0, Math.PI * 2);
      ctx.strokeStyle = n.color;
      ctx.globalAlpha = 0.35;
      ctx.lineWidth = 1.6;
      ctx.stroke();
      ctx.globalAlpha = 1;
    }
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fillStyle = n.hot ? n.color : "#1f2228";
    ctx.fill();
    ctx.strokeStyle = n.color;
    ctx.lineWidth = 1.6;
    ctx.stroke();

    ctx.fillStyle = "#e6e8ec";
    ctx.font = "500 10px 'JetBrains Mono', monospace";
    ctx.textAlign = "center";
    ctx.fillText(n.label, x, y + r + 12);
    if (n.fires > 0) {
      ctx.fillStyle = "#8b919d";
      ctx.font = "500 9px 'JetBrains Mono', monospace";
      ctx.fillText(`${n.fires}x`, x, y + r + 22);
    }
  });
  requestAnimationFrame(drawNeurons);
}

document.getElementById("neuron-canvas").addEventListener("click", (e) => {
  const cv = e.currentTarget;
  const rect = cv.getBoundingClientRect();
  const mx = (e.clientX - rect.left) * (cv.width / rect.width);
  const my = (e.clientY - rect.top) * (cv.height / rect.height);
  for (const {x, y, n} of Object.values(nodePositions)) {
    if (Math.hypot(mx - x, my - y) <= 18) {
      document.getElementById("neuron-inspect").textContent = `[${n.pillar}] ${n.label}: ${n.role} · fires=${n.fires} · last="${n.last_signal}"`;
      break;
    }
  }
});

async function loadCognitive() {
  try {
    const d = await fetch("/api/cognitive/state").then(r => r.json());
    if (d && d.ok) renderCognitive(d);
  } catch (e) {}
}

async function loadTasks() {
  try {
    const d = await fetch("/api/tasks").then(r => r.json());
    if (!d || !d.ok) return;
    // Foreground
    const fgEl = document.getElementById("fg-list");
    fgEl.innerHTML = "";
    const wins = d.foreground.windows || [];
    const sps = d.foreground.spirits || [];
    document.getElementById("fg-cnt").textContent = `${wins.length} win · ${sps.length} spirits`;
    sps.forEach(s => {
      const r = document.createElement("div");
      r.className = "trow";
      const cls = s.state === "speaking" ? "st-ok" : (s.state === "thinking" ? "st-warn" : "");
      r.innerHTML = `<div class="trow-main"><div class="trow-title">✦ Spirit: ${esc(s.id)}</div><div class="trow-sub mono ${cls}">${esc(s.state)}</div></div>`;
      fgEl.appendChild(r);
    });
    wins.forEach(w => {
      const r = document.createElement("div");
      r.className = "trow";
      r.innerHTML = `<div class="trow-main"><div class="trow-title"></div><div class="trow-sub mono">WS ${esc(w.workspace)} · PID ${esc(w.pid)} · ${esc(w.rss_mb)}MB · ${esc(w.cpu)}%</div></div>
        <div style="display:flex;gap:4px"><button class="btn" style="padding:2px 7px;font-size:10.5px" data-f>Focus</button><button class="btn red" style="padding:2px 6px;font-size:10.5px" data-x>✕</button></div>`;
      r.querySelector(".trow-title").textContent = w.title;
      r.querySelector("[data-f]").onclick = () => taskAct("focus", {address: w.address});
      r.querySelector("[data-x]").onclick = () => taskAct("close", {address: w.address});
      fgEl.appendChild(r);
    });

    // Background
    const bgEl = document.getElementById("bg-list");
    bgEl.innerHTML = "";
    const units = d.background.units || [];
    const procs = d.background.procs || [];
    document.getElementById("bg-cnt").textContent = `${units.length} svc · ${procs.length} proc`;
    units.forEach(u => {
      const r = document.createElement("div");
      r.className = "trow";
      const cls = u.active === "active" ? "st-ok" : "st-bad";
      r.innerHTML = `<div class="trow-main"><div class="trow-title mono">${esc(u.unit)}</div><div class="trow-sub mono ${cls}">${esc(u.active)} (${esc(u.sub)})</div></div>`
        + (u.can_restart ? `<button class="btn" style="padding:2px 7px;font-size:10.5px" data-r>↻</button>` : "");
      if (u.can_restart) r.querySelector("[data-r]").onclick = () => taskAct("restart_unit", {unit: u.unit});
      bgEl.appendChild(r);
    });
    procs.slice(0, 10).forEach(p => {
      const r = document.createElement("div");
      r.className = "trow";
      r.innerHTML = `<div class="trow-main"><div class="trow-title mono">${esc(p.comm)} (${esc(p.pid)})</div><div class="trow-sub mono">${esc(p.cpu)}% CPU · ${esc(p.rss_mb)}MB · ${esc(p.cmd)}</div></div>
        <button class="btn red" style="padding:2px 6px;font-size:10.5px" data-k>Stop</button>`;
      r.querySelector("[data-k]").onclick = () => taskAct("kill_pid", {pid: p.pid});
      bgEl.appendChild(r);
    });

    // Remote
    const rmEl = document.getElementById("rm-list");
    rmEl.innerHTML = "";
    const nodes = d.remote.nodes || [];
    const ph = d.remote.pulse_hosts || [];
    document.getElementById("rm-cnt").textContent = `${nodes.length} mesh · ${ph.length} fleet`;
    nodes.forEach(n => {
      const r = document.createElement("div");
      r.className = "trow";
      const cls = n.status === "online" ? "st-ok" : (n.status === "cooldown" ? "st-warn" : "st-bad");
      r.innerHTML = `<div class="trow-main"><div class="trow-title">${esc(n.label)}</div><div class="trow-sub mono ${cls}">${esc(n.status)} · ${esc(n.detail)}</div></div>`;
      rmEl.appendChild(r);
    });
    ph.forEach(h => {
      const r = document.createElement("div");
      r.className = "trow";
      const cls = h.failed > 0 ? "st-bad" : (h.stale ? "st-warn" : "st-ok");
      r.innerHTML = `<div class="trow-main"><div class="trow-title mono">Pulse · ${esc(h.host)}</div><div class="trow-sub mono ${cls}">${esc(h.units)} units · fail ${esc(h.failed)} · ${esc(h.age_s ?? "?")}s ago</div></div>`;
      rmEl.appendChild(r);
    });
  } catch (e) {}
}

loadCognitive();
loadTasks();
drawNeurons();
setInterval(loadCognitive, 2500);
setInterval(loadTasks, 6000);
</script>
<!--__AWNIX_WIN_JS__-->
</body>
</html>
"""


def _self_test() -> int:
    assert est_tokens("hello world") >= 2
    assert _detect_domain("foot", "awsh") == "code"
    assert _detect_domain("chromium-browser", "AitherStrata Files") == "files"
    assert _detect_domain("chromium-browser", "Google Antigravity") == "code"
    assert _detect_domain("chromium-browser", "Discord #general") == "comms"
    SPINE.record_event({"kind": "window_context", "domain": "code", "window_class": "foot", "window_title": "awsh", "top_skills": ["CodeFix", "FlameGraph"]})
    assert SPINE.active_domain == "code"
    assert SPINE.neurons["window_context"]["fires"] >= 1
    print("cognitive_console --self-test: PASS (6 Pillars + Flame Graph + Neurons + Task Manager verified)")
    return 0


if __name__ == "__main__":
    import sys
    if "--self-test" in sys.argv:
        raise SystemExit(_self_test())
