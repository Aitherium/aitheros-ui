"""3-Node Blackwell A2A Mesh Router & Protocol Helpers for AitherOS Voice Room.

Provides:
- Canonical A2A Agent Card generation (`/.well-known/agent-card.json` / `/.well-known/agent.json`)
- JSON-RPC 2.0 A2A `POST /a2a` (`message/send`, `tasks/send`) dispatcher
- Two selectable routing postures:
    * ``local_5070`` — strictly ``127.0.0.1:10000`` (zero Tailscale calls, tagged ``local-5070``)
    * ``a2a_mesh``   — role-aware routing across DGX Spark (284B), RTX 5090 (27B), and RTX 5070
      with live failover and per-model-family sampling parameters.
- SANA image generation routing (`TOOL:image(<prompt>)`) via RTX 5090 `:8098` or local on-demand SANA.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple


VALID_MODES: Tuple[str, ...] = ("local_5070", "a2a_mesh")
DEFAULT_MODE: str = "a2a_mesh"

SPARK_SPIRITS = frozenset({"demiurge", "lyra"})
RTX5090_SPIRITS = frozenset({"atlas", "iris", "hera", "vera", "saga"})

_DEEP_PROMPT_RE = re.compile(
    r"\b("
    r"architect|architecture|analyze|analysis|benchmark|compare|comparison|"
    r"debug|design|diagnose|explain|investigate|optimize|plan|refactor|"
    r"review|security|strategy|tradeoff|trade-off|troubleshoot|why does|how should"
    r")\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class NodeEndpoint:
    """One inference/image node in the 3-node Blackwell A2A mesh."""

    node_id: str
    label: str
    tag: str
    chat_url: str
    model: str
    temperature: float
    presence_penalty: float
    enable_thinking: bool = False
    include_reasoning_budget: bool = True
    priority_headers: Mapping[str, str] = field(default_factory=dict)
    timeout_s: float = 16.0
    is_local: bool = False
    image_url: str = ""
    a2a_base_url: str = ""
    a2a_token: str = ""


@dataclass(frozen=True)
class PeerAgentCard:
    """Discovered canonical A2A Agent Card for a peer awnode/awdk daemon."""

    base_url: str
    a2a_url: str
    name: str = ""
    public_key: str = ""
    protocol_version: str = ""
    raw: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class MeshChatResult:
    """Result of a single routed chat completion call."""

    text: str
    tag: str
    node_id: str
    model: str
    mode: str
    latency_ms: int = 0
    failover_from: Tuple[str, ...] = ()
    transport: str = "direct"
    peer_public_key: str = ""
    cached_tokens: int = 0

    @property
    def bubble_meta(self) -> str:
        """Compact UI bubble metadata tag showing exact node + model + KV cache reuse."""
        base = f"{self.tag} · {self.model}" if self.model else self.tag
        if self.cached_tokens > 0:
            return f"{base} · kv:{self.cached_tokens}t"
        return base


HttpPostFn = Callable[[str, Dict[str, Any], Dict[str, str], float], Dict[str, Any]]
HttpGetFn = Callable[[str, Dict[str, str], float], Dict[str, Any]]

_PEER_CARD_CACHE: Dict[str, Tuple[float, Optional[PeerAgentCard]]] = {}
_NODE_COOLDOWN_LOCK = threading.Lock()
_NODE_COOLDOWN_UNTIL: Dict[str, float] = {}
NODE_COOLDOWN_S: float = float(os.environ.get("AWNIX_MESH_COOLDOWN_S", "45.0"))
_MESH_ENV_LOADED = False


def _load_mesh_env() -> None:
    """Load optional per-host mesh overrides from ~/.config/awnix/mesh.env once."""
    global _MESH_ENV_LOADED
    if _MESH_ENV_LOADED:
        return
    _MESH_ENV_LOADED = True
    p = Path.home() / ".config" / "awnix" / "mesh.env"
    try:
        if p.is_file():
            for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                ln = ln.strip()
                if not ln or ln.startswith("#") or "=" not in ln:
                    continue
                k, v = ln.split("=", 1)
                k = k.strip()
                v = v.strip().strip("'\"")
                if k and v and k not in os.environ:
                    os.environ[k] = v
    except OSError:
        pass


def clear_peer_card_cache() -> None:
    """Clear the cached peer A2A Agent Card discovery table and node cooldowns."""
    _PEER_CARD_CACHE.clear()
    with _NODE_COOLDOWN_LOCK:
        _NODE_COOLDOWN_UNTIL.clear()


def is_node_cooled_down(node_id: str) -> bool:
    if node_id == "local_5070":
        return False
    now = time.monotonic()
    with _NODE_COOLDOWN_LOCK:
        until = _NODE_COOLDOWN_UNTIL.get(node_id, 0.0)
        if until > now:
            return True
        if until:
            _NODE_COOLDOWN_UNTIL.pop(node_id, None)
    return False


def mark_node_unhealthy(node_id: str, cooldown_s: Optional[float] = None) -> None:
    if node_id == "local_5070":
        return
    cd = NODE_COOLDOWN_S if cooldown_s is None else float(cooldown_s)
    with _NODE_COOLDOWN_LOCK:
        _NODE_COOLDOWN_UNTIL[node_id] = time.monotonic() + max(5.0, cd)


def mark_node_healthy(node_id: str) -> None:
    with _NODE_COOLDOWN_LOCK:
        _NODE_COOLDOWN_UNTIL.pop(node_id, None)


def warm_shared_prefix(
    shared_sys_prompt: str,
    local_port: Optional[str] = None,
    timeout_s: float = 6.5,
) -> Dict[str, Any]:
    """Pre-warm a byte-identical shared system prefix into awzeal's GPU KV+DeltaNet prefix slot.

    All parallel spirits using the exact same `messages[0]` system prompt then fork this GPU KV
    state in <1ms via `awzeal_cuda_slot_fork_slice` with zero redundant prefill.
    """
    if not shared_sys_prompt or len(shared_sys_prompt) < 128:
        return {"ok": False, "reason": "prefix_too_short"}
    port = str(local_port or os.environ.get("AWNIX_MODEL_PORT", "10000"))
    url = f"http://127.0.0.1:{port}/v1/prefix/warm"
    payload = {
        "messages": [
            {"role": "system", "content": shared_sys_prompt},
            {"role": "user", "content": "sync"},
        ]
    }
    try:
        return _default_http_post(url, payload, {"Content-Type": "application/json"}, timeout_s)
    except Exception as exc:
        return {"ok": False, "reason": str(exc)}


def _read_local_daemon_token() -> str:
    env_tok = os.environ.get("AWNIX_LOCAL_A2A_TOKEN", "").strip()
    if env_tok:
        return env_tok
    try:
        p = Path.home() / ".aither" / "daemon-token"
        if p.is_file():
            return p.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


def _read_local_a2a_public_key() -> str:
    try:
        key_dir = Path(os.environ.get("AITHER_A2A_IDENTITY_DIR") or (Path.home() / ".aither" / "a2a"))
        p = key_dir / "public_key"
        if p.is_file():
            val = p.read_text(encoding="utf-8").strip()
            if len(val) == 64:
                return val
    except OSError:
        pass
    return ""


def _local_node_id() -> str:
    env_id = (os.environ.get("AITHER_NODE_ID") or "").strip()
    if env_id:
        return env_id
    try:
        import socket as _sock
        hn = (_sock.gethostname() or "").strip()
        if hn:
            return hn
    except OSError:
        pass
    return "local"


def default_mesh_endpoints(local_model_id: str = "bonsai-selfhost") -> Dict[str, NodeEndpoint]:
    """Return local loopback + any explicitly configured mesh endpoints (env / ~/.config/awnix/mesh.env)."""
    _load_mesh_env()
    llm_port = os.environ.get("AWNIX_MODEL_PORT", "10000")
    agent_port = os.environ.get("AWNIX_AGENT_PORT", "10001")
    host_5090 = os.environ.get("AWNIX_5090_HOST", "").strip()
    host_spark = os.environ.get("AWNIX_SPARK_HOST", "").strip()
    local_id = _local_node_id()
    local_chat = os.environ.get(
        "AWNIX_LOCAL_LLM_URL", f"http://127.0.0.1:{llm_port}/v1/chat/completions"
    )
    local_image = os.environ.get(
        "AWNIX_LOCAL_IMAGE_GEN_URL", f"http://127.0.0.1:{llm_port}/v1/images/generations"
    )
    local_a2a = os.environ.get("AWNIX_LOCAL_A2A_URL", f"http://127.0.0.1:{agent_port}")
    local_a2a_token = _read_local_daemon_token()

    interactive_hdrs = {
        "Content-Type": "application/json",
        "X-Priority": "critical",
        "X-Caller-Priority": "0",
    }

    endpoints: Dict[str, NodeEndpoint] = {
        "local_5070": NodeEndpoint(
            node_id="local_5070",
            label=f"{local_id} (Local)",
            tag="a2a→local",
            chat_url=local_chat,
            model=local_model_id or "bonsai-selfhost",
            temperature=0.2,
            presence_penalty=1.0,
            enable_thinking=False,
            include_reasoning_budget=True,
            priority_headers=interactive_hdrs,
            timeout_s=22.0,
            is_local=True,
            image_url=local_image,
            a2a_base_url=local_a2a,
            a2a_token=local_a2a_token,
        ),
    }

    rtx5090_chat_env = os.environ.get("AWNIX_5090_LLM_URL", "").strip()
    if host_5090 or rtx5090_chat_env:
        rtx5090_chat = rtx5090_chat_env or f"http://{host_5090}:8098/v1/chat/completions"
        rtx5090_image = os.environ.get(
            "AWNIX_IMAGE_GEN_URL", f"http://{host_5090}:8098/v1/images/generations" if host_5090 else ""
        )
        rtx5090_a2a = os.environ.get("AWNIX_5090_A2A_URL", f"http://{host_5090}:8099" if host_5090 else "")
        endpoints["rtx5090"] = NodeEndpoint(
            node_id="rtx5090",
            label=f"{host_5090 or 'mesh-gpu'} (Remote GPU)",
            tag="a2a→remote-gpu",
            chat_url=rtx5090_chat,
            model=os.environ.get("AWNIX_5090_MODEL", "bonsai2.5-27b-5090"),
            temperature=0.2,
            presence_penalty=1.0,
            enable_thinking=False,
            include_reasoning_budget=True,
            priority_headers=interactive_hdrs,
            timeout_s=5.5,
            is_local=False,
            image_url=rtx5090_image,
            a2a_base_url=rtx5090_a2a,
            a2a_token=os.environ.get("AWNIX_5090_A2A_TOKEN", ""),
        )

    spark_chat_env = os.environ.get("AWNIX_SPARK_LLM_URL", "").strip()
    if host_spark or spark_chat_env:
        spark_chat = spark_chat_env or f"http://{host_spark}:8124/v1/chat/completions"
        spark_a2a = os.environ.get("AWNIX_SPARK_A2A_URL", f"http://{host_spark}:10001" if host_spark else "")
        spark_image = os.environ.get(
            "AWNIX_SPARK_IMAGE_GEN_URL", f"http://{host_spark}:8098/v1/images/generations" if host_spark else ""
        )
        endpoints["spark"] = NodeEndpoint(
            node_id="spark",
            label=f"{host_spark or 'mesh-compute'} (Remote Compute)",
            tag="a2a→compute",
            chat_url=spark_chat,
            model=os.environ.get("AWNIX_SPARK_MODEL", "deepseek-v4-flash"),
            temperature=0.7,
            presence_penalty=0.0,
            enable_thinking=False,
            include_reasoning_budget=False,
            priority_headers={"Content-Type": "application/json"},
            timeout_s=5.5,
            is_local=False,
            image_url=spark_image,
            a2a_base_url=spark_a2a,
            a2a_token=os.environ.get("AWNIX_SPARK_A2A_TOKEN", ""),
        )

    return endpoints


def normalize_mode(mode: Optional[str]) -> str:
    """Validate and normalize routing posture."""
    m = (mode or "").strip().lower()
    if m in VALID_MODES:
        return m
    raise ValueError(f"Unsupported routing mode {mode!r}; expected one of {VALID_MODES}")


def is_deep_prompt(prompt: str) -> bool:
    """Return True if a prompt for Aither warrants routing to RTX 5090 over fast local 5070."""
    text = (prompt or "").strip()
    if not text:
        return False
    if len(text.split()) >= 14:
        return True
    return bool(_DEEP_PROMPT_RE.search(text))


def resolve_route_chain(
    spirit_id: str,
    prompt: str = "",
    mode: str = DEFAULT_MODE,
    local_model_id: str = "bonsai-selfhost",
    endpoints: Optional[Mapping[str, NodeEndpoint]] = None,
) -> List[NodeEndpoint]:
    """Return the ordered failover chain of nodes for a given spirit, prompt, and mode."""
    posture = normalize_mode(mode)
    eps = dict(endpoints) if endpoints is not None else default_mesh_endpoints(local_model_id)
    local_ep = eps["local_5070"]

    if posture == "local_5070":
        return [
            NodeEndpoint(
                node_id=local_ep.node_id,
                label=local_ep.label,
                tag="local-5070",
                chat_url=local_ep.chat_url,
                model=local_ep.model,
                temperature=0.2,
                presence_penalty=1.0,
                enable_thinking=False,
                include_reasoning_budget=True,
                priority_headers=local_ep.priority_headers,
                timeout_s=local_ep.timeout_s,
                is_local=True,
                image_url=local_ep.image_url,
            )
        ]

    sid = (spirit_id or "aither").strip().lower()
    spark_ep = eps["spark"]
    rtx5090_ep = eps["rtx5090"]

    if sid in SPARK_SPIRITS:
        return [spark_ep, rtx5090_ep, local_ep]
    if sid in RTX5090_SPIRITS:
        return [rtx5090_ep, spark_ep, local_ep]
    # Aither: fast local 5070 (<1s) for quick turns, RTX 5090 for deeper prompts
    if is_deep_prompt(prompt):
        return [rtx5090_ep, local_ep, spark_ep]
    return [local_ep, rtx5090_ep, spark_ep]


def _default_http_post(
    url: str,
    payload: Dict[str, Any],
    headers: Dict[str, str],
    timeout_s: float,
) -> Dict[str, Any]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        raw = resp.read().decode("utf-8", "ignore")
    return json.loads(raw)


def _default_http_get(
    url: str,
    headers: Dict[str, str],
    timeout_s: float,
) -> Dict[str, Any]:
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        raw = resp.read().decode("utf-8", "ignore")
    return json.loads(raw)


def _resolve_peer_a2a_url(base_url: str, card: Mapping[str, Any]) -> str:
    """Resolve the peer's POST /a2a URL from its Agent Card, rewriting loopback hosts."""
    base = base_url.rstrip("/")
    candidate = ""
    interfaces = card.get("interfaces")
    if isinstance(interfaces, list):
        for iface in interfaces:
            if not isinstance(iface, Mapping):
                continue
            u = str(iface.get("url") or "").strip()
            if u and u.rstrip("/").endswith("/a2a"):
                candidate = u
                break
    if not candidate:
        raw_url = str(card.get("url") or "").strip().rstrip("/")
        if raw_url:
            candidate = raw_url if raw_url.endswith("/a2a") else f"{raw_url}/a2a"
    if not candidate:
        return f"{base}/a2a"

    base_parts = urllib.parse.urlparse(base)
    cand_parts = urllib.parse.urlparse(candidate)
    if (
        cand_parts.hostname in ("localhost", "127.0.0.1", "::1")
        and base_parts.hostname
        and base_parts.hostname not in ("localhost", "127.0.0.1", "::1")
    ):
        port = cand_parts.port or base_parts.port
        netloc = f"{base_parts.hostname}:{port}" if port else base_parts.hostname
        candidate = urllib.parse.urlunparse(
            (
                base_parts.scheme or cand_parts.scheme or "http",
                netloc,
                cand_parts.path or "/a2a",
                "",
                "",
                "",
            )
        )
    return candidate


