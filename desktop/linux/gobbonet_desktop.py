"""AitherOS Standalone Desktop GobboNet Server.

Folds GobboNet down into a self-contained, zero-cloud, standalone desktop chat
client served on loopback (`http://127.0.0.1:4196/chat.html`), pre-wired to the
local AitherOS LLM/multimodal stack:

  - Same-origin `/llm/*` streaming OpenAI-compatible proxy to:
      1. `aitherzeal-35b-mesh`  (optional configured compute mesh peer — when configured)
      2. `bonsai-2.5-27b-local` (Onyx Zero 127.0.0.1:10000 — local 27B vision)
      3. `aither-agent-brain`   (Onyx Zero 127.0.0.1:10001/chat — persistent agent + 2,060 MCP tools)
  - Live `/active-model.json`, `/models-list.json`, `/swap-model`, `/swap-status`
    so GobboNet's native model switcher hot-swaps backends with zero restart.
  - Same-origin `/api/mediaforge/*` (local MediaForge :8200 / ArtCraft bridge :12345)
    and `/api/tts` (Chatterbox-Turbo :8768) for local card portraits & voice.

Python 3.10+ compatible.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional

try:
    import httpx
    import uvicorn
    from fastapi import FastAPI, HTTPException, Request
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
except ImportError:  # allow importing _default_backends() in offline CI without web deps
    httpx = None  # type: ignore[assignment]
    uvicorn = None  # type: ignore[assignment]
    FastAPI = HTTPException = Request = CORSMiddleware = None  # type: ignore[assignment,misc]
    FileResponse = JSONResponse = Response = StreamingResponse = None  # type: ignore[assignment,misc]

logger = logging.getLogger("aither.gobbonet_desktop")

DEFAULT_PORT = 4196


@dataclass
class ModelBackend:
    id: str
    file: str
    name: str
    family: str
    url: str
    model_param: str
    max_ctx: int = 32768
    default_ctx: int = 16384
    thinking_format: str = "deepseek"
    hint: str = ""
    mode: str = "openai"  # "openai" | "awsh_agent"


def _default_backends() -> List[ModelBackend]:
    mesh_spark_host = ""
    try:
        from awnix_mesh_config import get_spark_host
        mesh_spark_host = get_spark_host()
    except Exception:
        mesh_spark_host = os.environ.get("AWNIX_SPARK_HOST", "").strip()
    spark_url = (
        os.environ.get("GOBBONET_SPARK_URL")
        or (f"http://{mesh_spark_host}:8124" if mesh_spark_host else "")
    ).rstrip("/")
    local_url = (os.environ.get("GOBBONET_LOCAL_LLM_URL") or "http://127.0.0.1:10000").rstrip("/")
    agent_url = (os.environ.get("GOBBONET_AGENT_URL") or "http://127.0.0.1:10001").rstrip("/")
    uncensored_url = (
        os.environ.get("GOBBONET_UNCENSORED_URL")
        or (f"http://{mesh_spark_host}:8121" if mesh_spark_host else "")
    ).rstrip("/")
    inkling_url = (
        os.environ.get("GOBBONET_INKLING_URL")
        or (f"http://{mesh_spark_host}:8122" if mesh_spark_host else "")
    ).rstrip("/")
    local_only = os.environ.get("GOBBONET_LOCAL_ONLY", "0").strip().lower() in ("1", "true", "yes")
    backends = [
        ModelBackend(
            id="bonsai-2.5-27b-local",
            file="bonsai-2.5-27b-local.aither",
            name="Aither Local On-Device LLM (127.0.0.1:10000 · Offline-First)",
            family="qwen",
            url=local_url,
            model_param="Ternary-Bonsai-2.5-27B-PTQ1_0",
            max_ctx=8192,
            default_ctx=8192,
            thinking_format="deepseek",
            hint="Local-first on-device model via awzeal (:10000). Works 100% offline with zero cloud/mesh dependency.",
        ),
        ModelBackend(
            id="aither-agent-brain",
            file="aither-agent-brain.aither",
            name="Aither Persistent Agent (Local Tools + ArtCraft & AitherOne MCP)",
            family="aither",
            url=agent_url,
            model_param="aither-agent",
            max_ctx=32768,
            default_ctx=16384,
            thinking_format="none",
            hint="Local persistent awsh-agent (:10001/chat) with memory and direct ArtCraft (:12345/mcp) + AitherOne (:8224/mcp) tools.",
            mode="awsh_agent",
        ),
    ]
    if not local_only:
        if spark_url:
            backends.append(
                ModelBackend(
                    id="aitherzeal-35b-dgx",
                    file="aitherzeal-35b-dgx.aither",
                    name="AitherZeal 35B-A3B (Compute Mesh)",
                    family="qwen",
                    url=spark_url,
                    model_param="aitherzeal-35b-dgx",
                    max_ctx=131072,
                    default_ctx=32768,
                    thinking_format="deepseek",
                    hint="Optional mesh tier: AitherZeal 35B MoTE over AitherMesh.",
                )
            )
        if inkling_url:
            backends.append(
                ModelBackend(
                    id="inkling-2-mini-uncensored",
                    file="inkling-2-mini-uncensored.aither",
                    name="Inkling 2 Mini Uncensored · 26B Looped MoE (Compute Mesh)",
                    family="inkling",
                    url=inkling_url,
                    model_param="inkling-2-mini",
                    max_ctx=16384,
                    default_ctx=8192,
                    thinking_format="deepseek",
                    hint="Optional mesh tier: Inkling 2 Mini (26B Looped MoE) over AitherMesh (:8122).",
                )
            )
        if uncensored_url:
            backends.append(
                ModelBackend(
                    id="qwen3-14b-abliterated",
                    file="qwen3-14b-abliterated.aither",
                    name="Qwen3 14B Abliterated · Private Roleplay (Compute Mesh)",
                    family="qwen",
                    url=uncensored_url,
                    model_param="qwen3-14b-abliterated",
                    max_ctx=16384,
                    default_ctx=8192,
                    thinking_format="deepseek",
                    hint="Optional mesh tier: Qwen3-14B Q4_K_M over AitherMesh (:8121).",
                )
            )
    return backends


def _read_daemon_token() -> str:
    for path in (
        Path.home() / ".aither" / "daemon-token",
    ):
        try:
            tok = path.read_text(encoding="utf-8").strip()
            if tok:
                return tok
        except OSError:
            continue
    return os.environ.get("AITHER_LOCAL_TOKEN", "").strip()


def _detect_static_root(explicit: Optional[str] = None) -> Path:
    env_root = (os.environ.get("AITHEROS_ROOT") or os.environ.get("AITHER_REPO_ROOT") or "").strip()
    candidates = [
        Path(explicit) if explicit else None,
        Path(os.environ.get("GOBBONET_STATIC_DIR", "")) if os.environ.get("GOBBONET_STATIC_DIR") else None,
        Path.home() / ".local" / "share" / "awnix-gobbonet" / "web",
        Path("/opt/gobbonet"),
        Path(env_root) / ".PRODUCTS" / ".GOBBONET" / "upstream" if env_root else None,
    ]
    for cand in candidates:
        if cand and (cand / "chat.html").is_file():
            return cand
    return Path.home() / ".local" / "share" / "awnix-gobbonet" / "web"


def create_app(
    *,
    static_dir: Optional[str] = None,
    backends: Optional[List[ModelBackend]] = None,
) -> FastAPI:
    root = _detect_static_root(static_dir)
    pool = backends if backends is not None else _default_backends()
    state: Dict[str, Any] = {
        "active_file": pool[0].file if pool else "",
        "swap_phase": "ready",
        "swap_message": "Active",
    }
    artcraft_url = (os.environ.get("AITHER_ARTCRAFT_URL") or "http://127.0.0.1:12345").rstrip("/")
    aitherone_url = (os.environ.get("AITHER_AITHERONE_URL") or "http://127.0.0.1:8224").rstrip("/")
    mediaforge_url = (os.environ.get("AITHER_MEDIAFORGE_URL") or artcraft_url).rstrip("/")
    if ":8200" in mediaforge_url:
        mediaforge_url = artcraft_url
    voice_url = (os.environ.get("AITHER_VOICE_URL") or "http://127.0.0.1:8768").rstrip("/")

    app = FastAPI(title="GobboNet Standalone Desktop Client", version="1.0.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^http://(localhost|127\.0\.0\.1)(:\d+)?$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _active_backend() -> ModelBackend:
        for b in pool:
            if b.file == state["active_file"]:
                return b
        return pool[0]

    @app.get("/health")
    async def health() -> Dict[str, Any]:
        b = _active_backend()
        return {
            "ok": True,
            "service": "awnix-gobbonet",
            "mode": "local-first",
            "static_root": str(root),
            "active_model": b.id,
            "active_url": b.url,
            "artcraft_url": artcraft_url,
            "artcraft_mcp_url": f"{artcraft_url}/mcp",
            "aitherone_url": aitherone_url,
            "aitherone_mcp_url": f"{aitherone_url}/mcp",
            "mcp_url": "http://127.0.0.1:4196/mcp",
            "webmcp_url": "http://127.0.0.1:4196/webmcp.js",
        }

    @app.get("/active-model.json")
    async def active_model_json() -> Dict[str, Any]:
        b = _active_backend()
        return {
            "id": b.id,
            "file": b.file,
            "name": b.name,
            "family": b.family,
            "maxCtx": b.max_ctx,
            "defaultCtx": b.default_ctx,
            "thinkingFormat": b.thinking_format,
            "hint": b.hint,
        }

    @app.get("/models-list.json")
    async def models_list_json() -> Dict[str, Any]:
        cur = _active_backend().file
        return {
            "models": [
                {
                    "id": b.id,
                    "file": b.file,
                    "name": b.name,
                    "family": b.family,
                    "thinkingFormat": b.thinking_format,
                    "active": b.file == cur,
                }
                for b in pool
            ]
        }

    @app.post("/swap-model")
    async def swap_model(request: Request) -> JSONResponse:
        body = await request.json()
        want = str(body.get("file") or body.get("id") or "").strip()
        matched = next((b for b in pool if b.file == want or b.id == want), None)
        if not matched:
            raise HTTPException(status_code=404, detail={"message": f"Unknown model: {want}"})
        state["active_file"] = matched.file
        state["swap_phase"] = "ready"
        state["swap_message"] = f"Switched to {matched.name}"
        return JSONResponse(status_code=202, content={"ok": True, "file": matched.file, "name": matched.name})

    @app.get("/swap-status")
    async def swap_status() -> Dict[str, Any]:
        return {"phase": state["swap_phase"], "message": state["swap_message"]}

    @app.get("/llm/health")
    async def llm_health() -> Dict[str, Any]:
        b = _active_backend()
        return {"status": "ok", "model": b.id, "upstream": b.url}

    @app.get("/llm/props")
    async def llm_props() -> Dict[str, Any]:
        b = _active_backend()
        return {
            "default_generation_settings": {"n_ctx": b.default_ctx},
            "total_slots": 1,
            "model_path": b.file,
        }

    @app.get("/llm/v1/models")
    async def llm_models() -> Dict[str, Any]:
        now = int(time.time())
        return {
            "object": "list",
            "data": [
                {"id": b.model_param, "object": "model", "created": now, "owned_by": "aitheros-local"}
                for b in pool
            ],
        }

    async def _proxy_awsh_agent(body: Dict[str, Any], b: ModelBackend) -> Response:
        messages = body.get("messages") or []
        last_user = ""
        for m in reversed(messages):
            if isinstance(m, dict) and m.get("role") == "user":
                c = m.get("content")
                if isinstance(c, str):
                    last_user = c
                    break
        headers = {"Content-Type": "application/json"}
        tok = _read_daemon_token()
        if tok:
            headers["X-Aither-Local-Token"] = tok
        async with httpx.AsyncClient(timeout=180.0) as client:
            r = await client.post(
                f"{b.url}/chat",
                headers=headers,
                json={"message": last_user or "Hello", "session_id": "gobbonet-desktop"},
            )
            data = r.json() if r.status_code == 200 else {"reply": f"Agent error HTTP {r.status_code}: {r.text[:200]}"}
        reply = str(data.get("reply") or data.get("response") or data.get("content") or "")
        if body.get("stream"):
            async def _sse() -> AsyncIterator[bytes]:
                chunk = {
                    "id": f"chatcmpl-gobbo-{int(time.time())}",
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "model": b.model_param,
                    "choices": [{"index": 0, "delta": {"role": "assistant", "content": reply}, "finish_reason": None}],
                }
                done = {
                    "id": f"chatcmpl-gobbo-{int(time.time())}",
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "model": b.model_param,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                }
                yield f"data: {json.dumps(chunk)}\n\n".encode("utf-8")
                yield f"data: {json.dumps(done)}\n\n".encode("utf-8")
                yield b"data: [DONE]\n\n"
            return StreamingResponse(_sse(), media_type="text/event-stream")
        return JSONResponse(
            {
                "id": f"chatcmpl-gobbo-{int(time.time())}",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": b.model_param,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}],
            }
        )

    @app.post("/llm/v1/chat/completions")
    async def llm_chat_completions(request: Request) -> Response:
        body = await request.json()
        b = _active_backend()
        if b.mode == "awsh_agent":
            return await _proxy_awsh_agent(body, b)

        # Try active backend first, failover to other OpenAI-compatible local backends if offline
        ordered = [b] + [other for other in pool if other.file != b.file and other.mode == "openai"]
        want_stream = bool(body.get("stream"))

        last_err = "No local LLM backend reachable"
        for candidate in ordered:
            payload = dict(body)
            payload["model"] = candidate.model_param
            if candidate.id == "qwen3-14b-abliterated" and isinstance(payload.get("messages"), list):
                msgs = [dict(m) for m in payload["messages"] if isinstance(m, dict)]
                if msgs and msgs[0].get("role") == "system":
                    if "/no_think" not in str(msgs[0].get("content", "")):
                        msgs[0]["content"] = "/no_think\n" + str(msgs[0].get("content", ""))
                else:
                    msgs.insert(0, {"role": "system", "content": "/no_think"})
                payload["messages"] = msgs
            target = f"{candidate.url}/v1/chat/completions"
            if want_stream:
                try:
                    client = httpx.AsyncClient(timeout=httpx.Timeout(connect=5.0, read=300.0, write=30.0, pool=10.0))
                    req_obj = client.build_request("POST", target, json=payload)
                    resp = await client.send(req_obj, stream=True)
                    if resp.status_code != 200:
                        txt = (await resp.aread()).decode("utf-8", errors="replace")[:200]
                        await resp.aclose()
                        await client.aclose()
                        last_err = f"{candidate.id} HTTP {resp.status_code}: {txt}"
                        continue

                    async def _stream_gen(r: httpx.Response = resp, c: httpx.AsyncClient = client) -> AsyncIterator[bytes]:
                        try:
                            async for chunk in r.aiter_bytes():
                                yield chunk
                        finally:
                            await r.aclose()
                            await c.aclose()

                    return StreamingResponse(_stream_gen(), media_type="text/event-stream")
                except Exception as exc:  # noqa: BLE001
                    last_err = f"{candidate.id}: {exc}"
                    continue
            else:
                try:
                    async with httpx.AsyncClient(timeout=180.0) as client:
                        r = await client.post(target, json=payload)
                    if r.status_code == 200:
                        return Response(content=r.content, media_type="application/json")
                    last_err = f"{candidate.id} HTTP {r.status_code}: {r.text[:200]}"
                except Exception as exc:  # noqa: BLE001
                    last_err = f"{candidate.id}: {exc}"
                    continue

        raise HTTPException(status_code=502, detail={"error": {"message": last_err}})

    @app.post("/llm/v1/embeddings")
    async def llm_embeddings(request: Request) -> Response:
        body = await request.json()
        b = _active_backend()
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                r = await client.post(f"{b.url}/v1/embeddings", json=body)
            return Response(content=r.content, status_code=r.status_code, media_type="application/json")
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail={"error": str(exc)})

    @app.api_route("/api/mediaforge/{rest:path}", methods=["GET", "POST"])
    async def mediaforge_proxy(rest: str, request: Request) -> Response:
        target = f"{mediaforge_url}/{rest.lstrip('/')}"
        if request.url.query:
            target = f"{target}?{request.url.query}"
        body = await request.body() if request.method != "GET" else None
        headers = {}
        if request.headers.get("content-type"):
            headers["Content-Type"] = request.headers["content-type"]
        async with httpx.AsyncClient(timeout=180.0) as client:
            r = await client.request(request.method, target, content=body, headers=headers)
        return Response(content=r.content, status_code=r.status_code, media_type=r.headers.get("content-type", "application/json"))

    @app.post("/api/tts")
    async def tts_proxy(request: Request) -> Response:
        body = await request.json()
        async with httpx.AsyncClient(timeout=60.0) as client:
            r = await client.post(
                f"{voice_url}/synthesize",
                json={"text": body.get("text", ""), "voice": body.get("voice", "aither")},
            )
        return Response(content=r.content, status_code=r.status_code, media_type=r.headers.get("content-type", "audio/wav"))

    @app.api_route("/api/artcraft/{rest:path}", methods=["GET", "POST", "DELETE"])
    async def artcraft_proxy(rest: str, request: Request) -> Response:
        target = f"{artcraft_url}/{rest.lstrip('/')}"
        if request.url.query:
            target = f"{target}?{request.url.query}"
        body = await request.body() if request.method != "GET" else None
        headers = {}
        if request.headers.get("content-type"):
            headers["Content-Type"] = request.headers["content-type"]
        async with httpx.AsyncClient(timeout=180.0) as client:
            r = await client.request(request.method, target, content=body, headers=headers)
        return Response(content=r.content, status_code=r.status_code, media_type=r.headers.get("content-type", "application/json"))

    @app.api_route("/api/aitherone/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def aitherone_proxy(rest: str, request: Request) -> Response:
        target = f"{aitherone_url}/{rest.lstrip('/')}"
        if request.url.query:
            target = f"{target}?{request.url.query}"
        body = await request.body() if request.method != "GET" else None
        headers = {}
        if request.headers.get("content-type"):
            headers["Content-Type"] = request.headers["content-type"]
        async with httpx.AsyncClient(timeout=60.0) as client:
            r = await client.request(request.method, target, content=body, headers=headers)
        return Response(content=r.content, status_code=r.status_code, media_type=r.headers.get("content-type", "application/json"))

    async def _call_remote_mcp(base_url: str, tool_name: str, arguments: Optional[Dict[str, Any]] = None, timeout: float = 120.0) -> Dict[str, Any]:
        payload = {
            "jsonrpc": "2.0",
            "id": int(time.time() * 1000),
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments or {}},
        }
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                r = await client.post(f"{base_url.rstrip('/')}/mcp", json=payload)
            if r.status_code >= 400:
                return {"ok": False, "error": f"HTTP {r.status_code}: {r.text[:240]}"}
            j = r.json()
            if "error" in j:
                return {"ok": False, "error": j["error"]}
            res = j.get("result") or {}
            if isinstance(res.get("structuredContent"), dict):
                return res["structuredContent"]
            content = res.get("content") or []
            if content and isinstance(content[0], dict) and content[0].get("text"):
                try:
                    return json.loads(content[0]["text"])
                except Exception:  # noqa: BLE001
                    return {"ok": not bool(res.get("isError")), "text": content[0]["text"]}
            return {"ok": not bool(res.get("isError")), "result": res}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    async def _probe_http_ok(url: str) -> bool:
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                r = await client.get(url)
            return r.status_code < 400
        except Exception:  # noqa: BLE001
            return False

    def _load_characters() -> List[Dict[str, Any]]:
        chars_file = root / "default-characters.json"
        if not chars_file.is_file():
            return []
        try:
            data = json.loads(chars_file.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [c for c in data if isinstance(c, dict)]
            if isinstance(data, dict) and isinstance(data.get("characters"), list):
                return [c for c in data["characters"] if isinstance(c, dict)]
        except Exception:  # noqa: BLE001
            return []
        return []

    @app.post("/api/agents/drive-artcraft")
    async def api_drive_artcraft(request: Request) -> Dict[str, Any]:
        body = await request.json()
        tool = str(body.get("tool") or "artcraft_generate_image").strip()
        args = body.get("arguments") if isinstance(body.get("arguments"), dict) else {
            k: v for k, v in body.items() if k != "tool"
        }
        return await _call_remote_mcp(artcraft_url, tool, args, timeout=180.0)

    @app.post("/api/agents/drive-aitherone")
    async def api_drive_aitherone(request: Request) -> Dict[str, Any]:
        body = await request.json()
        tool = str(body.get("tool") or "one_status").strip()
        args = body.get("arguments") if isinstance(body.get("arguments"), dict) else {
            k: v for k, v in body.items() if k != "tool"
        }
        return await _call_remote_mcp(aitherone_url, tool, args, timeout=60.0)

    # ── GobboNet MCP (Streamable HTTP JSON-RPC 2.0) + WebMCP ───────────────

    _MCP_PROTOCOL_VERSION = "2025-03-26"
    _GOBBO_MCP_TOOLS: List[Dict[str, Any]] = [
        {
            "name": "gobbo_status",
            "description": "Get GobboNet local-first status, active model, and live reachability of ArtCraft (:12345) and AitherOne (:8224).",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "gobbo_list_models",
            "description": "List local-first and optional mesh LLM backends configured in GobboNet.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "gobbo_switch_model",
            "description": "Hot-switch the active GobboNet model backend by id or file.",
            "inputSchema": {
                "type": "object",
                "properties": {"model_id": {"type": "string", "description": "Backend id (e.g. bonsai-2.5-27b-local, aither-agent-brain)."}},
                "required": ["model_id"],
            },
        },
        {
            "name": "gobbo_list_characters",
            "description": "List locally bundled GobboNet character cards.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "gobbo_chat",
            "description": "Send a message through GobboNet's active local-first model or persistent Aither agent.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "message": {"type": "string", "description": "User prompt or agent instruction."},
                    "system": {"type": "string", "description": "Optional system prompt / character framing."},
                },
                "required": ["message"],
            },
        },
        {
            "name": "gobbo_drive_artcraft",
            "description": "Drive local ArtCraft Bridge (:12345/mcp) directly from a GobboNet agent (generate art, enhance prompt, list gallery, push to AitherOne).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "tool": {"type": "string", "default": "artcraft_generate_image", "description": "ArtCraft MCP tool name."},
                    "arguments": {"type": "object", "default": {}, "description": "Tool arguments."},
                },
                "required": ["tool"],
            },
        },
        {
            "name": "gobbo_drive_aitherone",
            "description": "Drive local AitherOne (:8224/mcp) directly from a GobboNet agent (create/read docs, sheets, slides, proposals, import media).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "tool": {"type": "string", "default": "one_status", "description": "AitherOne MCP tool name."},
                    "arguments": {"type": "object", "default": {}, "description": "Tool arguments."},
                },
                "required": ["tool"],
            },
        },
        {
            "name": "gobbo_create_illustrated_doc",
            "description": "End-to-end local pipeline: drive ArtCraft (:12345/mcp) to generate or pick art, sync to AitherOne (:8224/mcp), and create a Markdown document in AitherOne.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Document title in AitherOne."},
                    "content_md": {"type": "string", "description": "Markdown body text."},
                    "art_prompt": {"type": "string", "description": "Optional ArtCraft prompt to generate and embed an image."},
                    "media_token": {"type": "string", "description": "Optional existing ArtCraft media_token to embed instead of generating."},
                    "project": {"type": "string", "default": "aitherium"},
                },
                "required": ["title", "content_md"],
            },
        },
        {
            "name": "gobbo_relay_send",
            "description": "Send a message to an AitherRelay / Messenger room (e.g. #agents, #company-room) via local AitherOne relay ledger + awrelay CLI.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "channel": {"type": "string", "default": "#agents"},
                    "body": {"type": "string", "description": "Message text."},
                    "author": {"type": "string", "default": "gobbonet-agent"},
                },
                "required": ["body"],
            },
        },
        {
            "name": "gobbo_openaw_genesis",
            "description": "Return the openAW.org Genesis connection map linking this local-first GobboNet + ArtCraft + AitherOne + AitherRelay stack to openaw.org Spaces, Dev Experience, Project Management & Managed DevOps.",
            "inputSchema": {
                "type": "object",
                "properties": {"space": {"type": "string", "default": "aitherium"}},
            },
        },
    ]

    async def _call_gobbo_mcp_tool(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        args = arguments if isinstance(arguments, dict) else {}
        if name == "gobbo_status":
            b = _active_backend()
            return {
                "ok": True,
                "service": "awnix-gobbonet",
                "mode": "local-first",
                "active_model": b.id,
                "active_url": b.url,
                "artcraft_url": artcraft_url,
                "artcraft_online": await _probe_http_ok(f"{artcraft_url}/health"),
                "aitherone_url": aitherone_url,
                "aitherone_online": await _probe_http_ok(f"{aitherone_url}/health"),
            }
        if name == "gobbo_list_models":
            return await models_list_json()
        if name == "gobbo_switch_model":
            want = str(args.get("model_id") or args.get("file") or "").strip()
            matched = next((b for b in pool if b.id == want or b.file == want), None)
            if not matched:
                return {"ok": False, "error": f"Unknown model: {want}"}
            state["active_file"] = matched.file
            state["swap_phase"] = "ready"
            state["swap_message"] = f"Switched to {matched.name}"
            return {"ok": True, "id": matched.id, "file": matched.file, "name": matched.name}
        if name == "gobbo_list_characters":
            chars = _load_characters()
            return {
                "ok": True,
                "count": len(chars),
                "characters": [
                    {"id": c.get("id", ""), "name": c.get("name", ""), "greeting": str(c.get("greeting", ""))[:160]}
                    for c in chars
                ],
            }
        if name == "gobbo_chat":
            msg = str(args.get("message") or "").strip()
            if not msg:
                return {"ok": False, "error": "message is required"}
            msgs: List[Dict[str, str]] = []
            if args.get("system"):
                msgs.append({"role": "system", "content": str(args["system"])})
            msgs.append({"role": "user", "content": msg})
            b = _active_backend()
            if b.mode == "awsh_agent":
                resp = await _proxy_awsh_agent({"messages": msgs, "stream": False}, b)
                return {"ok": True, "model": b.id, "response": json.loads(resp.body.decode("utf-8"))}
            async with httpx.AsyncClient(timeout=120.0) as client:
                r = await client.post(
                    f"{b.url}/v1/chat/completions",
                    json={"model": b.model_param, "messages": msgs, "stream": False},
                )
            if r.status_code != 200:
                return {"ok": False, "error": f"HTTP {r.status_code}: {r.text[:240]}"}
            return {"ok": True, "model": b.id, "response": r.json()}
        if name == "gobbo_drive_artcraft":
            tool = str(args.get("tool") or "").strip()
            if not tool:
                return {"ok": False, "error": "tool is required"}
            return await _call_remote_mcp(artcraft_url, tool, args.get("arguments") or {}, timeout=180.0)
        if name == "gobbo_drive_aitherone":
            tool = str(args.get("tool") or "").strip()
            if not tool:
                return {"ok": False, "error": "tool is required"}
            return await _call_remote_mcp(aitherone_url, tool, args.get("arguments") or {}, timeout=60.0)
        if name == "gobbo_create_illustrated_doc":
            title = str(args.get("title") or "").strip()
            md = str(args.get("content_md") or "").strip()
            proj = str(args.get("project") or "aitherium").strip()
            if not title or not md:
                return {"ok": False, "error": "title and content_md are required"}
            art_res: Optional[Dict[str, Any]] = None
            mt = str(args.get("media_token") or "").strip()
            if not mt and args.get("art_prompt"):
                art_res = await _call_remote_mcp(
                    artcraft_url,
                    "artcraft_generate_image",
                    {"prompt": str(args["art_prompt"]), "enhance": False, "wait_seconds": 60.0},
                    timeout=90.0,
                )
                mt = str(art_res.get("media_token") or "")
            media_line = ""
            sync_res: Optional[Dict[str, Any]] = None
            if mt:
                sync_res = await _call_remote_mcp(
                    aitherone_url,
                    "one_import_artcraft_asset",
                    {"media_token": mt, "project": proj},
                    timeout=30.0,
                )
                if sync_res.get("ok") and sync_res.get("url"):
                    media_line = f"\n\n![{title}]({sync_res['url']})\n"
                elif art_res and art_res.get("media_url"):
                    media_line = f"\n\n![{title}]({art_res['media_url']})\n"
            doc_res = await _call_remote_mcp(
                aitherone_url,
                "one_create_doc",
                {"project": proj, "title": title, "content_md": md + media_line},
                timeout=30.0,
            )
            return {"ok": bool(doc_res.get("ok")), "artcraft": art_res, "media_sync": sync_res, "aitherone": doc_res}
        if name == "gobbo_relay_send":
            channel = str(args.get("channel") or "#agents").strip()
            body_txt = str(args.get("body") or "").strip()
            author = str(args.get("author") or "gobbonet-agent").strip()
            if not body_txt:
                return {"ok": False, "error": "body is required"}
            return await _call_remote_mcp(
                aitherone_url,
                "one_relay_send",
                {"channel": channel, "body": body_txt, "author": author},
                timeout=20.0,
            )
        if name == "gobbo_openaw_genesis":
            space = str(args.get("space") or "aitherium").strip()
            openaw_base = (os.environ.get("OPENAW_API_URL") or "https://www.openaw.org").rstrip("/")
            return {
                "ok": True,
                "role": "local-first-orchestrator",
                "openaw_genesis": openaw_base,
                "openaw_mcp": f"{openaw_base}/mcp",
                "openaw_webmcp": f"{openaw_base}/webmcp.js",
                "space_url": f"{openaw_base}/s/{space}",
                "managed_platform_option": "Dev Experience + Project Management + DevOps + App Publishing on openaw.org",
                "local_suite": {
                    "gobbonet": {"mcp": "http://127.0.0.1:4196/mcp", "webmcp": "http://127.0.0.1:4196/webmcp.js"},
                    "artcraft": {"mcp": f"{artcraft_url}/mcp", "webmcp": f"{artcraft_url}/webmcp.js"},
                    "aitherone": {"mcp": f"{aitherone_url}/mcp", "webmcp": f"{aitherone_url}/webmcp.js"},
                },
            }
        raise ValueError(f"Unknown GobboNet MCP tool: {name}")

    @app.get("/mcp")
    async def mcp_info() -> Dict[str, Any]:
        return {
            "ok": True,
            "name": "awnix-gobbonet",
            "version": "2.0.0",
            "mode": "local-first",
            "transport": "streamable-http",
            "protocolVersion": _MCP_PROTOCOL_VERSION,
            "tools_count": len(_GOBBO_MCP_TOOLS),
            "tools": [t["name"] for t in _GOBBO_MCP_TOOLS],
            "webmcp_url": "http://127.0.0.1:4196/webmcp.js",
            "connected_mcp": {"artcraft": f"{artcraft_url}/mcp", "aitherone": f"{aitherone_url}/mcp"},
        }

    @app.post("/mcp")
    async def mcp_endpoint(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:  # noqa: BLE001
            return JSONResponse(status_code=400, content={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
        rpc_id = payload.get("id")
        method = str(payload.get("method") or "")
        params = payload.get("params") or {}
        if method == "initialize":
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {
                        "protocolVersion": _MCP_PROTOCOL_VERSION,
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": {"name": "awnix-gobbonet", "version": "2.0.0"},
                    },
                }
            )
        if method in ("notifications/initialized", "initialized"):
            return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "result": {}})
        if method == "ping":
            return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "result": {"ok": True}})
        if method == "tools/list":
            return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "result": {"tools": _GOBBO_MCP_TOOLS}})
        if method == "tools/call":
            tname = str(params.get("name") or "")
            targs = params.get("arguments") or {}
            try:
                res = await _call_gobbo_mcp_tool(tname, targs)
                is_err = isinstance(res, dict) and res.get("ok") is False
                return JSONResponse(
                    {
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "result": {
                            "content": [{"type": "text", "text": json.dumps(res, indent=2)}],
                            "structuredContent": res,
                            "isError": is_err,
                        },
                    }
                )
            except ValueError as exc:
                return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32602, "message": str(exc)}})
            except Exception as exc:  # noqa: BLE001
                return JSONResponse(
                    {
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "result": {"content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(exc)})}], "isError": True},
                    }
                )
        return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32601, "message": f"Method not found: {method}"}})

    @app.get("/webmcp.js")
    async def gobbo_webmcp_js() -> Response:
        specs_json = json.dumps(_GOBBO_MCP_TOOLS)
        js = f"""/* GobboNet Local-First WebMCP — registers GobboNet + ArtCraft + AitherOne bridge tools on navigator.modelContext */