def discover_peer_card(
    base_url: str,
    token: str = "",
    http_get: Optional[HttpGetFn] = None,
    timeout_s: float = 2.5,
    ttl_s: float = 60.0,
    negative_ttl_s: float = 15.0,
) -> Optional[PeerAgentCard]:
    """Discover a peer awnode/awdk canonical A2A Agent Card with TTL caching."""
    base = (base_url or "").strip().rstrip("/")
    if not base:
        return None
    now = time.monotonic()
    cached = _PEER_CARD_CACHE.get(base)
    if cached is not None and cached[0] > now:
        return cached[1]

    getter = http_get or _default_http_get
    headers: Dict[str, str] = {"Accept": "application/json"}
    if token:
        headers["X-Aither-Local-Token"] = token
        headers["Authorization"] = f"Bearer {token}"

    for path in ("/.well-known/agent-card.json", "/.well-known/agent.json"):
        try:
            data = getter(f"{base}{path}", headers, timeout_s)
            if isinstance(data, Mapping) and (data.get("name") or data.get("interfaces") or data.get("url")):
                card = PeerAgentCard(
                    base_url=base,
                    a2a_url=_resolve_peer_a2a_url(base, data),
                    name=str(data.get("name") or ""),
                    public_key=str(data.get("public_key") or ""),
                    protocol_version=str(data.get("protocolVersion") or ""),
                    raw=dict(data),
                )
                _PEER_CARD_CACHE[base] = (now + ttl_s, card)
                return card
        except Exception:
            continue

    _PEER_CARD_CACHE[base] = (now + negative_ttl_s, None)
    return None


def _extract_parts_text(parts: Any) -> str:
    if not isinstance(parts, list):
        return ""
    chunks: List[str] = []
    for part in parts:
        if isinstance(part, str) and part.strip():
            chunks.append(part.strip())
        elif isinstance(part, Mapping):
            txt = part.get("text")
            if isinstance(txt, str) and txt.strip():
                chunks.append(txt.strip())
    return "\n".join(chunks)


def extract_a2a_reply_text(rpc_resp: Mapping[str, Any]) -> str:
    """Extract reply text from a canonical A2A JSON-RPC 2.0 response."""
    if not isinstance(rpc_resp, Mapping) or rpc_resp.get("error"):
        return ""
    result = rpc_resp.get("result")
    if not isinstance(result, Mapping):
        return ""

    # 1. result.message.parts (awdk A2AServer _send_result)
    msg = result.get("message")
    if isinstance(msg, Mapping):
        txt = _extract_parts_text(msg.get("parts"))
        if txt:
            return txt

    # 2. result.status.message.parts (canonical A2A v0.3 Task)
    status = result.get("status")
    if isinstance(status, Mapping) and isinstance(status.get("message"), Mapping):
        txt = _extract_parts_text(status["message"].get("parts"))
        if txt:
            return txt

    # 3. result.artifacts[*].parts
    artifacts = result.get("artifacts")
    if isinstance(artifacts, list):
        for art in artifacts:
            if isinstance(art, Mapping):
                txt = _extract_parts_text(art.get("parts"))
                if txt:
                    return txt

    # 4. result.task.history[-1] / result.history[-1]
    for container in (result, result.get("task")):
        if isinstance(container, Mapping):
            history = container.get("history")
            if isinstance(history, list):
                for item in reversed(history):
                    if isinstance(item, Mapping) and item.get("role") == "agent":
                        txt = _extract_parts_text(item.get("parts"))
                        if txt:
                            return txt
    return ""