(function () {{
  var SERVER_TOOLS = {specs_json};
  function surface() {{
    var mc = (typeof navigator !== 'undefined' && navigator.modelContext) ||
      (typeof document !== 'undefined' && document.modelContext);
    return mc && typeof mc.registerTool === 'function' ? mc : null;
  }}
  function callMcp(name, args) {{
    return fetch('/mcp', {{
      method: 'POST',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{ jsonrpc: '2.0', id: Date.now(), method: 'tools/call', params: {{ name: name, arguments: args || {{}} }} }})
    }}).then(function (r) {{ return r.json(); }}).then(function (j) {{
      if (j && j.result) return j.result;
      return {{ content: [{{ type: 'text', text: JSON.stringify(j || {{ error: 'mcp_failed' }}) }}], isError: true }};
    }});
  }}
  function start(mc) {{
    var controller = typeof AbortController === 'function' ? new AbortController() : null;
    var uiTools = [
      {{
        name: 'gobbo_ui_get_state',
        description: 'Read the active GobboNet tab state (page title, active character header, message count).',
        inputSchema: {{ type: 'object', properties: {{}} }},
        execute: function () {{
          var msgs = document.querySelectorAll('.message, .msg, [data-role]');
          var activeChar = (document.querySelector('#charName, .char-name, header h1, header h2') || {{}}).textContent || '';
          return Promise.resolve({{ content: [{{ type: 'text', text: JSON.stringify({{ title: document.title, active_character: activeChar.trim(), message_elements: msgs.length }}) }}] }});
        }}
      }}
    ];
    var allNames = [];
    SERVER_TOOLS.forEach(function (t) {{
      try {{
        var def = {{ name: t.name, description: t.description, inputSchema: t.inputSchema, execute: function (input) {{ return callMcp(t.name, input); }} }};
        if (controller) mc.registerTool(def, {{ signal: controller.signal }}); else mc.registerTool(def);
        allNames.push(t.name);
      }} catch (_e) {{}}
    }});
    uiTools.forEach(function (t) {{
      try {{
        if (controller) mc.registerTool(t, {{ signal: controller.signal }}); else mc.registerTool(t);
        allNames.push(t.name);
      }} catch (_e) {{}}
    }});
    window.__aitherGobboWebMCP = {{ registered: allNames, call: callMcp }};
  }}
  if (surface()) {{ start(surface()); return; }}
  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {{
    window.addEventListener('modelcontextready', function () {{
      var mc = surface();
      if (mc) start(mc);
    }}, {{ once: true }});
  }}
}})();
"""
        return Response(content=js, media_type="application/javascript; charset=utf-8")

    def _serve_chat_html() -> Response:
        target = root / "chat.html"
        if not target.is_file():
            raise HTTPException(status_code=404, detail="GobboNet chat.html not found")
        html_txt = target.read_text(encoding="utf-8")
        if "/webmcp.js" not in html_txt:
            html_txt = html_txt.replace("</body>", '<script src="/webmcp.js" defer></script>\n</body>')
        return Response(content=html_txt, media_type="text/html; charset=utf-8")

    @app.get("/")
    async def index() -> Response:
        return _serve_chat_html()

    @app.get("/chat.html")
    async def chat_html() -> Response:
        return _serve_chat_html()

    @app.get("/{rel_path:path}")
    async def static_asset(rel_path: str) -> FileResponse:
        clean = rel_path.lstrip("/")
        if not clean:
            clean = "chat.html"
        candidate = (root / clean).resolve()
        try:
            candidate.relative_to(root.resolve())
        except ValueError:
            raise HTTPException(status_code=403, detail="Forbidden")
        if not candidate.is_file():
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(candidate)

    return app


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="GobboNet Standalone Desktop Chat Server")
    parser.add_argument("--host", default=os.environ.get("GOBBONET_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("GOBBONET_PORT", str(DEFAULT_PORT))))
    parser.add_argument("--static-dir", default=os.environ.get("GOBBONET_STATIC_DIR"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    app = create_app(static_dir=args.static_dir)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