def call_peer_a2a(
    ep: NodeEndpoint,
    spirit_id: str,
    sys_prompt: str,
    user_prompt: str,
    http_get: Optional[HttpGetFn] = None,
    http_post: Optional[HttpPostFn] = None,
) -> Optional[Tuple[str, PeerAgentCard]]:
    """Discover a peer's canonical A2A Agent Card and dispatch via POST /a2a message/send."""
    if not ep.a2a_base_url:
        return None
    card = discover_peer_card(
        ep.a2a_base_url,
        token=ep.a2a_token,
        http_get=http_get,
        timeout_s=min(2.5, ep.timeout_s),
    )
    if card is None:
        return None

    poster = http_post or _default_http_post
    headers: Dict[str, str] = {"Content-Type": "application/json"}
    if ep.a2a_token:
        headers["X-Aither-Local-Token"] = ep.a2a_token
        headers["Authorization"] = f"Bearer {ep.a2a_token}"

    combined_text = user_prompt if not sys_prompt else f"{sys_prompt}\n\n{user_prompt}"
    isolated_ctx = f"voice-room-{spirit_id}-{uuid.uuid4().hex[:8]}"
    rpc_payload: Dict[str, Any] = {
        "jsonrpc": "2.0",
        "id": f"mesh-{uuid.uuid4().hex[:10]}",
        "method": "message/send",
        "params": {
            "contextId": isolated_ctx,
            "sessionId": isolated_ctx,
            "message": {
                "role": "user",
                "contextId": isolated_ctx,
                "parts": [{"kind": "text", "text": combined_text}],
                "metadata": {
                    "priority": "user",
                    "source": "voice_room:a2a_mesh",
                    "spirit": spirit_id,
                    "session_id": isolated_ctx,
                },
            },
            "metadata": {
                "spirit": spirit_id,
                "mode": "a2a_mesh",
                "session_id": isolated_ctx,
            },
        },
    }
    resp = poster(card.a2a_url, rpc_payload, headers, ep.timeout_s)
    text = extract_a2a_reply_text(resp)
    if text:
        return text, card
    return None


def _build_chat_payload(
    ep: NodeEndpoint,
    sys_prompt: str,
    user_prompt: str,
    max_tokens: int,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "model": ep.model,
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "max_tokens": int(max_tokens),
        "temperature": ep.temperature,
        "presence_penalty": ep.presence_penalty,
        "chat_template_kwargs": {"enable_thinking": ep.enable_thinking},
    }
    if ep.include_reasoning_budget:
        payload["reasoning_budget"] = 0
        payload["priority"] = "interactive"
    return payload


def call_mesh_chat(
    spirit_id: str,
    sys_prompt: str,
    user_prompt: str,
    mode: str = DEFAULT_MODE,
    local_model_id: str = "bonsai-selfhost",
    max_tokens: int = 160,
    raw_prompt: str = "",
    http_post: Optional[HttpPostFn] = None,
    http_get: Optional[HttpGetFn] = None,
    endpoints: Optional[Mapping[str, NodeEndpoint]] = None,
    prefer_a2a: bool = True,
) -> MeshChatResult:
    """Execute a role-aware A2A mesh chat completion with automatic failover.

    In ``a2a_mesh`` mode, discovers each peer's canonical A2A Agent Card first
    (``/.well-known/agent-card.json`` / ``/.well-known/agent.json``) and dispatches
    via JSON-RPC 2.0 ``POST /a2a`` (``message/send``), falling back gracefully to
    direct inference (``:10000`` / ``:8098`` / ``:8124``) when a peer daemon is
    offline or unreachable.
    """
    posture = normalize_mode(mode)
    chain = resolve_route_chain(
        spirit_id=spirit_id,
        prompt=raw_prompt or user_prompt,
        mode=posture,
        local_model_id=local_model_id,
        endpoints=endpoints,
    )
    poster = http_post or _default_http_post
    failed_nodes: List[str] = []
    last_exc: Optional[Exception] = None

    for ep in chain:
        if not ep.is_local and is_node_cooled_down(ep.node_id):
            failed_nodes.append(f"{ep.node_id}:cooldown")
            continue
        t0 = time.monotonic()
        # Step 1 (a2a_mesh only): discover peer awnode/awdk A2A Agent Card & dispatch message/send
        if posture == "a2a_mesh" and prefer_a2a and ep.a2a_base_url:
            try:
                a2a_out = call_peer_a2a(
                    ep=ep,
                    spirit_id=spirit_id,
                    sys_prompt=sys_prompt,
                    user_prompt=user_prompt,
                    http_get=http_get,
                    http_post=poster,
                )
                if a2a_out is not None:
                    reply_text, card = a2a_out
                    mark_node_healthy(ep.node_id)
                    latency_ms = int((time.monotonic() - t0) * 1000)
                    return MeshChatResult(
                        text=reply_text,
                        tag=ep.tag,
                        node_id=ep.node_id,
                        model=ep.model,
                        mode=posture,
                        latency_ms=latency_ms,
                        failover_from=tuple(failed_nodes),
                        transport="a2a",
                        peer_public_key=card.public_key,
                    )
            except Exception as exc:
                last_exc = exc
                failed_nodes.append(f"{ep.node_id}:a2a:{type(exc).__name__}")

        # Step 2: direct OpenAI-compatible inference (:10000/:8098/:8124) — preserves shared KV prefix
        payload = _build_chat_payload(ep, sys_prompt, user_prompt, max_tokens)
        headers = dict(ep.priority_headers) if ep.priority_headers else {"Content-Type": "application/json"}
        t1 = time.monotonic()
        try:
            data = poster(ep.chat_url, payload, headers, ep.timeout_s)
            raw = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
            usage = data.get("usage") if isinstance(data, Mapping) else {}
            ptd = usage.get("prompt_tokens_details") if isinstance(usage, Mapping) else {}
            cached_toks = int(
                (ptd.get("cached_tokens") if isinstance(ptd, Mapping) else 0)
                or (usage.get("cached_tokens") if isinstance(usage, Mapping) else 0)
                or ((data.get("timings") or {}).get("cache_n") if isinstance(data, Mapping) else 0)
                or 0
            )
            if raw.strip():
                mark_node_healthy(ep.node_id)
                latency_ms = int((time.monotonic() - t1) * 1000)
                return MeshChatResult(
                    text=raw,
                    tag=ep.tag,
                    node_id=ep.node_id,
                    model=ep.model,
                    mode=posture,
                    latency_ms=latency_ms,
                    failover_from=tuple(failed_nodes),
                    transport="direct",
                    cached_tokens=cached_toks,
                )
            failed_nodes.append(f"{ep.node_id}:empty")
        except Exception as exc:
            last_exc = exc
            mark_node_unhealthy(ep.node_id)
            failed_nodes.append(f"{ep.node_id}:{type(exc).__name__}")

    raise RuntimeError(f"All mesh targets failed ({', '.join(failed_nodes)}): {last_exc}")


def call_mesh_image(
    prompt: str,
    mode: str = DEFAULT_MODE,
    model: str = "sana-sprint-0.6b",
    size: str = "1024x1024",
    http_post: Optional[HttpPostFn] = None,
    endpoints: Optional[Mapping[str, NodeEndpoint]] = None,
) -> Dict[str, Any]:
    """Generate an image via SANA on RTX 5090 (:8098) in a2a_mesh mode or local on-demand SANA in local_5070 mode."""
    posture = normalize_mode(mode)
    eps = dict(endpoints) if endpoints is not None else default_mesh_endpoints()
    poster = http_post or _default_http_post

    if posture == "local_5070":
        targets = [eps["local_5070"]]
    else:
        targets = [eps["rtx5090"], eps["local_5070"]]

    payload = {
        "model": model,
        "prompt": prompt,
        "n": 1,
        "size": size,
        "response_format": "b64_json",
    }
    errors: List[str] = []
    for ep in targets:
        if not ep.image_url:
            continue
        tag = "local-5070" if posture == "local_5070" else ep.tag
        headers = {
            "Content-Type": "application/json",
            "X-Priority": "p2",
            "X-Aither-Lane": "IMAGE_LANE_P2",
        }
        try:
            data = poster(ep.image_url, payload, headers, 30.0)
            items = data.get("data") or []
            if items and isinstance(items[0], dict):
                first = items[0]
                return {
                    "ok": True,
                    "node_id": ep.node_id,
                    "tag": tag,
                    "model": model,
                    "endpoint": ep.image_url,
                    "b64_json": first.get("b64_json", ""),
                    "url": first.get("url", ""),
                    "revised_prompt": first.get("revised_prompt", prompt),
                }
            errors.append(f"{ep.node_id}:empty_data")
        except Exception as exc:
            errors.append(f"{ep.node_id}:{exc}")

    return {
        "ok": False,
        "model": model,
        "error": "; ".join(errors) or "no image endpoint configured",
    }


def build_agent_card(
    host_url: str = "http://127.0.0.1:9446",
    mode: str = DEFAULT_MODE,
    hardware: Optional[Mapping[str, Any]] = None,
    capabilities: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Build a canonical A2A Agent Card for the local Command Center (`:9446`)."""
    base = host_url.rstrip("/")
    local_id = _local_node_id()
    caps = list(capabilities) if capabilities is not None else [
        "voice_io",
        "local_ui_control",
        "fast_chat",
        "on_demand_sana",
    ]
    hw = dict(hardware) if hardware is not None else {}

    skill_defs = {
        "voice_io": {
            "id": "voice_io",
            "name": "Hands-Free Voice Room I/O",
            "description": "PipeWire WebRTC AEC microphone capture, local Whisper STT (:10004), and serialized multi-spirit voice playback.",
            "tags": ["voice", "stt", "tts", "pipewire", "aec"],
        },
        "local_ui_control": {
            "id": "local_ui_control",
            "name": "Local Hyprland Desktop & Window Control",
            "description": "Live window inspection, workspace focus/move, app launching, and desktop telemetry on the local device.",
            "tags": ["hyprland", "desktop", "ui", "windows"],
        },
        "fast_chat": {
            "id": "fast_chat",
            "name": "Local & Mesh A2A Multi-Spirit Chat",
            "description": "Role-aware routing across the local LLM (:10000) and any configured AitherMesh peers with live failover.",
            "tags": ["chat", "a2a", "mesh", "multi-agent"],
        },
        "on_demand_sana": {
            "id": "on_demand_sana",
            "name": "On-Demand SANA Image Generation",
            "description": "Fast SANA Sprint image synthesis via local on-demand SANA or a configured mesh peer.",
            "tags": ["image", "sana-sprint-0.6b", "awzeal_sana", "diffusion"],
        },
    }
    skills = [
        skill_defs[c]
        if c in skill_defs
        else {"id": c, "name": c.replace("_", " ").title(), "description": c, "tags": [c]}
        for c in caps
    ]

    mesh_nodes: Dict[str, str] = {
        "local_5070": f"http://127.0.0.1:{os.environ.get('AWNIX_MODEL_PORT', '10000')}",
    }
    a2a_daemons: Dict[str, str] = {
        "local_5070": f"http://127.0.0.1:{os.environ.get('AWNIX_AGENT_PORT', '10001')}",
    }
    host_5090 = os.environ.get("AWNIX_5090_HOST", "").strip()
    if host_5090:
        mesh_nodes["rtx5090"] = f"http://{host_5090}:8098"
        a2a_daemons["rtx5090"] = f"http://{host_5090}:8099"
    host_spark = os.environ.get("AWNIX_SPARK_HOST", "").strip()
    if host_spark:
        mesh_nodes["spark"] = f"http://{host_spark}:8124"
        a2a_daemons["spark"] = f"http://{host_spark}:10001"

    card: Dict[str, Any] = {
        "protocolVersion": "0.3.0",
        "name": f"AitherOS {local_id} Command Center",
        "description": "AitherOS Multi-Agent Voice Room and Local/Mesh A2A Router.",
        "url": f"{base}/a2a",
        "version": "1.0.0",
        "provider": {
            "organization": "Aitherium",
            "url": "https://aitherium.com",
        },
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "stateTransitionHistory": True,
        },
        "defaultInputModes": ["text/plain", "audio/wav"],
        "defaultOutputModes": ["text/plain", "audio/wav", "image/png"],
        "interfaces": [
            {"url": f"{base}/a2a", "transport": "JSONRPC"},
        ],
        "preferredTransport": "JSONRPC",
        "skills": skills,
        "aither": {
            "node_id": local_id,
            "routing_mode": mode,
            "capabilities": caps,
            "hardware": hw,
            "mesh_nodes": mesh_nodes,
            "a2a_daemons": a2a_daemons,
        },
    }
    pub_key = _read_local_a2a_public_key()
    if pub_key:
        card["public_key"] = pub_key
    return card


def _extract_a2a_text(params: Mapping[str, Any]) -> str:
    msg = params.get("message")
    if isinstance(msg, Mapping):
        parts = msg.get("parts")
        if isinstance(parts, list):
            chunks: List[str] = []
            for part in parts:
                if isinstance(part, Mapping):
                    txt = part.get("text")
                    if isinstance(txt, str) and txt.strip():
                        chunks.append(txt.strip())
            if chunks:
                return "\n".join(chunks)
        content = msg.get("content")
        if isinstance(content, str) and content.strip():
            return content.strip()
    txt = params.get("text")
    if isinstance(txt, str) and txt.strip():
        return txt.strip()
    return ""


def handle_a2a_rpc(
    payload: Any,
    dispatch_fn: Callable[[str, Optional[str], Optional[str]], Dict[str, Any]],
) -> Tuple[int, Dict[str, Any]]:
    """Handle JSON-RPC 2.0 A2A `message/send` and `tasks/send` requests."""
    if not isinstance(payload, Mapping):
        return 400, {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid Request: expected JSON object"},
        }

    req_id = payload.get("id")
    method = str(payload.get("method") or "").strip()
    if method not in ("message/send", "tasks/send"):
        return 200, {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method or '(empty)'}"},
        }

    params = payload.get("params")
    if not isinstance(params, Mapping):
        return 200, {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32602, "message": "Invalid params: expected object"},
        }

    text = _extract_a2a_text(params)
    if not text:
        return 200, {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32602, "message": "Invalid params: missing message text"},
        }

    meta = params.get("metadata") if isinstance(params.get("metadata"), Mapping) else {}
    spirit_id = str(meta.get("spirit") or "").strip() or None
    mode_override = str(meta.get("mode") or "").strip() or None

    task_id = str(params.get("id") or f"task-{uuid.uuid4().hex[:12]}")
    context_id = str(params.get("contextId") or params.get("sessionId") or f"ctx-{uuid.uuid4().hex[:8]}")

    try:
        outcome = dispatch_fn(text, spirit_id, mode_override)
    except Exception as exc:
        return 200, {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32000, "message": f"A2A execution error: {exc}"},
        }

    reply_text = str(outcome.get("text") or "").strip()
    now_iso = _dt.datetime.now(_dt.timezone.utc).isoformat()
    turns = outcome.get("turns") or []

    result_obj: Dict[str, Any] = {
        "id": task_id,
        "contextId": context_id,
        "kind": "task",
        "status": {
            "state": "completed",
            "timestamp": now_iso,
            "message": {
                "role": "agent",
                "messageId": f"msg-{uuid.uuid4().hex[:12]}",
                "parts": [{"kind": "text", "text": reply_text}],
            },
        },
        "artifacts": [
            {
                "artifactId": f"art-{uuid.uuid4().hex[:8]}",
                "name": "aither-room-response",
                "parts": [{"kind": "text", "text": reply_text}],
            }
        ],
        "metadata": {
            "mode": outcome.get("mode", DEFAULT_MODE),
            "node": outcome.get("node_id", ""),
            "model": outcome.get("model", ""),
            "tag": outcome.get("tag", ""),
            "turns": turns,
        },
    }
    return 200, {"jsonrpc": "2.0", "id": req_id, "result": result_obj}
