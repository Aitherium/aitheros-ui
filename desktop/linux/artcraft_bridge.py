"""AitherOS ArtCraft Local AI Bridge & Eusyra Studio Integrator.

Sovereign local backend implementing the ArtCraft / Storyteller v1 HTTP API
protocol (http://127.0.0.1:12345 by default) so the forked ArtCraft desktop
studio runs 100% locally with zero paid-upgrade gates, zero cloud credits, and
direct access to the entire AitherOS multimedia AI stack:

  - Iris + Embedded MediaForge (225+ curated/local ops, prompt enhancement, critique)
  - AitherCanvas (canvas_compat img2img, inpaint, outpaint, remove_bg, relight, doc_*)
  - ComfyUI (RTX 5090 on-demand via MicroScheduler GPU lease, or local ComfyUI)
  - Eusyra Studio (:8765) bidirectional asset, character, and shot sync
  - AitherVoice / Chatterbox-Turbo (:8768) & Eusyra Sound (:4195) audio/TTS
  - DarkMatter Engine (:8220) 3D scene/world integration

Python 3.10+ compatible. Start with:
    python -m services.studio.artcraft_bridge --host 127.0.0.1 --port 12345
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import datetime
import hashlib
import io
import json
import logging
import mimetypes
import os
import secrets
import shutil
import sqlite3
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response

logger = logging.getLogger("aither.artcraft_bridge")

CROCKFORD_LOWER = "0123456789abcdefghjkmnpqrstvwxyz"

DEFAULT_BRIDGE_PORT = 12345
DEFAULT_USER_TOKEN = "user_000000000000000000000000aither01"
DEFAULT_SUB_TOKEN = "subscription_00000000000000000aither01"
EUSYRA_VIRTUAL_FOLDER_TOKEN = "folder_0000000000000000000000eusyra01"

ALL_FEATURE_FLAGS = [
    "explore_media",
    "studio",
    "upload_3d",
    "video_style_transfer",
    "sd_wl",
    "hh",
    "api_key",
    "minimax",
    "minimax_p",
]

ASPECT_DIMENSIONS: Dict[str, Tuple[int, int]] = {
    "auto": (1024, 1024),
    "square": (1024, 1024),
    "square_hd": (1536, 1536),
    "wide_three_by_two": (1248, 832),
    "wide_four_by_three": (1152, 864),
    "wide_five_by_four": (1280, 1024),
    "wide_sixteen_by_nine": (1344, 768),
    "wide_twenty_one_by_nine": (1536, 640),
    "tall_two_by_three": (832, 1248),
    "tall_three_by_four": (864, 1152),
    "tall_four_by_five": (1024, 1280),
    "tall_nine_by_sixteen": (768, 1344),
    "tall_nine_by_twenty_one": (640, 1536),
    "wide": (1344, 768),
    "tall": (768, 1344),
    "auto_2k": (1536, 1536),
    "auto_3k": (2048, 2048),
    "auto_4k": (2048, 2048),
}

# Image models presented in ArtCraft's native CommonImageModel enum,
# each mapped to a local AitherOS / Iris / MediaForge / ComfyUI workflow.
LOCAL_IMAGE_MODELS: List[Dict[str, Any]] = [
    {
        "model": "flux_1_dev",
        "model_creator": "black_forest_labs",
        "full_name": "Aither Flux Local (Iris + ComfyUI)",
        "extra_info_short": "Local GPU · High-fidelity image & scene render",
        "extra_info": "Routed to local AitherOS MediaForge / Iris / ComfyUI (zero cloud credits).",
        "local_op": "txt2img",
        "local_style": "cinematic",
    },
    {
        "model": "flux_1_schnell",
        "model_creator": "black_forest_labs",
        "full_name": "Aither Fast Draft (Iris Local)",
        "extra_info_short": "Local GPU · Fast concept & blocking iterations",
        "extra_info": "Fast local draft generation via Iris / MediaForge.",
        "local_op": "txt2img",
        "local_style": "fast",
    },
    {
        "model": "flux_pro_1p1",
        "model_creator": "black_forest_labs",
        "full_name": "AitherCanvas Studio Pro (Local)",
        "extra_info_short": "Local GPU · Photoreal & 2D/3D composite render",
        "extra_info": "Photoreal image & reference compositing through AitherCanvas / MediaForge.",
        "local_op": "txt2img",
        "local_style": "photoreal",
    },
    {
        "model": "gpt_image_1p5",
        "model_creator": "open_ai",
        "full_name": "Aither Instruct Edit (Iris Canvas)",
        "extra_info_short": "Local GPU · Instruction-based editing & reference blend",
        "extra_info": "Instruction-guided editing & restyling via local MediaForge edit_instruct.",
        "local_op": "edit_instruct",
        "local_style": "edit",
    },
    {
        "model": "qwen_edit_2511_angles",
        "model_creator": "alibaba",
        "full_name": "Aither Camera Angle & Relight (Local)",
        "extra_info_short": "Local GPU · Camera angle, relighting & re-shoot",
        "extra_info": "Camera angle & lighting control via local Iris / iclight_relight + edit_instruct.",
        "local_op": "edit_instruct",
        "local_style": "angle",
    },
    {
        "model": "flux_2_lora_angles",
        "model_creator": "black_forest_labs",
        "full_name": "Aither LoRA Angle & Pose (Local)",
        "extra_info_short": "Local GPU · Character pose & multi-angle re-shoot",
        "extra_info": "Pose-guided & LoRA angle render via local Iris / MediaForge.",
        "local_op": "edit_instruct",
        "local_style": "angle",
    },
    {
        "model": "seedream_4p5",
        "model_creator": "bytedance",
        "full_name": "Aither Character & Illustration (Local)",
        "extra_info_short": "Local GPU · Stylized art & character consistency",
        "extra_info": "Stylized & character-consistent local generation via MediaForge.",
        "local_op": "txt2img",
        "local_style": "illustration",
    },
    {
        "model": "nano_banana_pro",
        "model_creator": "google",
        "full_name": "Aither Design & Multi-Ref (Local)",
        "extra_info_short": "Local GPU · Design plates & multi-reference compositing",
        "extra_info": "Multi-reference plate synthesis through local Iris / MediaForge.",
        "local_op": "txt2img",
        "local_style": "design",
    },
]

LOCAL_VIDEO_MODELS: List[Dict[str, Any]] = [
    {
        "model": "wan_3p0",
        "model_creator": "alibaba",
        "full_name": "Aither Wan 2.2 Cinema (Eusyra + ComfyUI)",
        "extra_info_short": "Local GPU · Cinema I2V / T2V synced to Eusyra Studio",
        "extra_info": "Local Wan 2.2 video generation via Eusyra Studio / MediaForge / RTX 5090 ComfyUI.",
        "local_op": "animate",
    },
    {
        "model": "flux_3",
        "model_creator": "black_forest_labs",
        "full_name": "Aither LTX Direct Clip (Eusyra Studio)",
        "extra_info_short": "Local GPU · Fast keyframe & first/last-frame video",
        "extra_info": "Fast local LTX-2.3 / FLF2V clip generation via MediaForge & Eusyra Studio.",
        "local_op": "direct_clip",
    },
    {
        "model": "seedance_2p0",
        "model_creator": "bytedance",
        "full_name": "Aither Animate & FLF2V (MediaForge Local)",
        "extra_info_short": "Local GPU · Start/End frame & motion transfer",
        "extra_info": "First-last-frame & motion-guided video via local MediaForge.",
        "local_op": "flf2v",
    },
    {
        "model": "kling_2p6_pro",
        "model_creator": "kling",
        "full_name": "Aither Studio Shot (Eusyra Director)",
        "extra_info_short": "Local GPU · Shot-directed camera motion & grade",
        "extra_info": "Directed camera motion video routed through Eusyra Studio & MediaForge.",
        "local_op": "animate",
    },
    {
        "model": "veo_3p1",
        "model_creator": "google",
        "full_name": "Aither Audio-Visual Clip (Iris + Eusyra)",
        "extra_info_short": "Local GPU · Video + local soundtrack synthesis",
        "extra_info": "Local video + soundtrack via MediaForge & Eusyra Sound.",
        "local_op": "direct_clip",
    },
]

LOCAL_AUDIO_MODELS: List[Dict[str, Any]] = [
    {
        "model": "suno_music",
        "model_creator": "suno",
        "full_name": "Aither Song Studio (Eusyra Sound + MediaForge)",
        "extra_info_short": "Local AI · Full music tracks & cinematic beds",
        "local_op": "song_compose",
    },
    {
        "model": "suno_sounds",
        "model_creator": "suno",
        "full_name": "Aither SFX & Loops (Local Audio)",
        "extra_info_short": "Local AI · Loopable soundscapes & foley SFX",
        "local_op": "audio_generate",
    },
    {
        "model": "seed_audio_1p0",
        "model_creator": "bytedance",
        "full_name": "AitherVoice Chatterbox-Turbo (Local TTS/Audio)",
        "extra_info_short": "Local GPU · Voice synthesis & character dialogue",
        "local_op": "tts",
    },
]

LOCAL_MESH_MODELS: List[Dict[str, Any]] = [
    {
        "model": "hunyuan_3d_2p1",
        "model_creator": "tencent",
        "full_name": "Aither Hunyuan3D 2.1 (Local ComfyUI-3D)",
        "extra_info_short": "Local GPU · Image-to-3D GLB mesh with PBR textures",
        "local_op": "image_to_3d",
    },
    {
        "model": "hunyuan_3d_2p0",
        "model_creator": "tencent",
        "full_name": "Aither 3D Prop Generator (Local)",
        "extra_info_short": "Local GPU · Rapid 3D asset blocking",
        "local_op": "image_to_3d",
    },
]

LOCAL_SPLAT_MODELS: List[Dict[str, Any]] = [
    {
        "model": "marble_1p0",
        "model_creator": "artcraft",
        "full_name": "Aither World & DarkMatter Stage (Local)",
        "extra_info_short": "Local GPU · 3D location & parallax world scene",
        "local_op": "parallax_bg",
    },
    {
        "model": "triposplat",
        "model_creator": "artcraft",
        "full_name": "Aither Location Plate (Local)",
        "extra_info_short": "Local GPU · Multi-shot consistent location world",
        "local_op": "parallax_bg",
    },
]


def _crockford_token(prefix: str, length: int = 32) -> str:
    body = "".join(secrets.choice(CROCKFORD_LOWER) for _ in range(length))
    return f"{prefix}{body}"


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def _read_key_file(path: Path) -> str:
    try:
        val = path.read_text(encoding="utf-8").strip()
        return val if len(val) >= 12 else ""
    except OSError:
        return ""


class BridgeConfig:
    """Resolved local AitherOS endpoints for the ArtCraft bridge."""

    def __init__(self) -> None:
        self.host = os.environ.get("AITHER_ARTCRAFT_HOST", "127.0.0.1")
        self.port = int(os.environ.get("AITHER_ARTCRAFT_PORT", str(DEFAULT_BRIDGE_PORT)))
        self.public_base = (
            os.environ.get("AITHER_ARTCRAFT_PUBLIC_BASE")
            or f"http://localhost:{self.port}"
        ).rstrip("/")

        default_data = Path.home() / ".aither" / "artcraft-bridge"
        self.data_dir = Path(os.environ.get("AITHER_ARTCRAFT_DATA_DIR") or str(default_data))
        self.media_dir = self.data_dir / "media"
        self.db_path = self.data_dir / "bridge.db"

        # Local multimedia backends (ordered: preferred local + optional configured mesh GPU host)
        # Standalone aitheros-mediaforge (:8200) is retired and embedded in aitheros-iris (:8786).
        _mesh_gpu = ""
        try:
            from awnix_mesh_config import get_gpu_host
            _mesh_gpu = get_gpu_host()
        except Exception:
            _mesh_gpu = os.environ.get("AWNIX_5090_HOST", "").strip()
        self.iris_url = (
            os.environ.get("AITHER_IRIS_URL")
            or (f"https://{_mesh_gpu}:8786" if _mesh_gpu else "http://127.0.0.1:8786")
        ).rstrip("/")
        self.mediaforge_url = (
            os.environ.get("AITHER_MEDIAFORGE_URL") or self.iris_url
        ).rstrip("/")
        self.eusyra_url = (
            os.environ.get("AITHER_EUSYRA_URL") or "http://127.0.0.1:8765"
        ).rstrip("/")
        self.eusyra_sound_url = (
            os.environ.get("AITHER_EUSYRA_SOUND_URL") or "http://127.0.0.1:4195"
        ).rstrip("/")
        self.comfyui_url = (
            os.environ.get("AITHER_COMFYUI_URL")
            or (f"https://{_mesh_gpu}:8188" if _mesh_gpu else "http://127.0.0.1:8188")
        ).rstrip("/")
        self.gpu_lease_url = (
            os.environ.get("AITHER_GPU_LEASE_URL")
            or (f"https://{_mesh_gpu}:8150/gpu/lease" if _mesh_gpu else "http://127.0.0.1:8150/gpu/lease")
        ).rstrip("/")
        self.voice_url = (
            os.environ.get("AITHER_VOICE_URL") or "http://127.0.0.1:8768"
        ).rstrip("/")
        self.darkmatter_url = (
            os.environ.get("AITHER_DARKMATTER_URL") or "http://127.0.0.1:8220"
        ).rstrip("/")
        self.llm_url = (
            os.environ.get("AITHER_LOCAL_LLM_URL") or "http://127.0.0.1:10000"
        ).rstrip("/")
        self.aitherone_url = (
            os.environ.get("AITHER_AITHERONE_URL") or "http://127.0.0.1:8224"
        ).rstrip("/")
        self.iris_studio_url = (
            os.environ.get("AITHER_IRIS_STUDIO_URL") or "http://127.0.0.1:9446/studio"
        ).rstrip("/")

        self.internal_key = (
            os.environ.get("AITHER_INTERNAL_SECRET")
            or os.environ.get("AITHER_MASTER_KEY")
            or _read_key_file(Path.home() / ".aither" / "internal_key.txt")
        )
        self.ca_bundle = self._resolve_ca_bundle()
        self.sync_eusyra = os.environ.get("AITHER_ARTCRAFT_SYNC_EUSYRA", "1").strip() not in {
            "0",
            "false",
            "no",
        }

    @staticmethod
    def _resolve_ca_bundle() -> Any:
        explicit = os.environ.get("AITHER_CA_BUNDLE", "").strip()
        if explicit and Path(explicit).is_file():
            return explicit
        for candidate in (
            Path("/etc/aither/tls/ca-bundle-with-fleet.pem"),
            Path("/etc/aither/tls/ca.crt"),
            Path.home() / ".aither" / "tls" / "ca-bundle-with-fleet.pem",
            Path.home() / ".aither" / "tls" / "fleet-ca.pem",
            Path.home() / ".aither" / "tls" / "chain.pem",
            Path.home() / ".aither" / "tls" / "fullchain.pem",
            Path("/var/mnt/c/AitherOS-Data/Library/Data/tls/combined-ca-bundle.pem"),
        ):
            if candidate.is_file():
                return str(candidate)
        return True

    def internal_headers(self) -> Dict[str, str]:
        hdrs: Dict[str, str] = {"X-Caller-Type": "platform"}
        if self.internal_key:
            hdrs["X-Internal-Key"] = self.internal_key
        return hdrs

    def verify_for(self, url: str) -> Any:
        if url.startswith("http://"):
            return True
        if isinstance(self.ca_bundle, str) and Path(self.ca_bundle).is_file():
            return self.ca_bundle
        return False  # Only if no fleet CA is installed on an unmanaged box


_SCHEMA = """
CREATE TABLE IF NOT EXISTS media_files (
    token TEXT PRIMARY KEY,
    media_type TEXT NOT NULL,
    media_class TEXT NOT NULL,
    filename TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    title TEXT,
    prompt_token TEXT,
    prompt_text TEXT,
    batch_token TEXT,
    model_name TEXT,
    project_type TEXT,
    origin_category TEXT NOT NULL DEFAULT 'aither_local',
    is_user_upload INTEGER NOT NULL DEFAULT 0,
    is_intermediate INTEGER NOT NULL DEFAULT 0,
    visibility TEXT NOT NULL DEFAULT 'private',
    eusyra_media_id TEXT,
    mf_media_id INTEGER,
    duration_millis INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    job_token TEXT PRIMARY KEY,
    inference_category TEXT NOT NULL,
    model_type TEXT,
    model_title TEXT,
    prompt_token TEXT,
    prompt_text TEXT,
    status TEXT NOT NULL,
    progress INTEGER NOT NULL DEFAULT 0,
    extra_status TEXT,
    failure_message TEXT,
    result_media_token TEXT,
    batch_token TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS prompts (
    token TEXT PRIMARY KEY,
    prompt_text TEXT NOT NULL,
    negative_prompt TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS folders (
    token TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    color_code TEXT NOT NULL DEFAULT '#A855F7',
    starred INTEGER NOT NULL DEFAULT 0,
    cover_media_token TEXT,
    parent_token TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS folder_media (
    folder_token TEXT NOT NULL,
    media_token TEXT NOT NULL,
    added_at TEXT NOT NULL,
    PRIMARY KEY (folder_token, media_token)
);

CREATE TABLE IF NOT EXISTS characters (
    token TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    image_media_token TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT 'aither_local',
    eusyra_character_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


class BridgeStore:
    """Thread-safe SQLite store for local ArtCraft media, jobs, folders, characters, projects."""

    def __init__(self, config: BridgeConfig) -> None:
        self.config = config
        self._lock = threading.Lock()
        self.config.data_dir.mkdir(parents=True, exist_ok=True)
        self.config.media_dir.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.config.db_path) as conn:
            conn.executescript(_SCHEMA)
        self._ensure_default_folders()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.config.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_default_folders(self) -> None:
        now = _now_iso()
        with self._conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO folders(token, name, color_code, starred, created_at, updated_at) "
                "VALUES (?, ?, ?, 1, ?, ?)",
                (EUSYRA_VIRTUAL_FOLDER_TOKEN, "Eusyra Studio", "#F59E0B", now, now),
            )

    def save_media_bytes(
        self,
        data: bytes,
        *,
        filename: str,
        media_type: str,
        media_class: str,
        mime_type: Optional[str] = None,
        title: Optional[str] = None,
        prompt_token: Optional[str] = None,
        prompt_text: Optional[str] = None,
        batch_token: Optional[str] = None,
        model_name: Optional[str] = None,
        project_type: Optional[str] = None,
        is_user_upload: bool = False,
        is_intermediate: bool = False,
        eusyra_media_id: Optional[str] = None,
        mf_media_id: Optional[int] = None,
        token: Optional[str] = None,
        duration_millis: Optional[int] = None,
    ) -> Dict[str, Any]:
        tok = token or _crockford_token("m_")
        safe_name = Path(filename or f"{tok}.bin").name.replace(" ", "_")
        target_dir = self.config.media_dir / tok
        target_dir.mkdir(parents=True, exist_ok=True)
        file_path = target_dir / safe_name
        file_path.write_bytes(data)
        rel_path = f"/media/{tok}/{safe_name}"
        guessed = mime_type or mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
        now = _now_iso()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO media_files (
                    token, media_type, media_class, filename, rel_path, mime_type,
                    title, prompt_token, prompt_text, batch_token, model_name, project_type,
                    is_user_upload, is_intermediate, eusyra_media_id, mf_media_id,
                    duration_millis, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(token) DO UPDATE SET
                    filename=excluded.filename,
                    rel_path=excluded.rel_path,
                    mime_type=excluded.mime_type,
                    title=COALESCE(excluded.title, title),
                    eusyra_media_id=COALESCE(excluded.eusyra_media_id, eusyra_media_id),
                    mf_media_id=COALESCE(excluded.mf_media_id, mf_media_id),
                    updated_at=excluded.updated_at
                """,
                (
                    tok,
                    media_type,
                    media_class,
                    safe_name,
                    rel_path,
                    guessed,
                    title,
                    prompt_token,
                    prompt_text,
                    batch_token or _crockford_token("batch_g_"),
                    model_name,
                    project_type,
                    1 if is_user_upload else 0,
                    1 if is_intermediate else 0,
                    eusyra_media_id,
                    mf_media_id,
                    duration_millis,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM media_files WHERE token=?", (tok,)).fetchone()
        return dict(row)

    def get_media(self, token: str) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM media_files WHERE token=?", (token,)).fetchone()
        return dict(row) if row else None

    def media_disk_path(self, token: str) -> Optional[Path]:
        rec = self.get_media(token)
        if not rec:
            return None
        p = self.config.media_dir / token / rec["filename"]
        return p if p.is_file() else None

    def list_media(
        self,
        *,
        media_classes: Optional[List[str]] = None,
        media_types: Optional[List[str]] = None,
        project_type: Optional[str] = None,
        search: Optional[str] = None,
        include_intermediate: bool = False,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        clauses = ["1=1"]
        params: List[Any] = []
        if not include_intermediate:
            clauses.append("is_intermediate=0")
        if media_classes:
            marks = ",".join("?" for _ in media_classes)
            clauses.append(f"media_class IN ({marks})")
            params.extend(media_classes)
        if media_types:
            marks = ",".join("?" for _ in media_types)
            clauses.append(f"media_type IN ({marks})")
            params.extend(media_types)
        if project_type:
            clauses.append("project_type=?")
            params.append(project_type)
        if search:
            clauses.append("(COALESCE(title,'') LIKE ? OR COALESCE(prompt_text,'') LIKE ?)")
            like = f"%{search}%"
            params.extend([like, like])
        sql = f"SELECT * FROM media_files WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def delete_media(self, token: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM media_files WHERE token=?", (token,))
            conn.execute("DELETE FROM folder_media WHERE media_token=?", (token,))
        d = self.config.media_dir / token
        if d.is_dir():
            shutil.rmtree(d, ignore_errors=True)
        return cur.rowcount > 0

    def update_media_fields(self, token: str, **fields: Any) -> Optional[Dict[str, Any]]:
        allowed = {"title", "visibility", "eusyra_media_id", "mf_media_id"}
        sets = []
        vals: List[Any] = []
        for k, v in fields.items():
            if k in allowed:
                sets.append(f"{k}=?")
                vals.append(v)
        if not sets:
            return self.get_media(token)
        sets.append("updated_at=?")
        vals.append(_now_iso())
        vals.append(token)
        with self._conn() as conn:
            conn.execute(f"UPDATE media_files SET {', '.join(sets)} WHERE token=?", vals)
            row = conn.execute("SELECT * FROM media_files WHERE token=?", (token,)).fetchone()
        return dict(row) if row else None

    def create_prompt(self, text: str, negative: Optional[str] = None) -> Dict[str, Any]:
        tok = _crockford_token("prompt_")
        now = _now_iso()
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO prompts(token, prompt_text, negative_prompt, created_at) VALUES (?,?,?,?)",
                (tok, text, negative, now),
            )
        return {"token": tok, "prompt_text": text, "negative_prompt": negative, "created_at": now}

    def get_prompts(self, tokens: List[str]) -> List[Dict[str, Any]]:
        if not tokens:
            return []
        marks = ",".join("?" for _ in tokens)
        with self._conn() as conn:
            rows = conn.execute(f"SELECT * FROM prompts WHERE token IN ({marks})", tokens).fetchall()
        return [dict(r) for r in rows]

    def create_job(
        self,
        *,
        inference_category: str,
        model_type: str,
        model_title: str,
        prompt_text: str = "",
        prompt_token: Optional[str] = None,
        batch_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        tok = _crockford_token("jinf_")
        btok = batch_token or _crockford_token("batch_g_")
        if not prompt_token and prompt_text:
            prompt_token = self.create_prompt(prompt_text)["token"]
        now = _now_iso()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO jobs (
                    job_token, inference_category, model_type, model_title,
                    prompt_token, prompt_text, status, progress, extra_status,
                    batch_token, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    tok,
                    inference_category,
                    model_type,
                    model_title,
                    prompt_token,
                    prompt_text,
                    "pending",
                    5,
                    "Queued on local AitherOS AI engine",
                    btok,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM jobs WHERE job_token=?", (tok,)).fetchone()
        return dict(row)

    def update_job(
        self,
        job_token: str,
        *,
        status: Optional[str] = None,
        progress: Optional[int] = None,
        extra_status: Optional[str] = None,
        failure_message: Optional[str] = None,
        result_media_token: Optional[str] = None,
        completed: bool = False,
    ) -> Optional[Dict[str, Any]]:
        sets = ["updated_at=?"]
        vals: List[Any] = [_now_iso()]
        if status is not None:
            sets.append("status=?")
            vals.append(status)
        if progress is not None:
            sets.append("progress=?")
            vals.append(int(max(0, min(100, progress))))
        if extra_status is not None:
            sets.append("extra_status=?")
            vals.append(extra_status)
        if failure_message is not None:
            sets.append("failure_message=?")
            vals.append(failure_message)
        if result_media_token is not None:
            sets.append("result_media_token=?")
            vals.append(result_media_token)
        if completed:
            sets.append("completed_at=?")
            vals.append(_now_iso())
        vals.append(job_token)
        with self._conn() as conn:
            conn.execute(f"UPDATE jobs SET {', '.join(sets)} WHERE job_token=?", vals)
            row = conn.execute("SELECT * FROM jobs WHERE job_token=?", (job_token,)).fetchone()
        return dict(row) if row else None

    def get_job(self, job_token: str) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_token=?", (job_token,)).fetchone()
        return dict(row) if row else None

    def list_jobs(
        self,
        *,
        include_states: Optional[List[str]] = None,
        exclude_states: Optional[List[str]] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        clauses = ["1=1"]
        params: List[Any] = []
        if include_states:
            marks = ",".join("?" for _ in include_states)
            clauses.append(f"status IN ({marks})")
            params.extend(include_states)
        if exclude_states:
            marks = ",".join("?" for _ in exclude_states)
            clauses.append(f"status NOT IN ({marks})")
            params.extend(exclude_states)
        sql = f"SELECT * FROM jobs WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def delete_job(self, job_token: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM jobs WHERE job_token=?", (job_token,))
        return cur.rowcount > 0

    def add_media_to_folder(self, folder_token: str, media_token: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO folder_media(folder_token, media_token, added_at) VALUES (?,?,?)",
                (folder_token, media_token, _now_iso()),
            )


def _user_details_light() -> Dict[str, Any]:
    return {
        "user_token": DEFAULT_USER_TOKEN,
        "username": "aither",
        "display_name": "Aither Local Studio",
        "gravatar_hash": hashlib.md5(b"aither@aitherium.local").hexdigest(),
        "default_avatar": {"image_index": 0, "color_index": 2},
    }


def _session_user_info() -> Dict[str, Any]:
    core = _user_details_light()
    return {
        "core_info": core,
        "user_token": core["user_token"],
        "username": core["username"],
        "display_name": core["display_name"],
        "email_gravatar_hash": core["gravatar_hash"],
        "onboarding": {
            "email_not_set": False,
            "email_not_confirmed": False,
            "password_not_set": False,
            "username_not_customized": False,
        },
        "can_access_studio": True,
        "maybe_feature_flags": ALL_FEATURE_FLAGS,
        "fakeyou_plan": "pro",
        "storyteller_stream_plan": "pro",
        "can_use_tts": True,
        "can_use_w2l": True,
        "can_delete_own_tts_results": True,
        "can_delete_own_w2l_results": True,
        "can_delete_own_account": False,
        "can_upload_tts_models": True,
        "can_upload_w2l_templates": True,
        "can_delete_own_tts_models": True,
        "can_delete_own_w2l_templates": True,
        "can_approve_w2l_templates": True,
        "can_edit_other_users_profiles": False,
        "can_edit_other_users_tts_models": False,
        "can_edit_other_users_w2l_templates": False,
        "can_delete_other_users_tts_models": False,
        "can_delete_other_users_tts_results": False,
        "can_delete_other_users_w2l_templates": False,
        "can_delete_other_users_w2l_results": False,
        "can_ban_users": False,
        "can_delete_users": False,
    }


def _media_links(config: BridgeConfig, rec: Dict[str, Any]) -> Dict[str, Any]:
    url = f"{config.public_base}{rec['rel_path']}"
    links: Dict[str, Any] = {
        "cdn_url": url,
        "maybe_thumbnail_template": url if rec["media_class"] == "image" else None,
        "thumbnail_template": url,
        "maybe_video_previews": None,
    }
    return links


def _serialize_media_file(config: BridgeConfig, rec: Dict[str, Any]) -> Dict[str, Any]:
    url = f"{config.public_base}{rec['rel_path']}"
    links = _media_links(config, rec)
    out: Dict[str, Any] = {
        "token": rec["token"],
        "media_type": rec["media_type"],
        "media_class": rec["media_class"],
        "maybe_engine_category": None,
        "maybe_animation_type": None,
        "maybe_engine_extension": None,
        "maybe_batch_token": rec.get("batch_token"),
        "maybe_scene_source_media_file_token": None,
        "maybe_original_filename": rec["filename"],
        "maybe_creator_user": _user_details_light(),
        "maybe_prompt_token": rec.get("prompt_token"),
        "origin": {
            "origin_category": rec.get("origin_category", "aither_local"),
            "product_category": "artcraft",
            "maybe_model": {"title": rec.get("model_name") or "Aither Local AI"},
        },
        "origin_category": rec.get("origin_category", "aither_local"),
        "origin_product_category": "artcraft",
        "maybe_origin_model_type": rec.get("model_name"),
        "maybe_origin_model_token": None,
        "maybe_duration_millis": rec.get("duration_millis"),
        "maybe_style_name": None,
        "public_bucket_path": rec["rel_path"],
        "public_bucket_url": url,
        "media_links": links,
        "cover_image": {
            "maybe_cover_image_public_bucket_path": rec["rel_path"]
            if rec["media_class"] == "image"
            else None,
            "default_cover": {"image_index": 0, "color_index": 1},
        },
        "creator_set_visibility": rec.get("visibility", "private"),
        "is_user_upload": bool(rec.get("is_user_upload")),
        "is_intermediate_system_file": bool(rec.get("is_intermediate")),
        "maybe_title": rec.get("title") or rec.get("prompt_text") or rec["filename"],
        "maybe_text_transcript": rec.get("prompt_text"),
        "stats": {"positive_rating_count": 0, "bookmark_count": 0},
        "maybe_model_weight_info": None,
        "created_at": rec["created_at"],
        "updated_at": rec["updated_at"],
    }
    if rec.get("project_type"):
        out["project_type"] = rec["project_type"]
    return out


def _serialize_job(config: BridgeConfig, store: BridgeStore, job: Dict[str, Any]) -> Dict[str, Any]:
    maybe_result = None
    if job.get("result_media_token"):
        media = store.get_media(job["result_media_token"])
        if media:
            maybe_result = {
                "entity_type": media["media_class"],
                "entity_token": media["token"],
                "maybe_batch_token": job.get("batch_token"),
                "maybe_public_bucket_media_path": media["rel_path"],
                "media_links": _media_links(config, media),
                "maybe_successfully_completed_at": job.get("completed_at") or job["updated_at"],
            }
    return {
        "job_token": job["job_token"],
        "request": {
            "inference_category": job["inference_category"],
            "maybe_prompt_token": job.get("prompt_token"),
            "maybe_model_type": job.get("model_type"),
            "maybe_model_token": job.get("model_type"),
            "maybe_model_title": job.get("model_title") or "Aither Local AI",
            "maybe_raw_inference_text": job.get("prompt_text") or "",
            "maybe_style_name": None,
            "maybe_live_portrait_details": None,
            "maybe_lipsync_details": None,
        },
        "status": {
            "status": job["status"],
            "maybe_extra_status_description": job.get("extra_status"),
            "maybe_assigned_worker": "aither-local-gpu",
            "maybe_assigned_cluster": "aitheros-mesh",
            "maybe_first_started_at": job["created_at"],
            "maybe_current_execution_duration_seconds": 1,
            "attempt_count": 1,
            "requires_keepalive": False,
            "maybe_failure_category": None,
            "maybe_failure_category_updated": None,
            "maybe_failure_message": job.get("failure_message"),
            "progress_percentage": int(job.get("progress") or 0),
        },
        "maybe_result": maybe_result,
        "created_at": job["created_at"],
        "updated_at": job["updated_at"],
    }


def _zero_cost_response() -> Dict[str, Any]:
    return {
        "success": True,
        "cost_in_credits": 0,
        "cost_in_usd_cents": 0,
        "is_free": True,
        "is_unlimited": True,
        "is_rate_limited": False,
        "has_watermark": False,
        "failures_are_refunded": True,
    }


class LocalAIRouter:
    """Routes ArtCraft generation tasks to Iris, MediaForge, Eusyra Studio, AitherCanvas,
    ComfyUI, AitherVoice, Eusyra Sound, and DarkMatter."""

    def __init__(self, config: BridgeConfig, store: BridgeStore) -> None:
        self.config = config
        self.store = store

    def _mf_candidates(self) -> List[str]:
        """Ordered MediaForge/Iris engines: local Onyx Zero MediaForge first if reachable,
        plus local/mesh GPU Iris embedded MediaForge."""
        seen = []
        for url in (self.config.iris_url, self.config.mediaforge_url):
            if url and url not in seen:
                seen.append(url)
        return seen

    async def probe_backends(self) -> Dict[str, Any]:
        checks = {
            "iris": f"{self.config.iris_url}/health",
            "mediaforge": f"{self.config.mediaforge_url}/health",
            "eusyra_studio": f"{self.config.eusyra_url}/api/health",
            "eusyra_sound": f"{self.config.eusyra_sound_url}/health",
            "aitherone": f"{self.config.aitherone_url}/api/health",
            "comfyui": f"{self.config.comfyui_url}/system_stats",
            "voice_cloner": f"{self.config.voice_url}/health",
            "darkmatter": f"{self.config.darkmatter_url}/health",
            "local_llm": f"{self.config.llm_url}/v1/models",
        }
        results: Dict[str, Any] = {}

        async def _probe(name: str, url: str) -> None:
            t0 = time.monotonic()
            try:
                async with httpx.AsyncClient(
                    timeout=2.5,
                    verify=self.config.verify_for(url),
                    headers=self.config.internal_headers(),
                ) as client:
                    r = await client.get(url)
                results[name] = {
                    "online": r.status_code < 500,
                    "status": r.status_code,
                    "url": url,
                    "latency_ms": int((time.monotonic() - t0) * 1000),
                }
            except Exception as exc:  # noqa: BLE001
                results[name] = {
                    "online": False,
                    "url": url,
                    "error": str(exc)[:140],
                    "latency_ms": int((time.monotonic() - t0) * 1000),
                }

        await asyncio.gather(*[_probe(k, v) for k, v in checks.items()])
        return results

    async def _pick_mediaforge_base(self) -> Optional[str]:
        """Pick the fastest live MediaForge / Iris engine (preferring RTX 5090 Iris when reachable)."""
        for base in self._mf_candidates():
            try:
                async with httpx.AsyncClient(
                    timeout=2.5,
                    verify=self.config.verify_for(base),
                    headers=self.config.internal_headers(),
                ) as client:
                    r = await client.get(f"{base}/ops")
                if r.status_code == 200 and isinstance(r.json().get("ops"), list):
                    return base
            except Exception:  # noqa: BLE001
                continue
        return None

    async def _upload_to_mediaforge(self, base: str, media_token: str) -> Optional[int]:
        disk = self.store.media_disk_path(media_token)
        rec = self.store.get_media(media_token)
        if not disk or not rec:
            return None
        try:
            async with httpx.AsyncClient(
                timeout=30.0,
                verify=self.config.verify_for(base),
                headers=self.config.internal_headers(),
            ) as client:
                with disk.open("rb") as fh:
                    files = {"file": (rec["filename"], fh, rec["mime_type"])}
                    r = await client.post(f"{base}/api/upload", files=files)
                if r.status_code == 200:
                    data = r.json()
                    mid = data.get("id") or data.get("media_id") or (data.get("item") or {}).get("id")
                    if mid is not None:
                        self.store.update_media_fields(media_token, mf_media_id=int(mid))
                        return int(mid)
        except Exception as exc:  # noqa: BLE001
            logger.warning("mediaforge upload failed for %s: %s", media_token, exc)
        return None

    async def _download_mediaforge_output(self, base: str, result: Dict[str, Any]) -> Optional[Tuple[bytes, str, str]]:
        """Extract output bytes + filename + mime from a MediaForge/Iris op response."""
        candidates: List[str] = []
        for key in ("images", "assets", "videos", "audio", "outputs", "files", "meshes"):
            val = result.get(key)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, str):
                        candidates.append(item)
                    elif isinstance(item, dict):
                        for ukey in ("url", "path", "local_path"):
                            uval = item.get(ukey)
                            if isinstance(uval, str) and uval:
                                candidates.append(uval if uval.startswith(("/", "http://", "https://", "data:")) else f"/media/{uval}")
        for key in ("image", "video", "audio_url", "mesh_url", "glb_url", "output", "url", "path"):
            val = result.get(key)
            if isinstance(val, str) and val:
                candidates.append(val)
        node_outputs = result.get("node_outputs")
        if isinstance(node_outputs, dict):
            for nv in node_outputs.values():
                if isinstance(nv, dict):
                    for key in ("images", "videos", "audio", "files"):
                        arr = nv.get(key)
                        if isinstance(arr, list):
                            for item in arr:
                                if isinstance(item, str):
                                    candidates.append(item)

        async with httpx.AsyncClient(
            timeout=60.0,
            verify=self.config.verify_for(base),
            headers=self.config.internal_headers(),
        ) as client:
            # Resolve head_ids via /api/media/{mid} when no direct URLs are present
            head_ids = result.get("head_ids")
            if not candidates and isinstance(head_ids, list):
                for mid in head_ids:
                    try:
                        mr = await client.get(f"{base}/api/media/{mid}")
                        if mr.status_code == 200:
                            mdata = mr.json()
                            lp = mdata.get("local_path") or mdata.get("file_url")
                            if isinstance(lp, str) and lp:
                                candidates.append(lp if lp.startswith(("/", "http://", "https://")) else f"/media/{lp}")
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("resolve head_id %s failed: %s", mid, exc)

            for cand in candidates:
                if cand.startswith("data:"):
                    try:
                        hdr, b64 = cand.split(",", 1)
                        mime = hdr.split(";")[0].replace("data:", "") or "image/png"
                        ext = mimetypes.guess_extension(mime) or ".png"
                        return base64.b64decode(b64), f"aither_out{ext}", mime
                    except Exception:  # noqa: BLE001
                        continue
                url = cand if cand.startswith(("http://", "https://")) else f"{base}/{cand.lstrip('/')}"
                for attempt in range(3):
                    try:
                        r = await client.get(url)
                        if r.status_code == 200 and r.content:
                            mime = (r.headers.get("content-type") or "application/octet-stream").split(";")[0].strip()
                            fname = Path(urllib.parse.urlparse(url).path).name or "output.bin"
                            return r.content, fname, mime
                        if r.status_code in (403, 404) and attempt < 2:
                            await asyncio.sleep(1.5)
                            continue
                        break
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("fetch candidate %s failed: %s", url, exc)
                        break
        return None

    async def _run_mediaforge_op(
        self, op_name: str, params: Dict[str, Any], *, timeout: float = 420.0
    ) -> Tuple[Optional[str], Dict[str, Any]]:
        base = await self._pick_mediaforge_base()
        if not base:
            return None, {"ok": False, "error": "No local Iris/MediaForge engine reachable"}
        async with httpx.AsyncClient(
            timeout=timeout,
            verify=self.config.verify_for(base),
            headers=self.config.internal_headers(),
        ) as client:
            # Prefer curated /op/{name}; fall back to owner /api/op/{name} for local workstation ops
            for path in (f"/op/{op_name}", f"/api/op/{op_name}"):
                try:
                    r = await client.post(f"{base}{path}", json=params)
                    if r.status_code == 200:
                        data = r.json()
                        if isinstance(data, dict) and data.get("ok"):
                            return base, data
                        if isinstance(data, dict) and data.get("error"):
                            last_err = data
                        else:
                            last_err = {"ok": False, "error": f"{path} returned {data}"}
                    else:
                        last_err = {"ok": False, "error": f"{path} HTTP {r.status_code}: {r.text[:240]}"}
                except Exception as exc:  # noqa: BLE001
                    last_err = {"ok": False, "error": str(exc)}
            return base, last_err

    async def sync_to_eusyra(self, media_rec: Dict[str, Any]) -> Optional[str]:
        """Push any generated ArtCraft media file straight into Eusyra Studio's media library."""
        if not self.config.sync_eusyra:
            return None
        disk = self.store.media_disk_path(media_rec["token"])
        if not disk:
            return None
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                with disk.open("rb") as fh:
                    files = {"file": (media_rec["filename"], fh, media_rec["mime_type"])}
                    r = await client.post(f"{self.config.eusyra_url}/api/upload", files=files)
                if r.status_code == 200:
                    data = r.json()
                    eid = str(data.get("id") or data.get("media_id") or "")
                    if eid:
                        self.store.update_media_fields(media_rec["token"], eusyra_media_id=eid)
                        self.store.add_media_to_folder(EUSYRA_VIRTUAL_FOLDER_TOKEN, media_rec["token"])
                        return eid
        except Exception as exc:  # noqa: BLE001
            logger.debug("Eusyra upload sync skipped: %s", exc)
        return None

    async def import_eusyra_media_catalog(self) -> List[Dict[str, Any]]:
        """Mirror Eusyra Studio's media items into ArtCraft's 'Eusyra Studio' folder."""
        imported: List[Dict[str, Any]] = []
        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                r = await client.get(f"{self.config.eusyra_url}/api/media")
                if r.status_code != 200:
                    return []
                payload = r.json()
                items = payload if isinstance(payload, list) else payload.get("media") or payload.get("items") or []
                for item in items[:50]:
                    if not isinstance(item, dict):
                        continue
                    eid = str(item.get("id") or item.get("media_id") or "")
                    if not eid:
                        continue
                    # Skip if already tracked under any token with this eusyra_media_id (avoids self-echo duplicates)
                    with self.store._conn() as conn:
                        by_eid = conn.execute(
                            "SELECT * FROM media_files WHERE eusyra_media_id=? LIMIT 1", (eid,)
                        ).fetchone()
                    if by_eid:
                        imported.append(dict(by_eid))
                        continue
                    # Deterministic ArtCraft token per Eusyra item so it doesn't duplicate
                    digest = hashlib.sha256(f"eusyra:{eid}".encode()).hexdigest()
                    tok = "m_" + "".join(CROCKFORD_LOWER[int(digest[i : i + 2], 16) % 32] for i in range(0, 64, 2))
                    existing = self.store.get_media(tok)
                    if existing:
                        imported.append(existing)
                        continue
                    fname = str(item.get("filename") or item.get("name") or f"eusyra_{eid}.png")
                    mtype_raw = str(item.get("mime") or item.get("content_type") or mimetypes.guess_type(fname)[0] or "image/png")
                    if mtype_raw.startswith("video/"):
                        mclass, mtype = "video", "video"
                    elif mtype_raw.startswith("audio/"):
                        mclass, mtype = "audio", "audio"
                    else:
                        mclass, mtype = "image", "image"
                    dl = await client.get(f"{self.config.eusyra_url}/api/media/{eid}")
                    if dl.status_code == 200 and dl.content:
                        rec = self.store.save_media_bytes(
                            dl.content,
                            filename=fname,
                            media_type=mtype,
                            media_class=mclass,
                            mime_type=mtype_raw,
                            title=f"[Eusyra] {fname}",
                            model_name="Eusyra Studio",
                            eusyra_media_id=eid,
                            token=tok,
                        )
                        self.store.add_media_to_folder(EUSYRA_VIRTUAL_FOLDER_TOKEN, rec["token"])
                        imported.append(rec)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Eusyra catalog mirror skipped: %s", exc)
        return imported

    async def sync_character_to_eusyra(self, char_token: str, name: str, image_media_token: str) -> Optional[str]:
        """Push an ArtCraft character into Eusyra Studio's /api/characters registry."""
        if not self.config.sync_eusyra or not image_media_token:
            return None
        rec = self.store.get_media(image_media_token)
        if not rec:
            return None
        eid = rec.get("eusyra_media_id") or await self.sync_to_eusyra(rec)
        if not eid:
            return None
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                r = await client.post(
                    f"{self.config.eusyra_url}/api/characters",
                    json={"name": name, "reference_media_ids": [eid]},
                )
                if r.status_code < 300:
                    data = r.json()
                    ecid = str(data.get("character_id") or data.get("id") or "")
                    if ecid:
                        with self.store._conn() as conn:
                            conn.execute(
                                "UPDATE characters SET eusyra_character_id=?, updated_at=? WHERE token=?",
                                (ecid, _now_iso(), char_token),
                            )
                        return ecid
        except Exception as exc:  # noqa: BLE001
            logger.debug("Eusyra character sync skipped: %s", exc)
        return None

    async def import_eusyra_characters(self) -> List[Dict[str, Any]]:
        """Mirror Eusyra Studio characters into ArtCraft's character registry."""
        imported: List[Dict[str, Any]] = []
        try:
            await self.import_eusyra_media_catalog()
            async with httpx.AsyncClient(timeout=4.0) as client:
                r = await client.get(f"{self.config.eusyra_url}/api/characters")
                if r.status_code != 200:
                    return []
                items = r.json()
                if not isinstance(items, list):
                    return []
                now = _now_iso()
                with self.store._conn() as conn:
                    for ch in items[:50]:
                        if not isinstance(ch, dict):
                            continue
                        ecid = str(ch.get("character_id") or ch.get("id") or "")
                        if not ecid:
                            continue
                        exists = conn.execute(
                            "SELECT * FROM characters WHERE eusyra_character_id=?", (ecid,)
                        ).fetchone()
                        if exists:
                            imported.append(dict(exists))
                            continue
                        refs = ch.get("reference_media_ids") or []
                        img_tok = ""
                        if isinstance(refs, list) and refs:
                            eid = str(refs[0])
                            digest = hashlib.sha256(f"eusyra:{eid}".encode()).hexdigest()
                            cand_tok = "m_" + "".join(
                                CROCKFORD_LOWER[int(digest[i : i + 2], 16) % 32] for i in range(0, 64, 2)
                            )
                            if self.store.get_media(cand_tok):
                                img_tok = cand_tok
                        cdigest = hashlib.sha256(f"eusyra-char:{ecid}".encode()).hexdigest()
                        ctok = "character_" + "".join(
                            CROCKFORD_LOWER[int(cdigest[i : i + 2], 16) % 32] for i in range(0, 32, 2)
                        )
                        conn.execute(
                            "INSERT OR IGNORE INTO characters(token, name, description, image_media_token, model, eusyra_character_id, created_at, updated_at) "
                            "VALUES (?,?,?,?,?,?,?,?)",
                            (
                                ctok,
                                str(ch.get("name") or f"Eusyra Character {ecid}")[:80],
                                "Synced from Eusyra Studio",
                                img_tok,
                                "eusyra_studio",
                                ecid,
                                str(ch.get("created") or now),
                                now,
                            ),
                        )
                        row = conn.execute("SELECT * FROM characters WHERE token=?", (ctok,)).fetchone()
                        if row:
                            imported.append(dict(row))
        except Exception as exc:  # noqa: BLE001
            logger.debug("Eusyra character mirror skipped: %s", exc)
        return imported

    async def sync_to_aitherone(
        self,
        media_rec: Dict[str, Any],
        *,
        workspace: str = "aitherium",
        target: str = "strata",
        title: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Push an ArtCraft/Iris/Eusyra media file into AitherOne Strata / Docs / Slides / Canvas."""
        disk = self.store.media_disk_path(media_rec["token"])
        if not disk:
            return {"ok": False, "error": "media file missing on disk"}
        raw = disk.read_bytes()
        payload = {
            "media_token": media_rec["token"],
            "filename": media_rec["filename"],
            "mime_type": media_rec["mime_type"],
            "title": title or media_rec.get("title") or media_rec["filename"],
            "prompt": media_rec.get("prompt_text") or "",
            "model": media_rec.get("model_name") or "aither_local",
            "media_url": f"{self.config.public_base}{media_rec['rel_path']}",
            "eusyra_media_id": media_rec.get("eusyra_media_id"),
            "workspace_id": workspace,
            "target": target,
            "data_b64": base64.b64encode(raw).decode("ascii"),
        }
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                r = await client.post(f"{self.config.aitherone_url}/api/artcraft/import", json=payload)
                if r.status_code < 300:
                    data = r.json()
                    return data if isinstance(data, dict) else {"ok": True, "result": data}
                return {"ok": False, "status": r.status_code, "error": r.text[:240]}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    async def enhance_prompt(self, prompt: str) -> str:
        """Enhance a prompt via local Iris or Bonsai/AitherZeal LLM."""
        for url, payload in (
            (f"{self.config.iris_url}/enhance-prompt", {"prompt": prompt}),
            (
                f"{self.config.llm_url}/v1/chat/completions",
                {
                    "model": "default",
                    "messages": [
                        {
                            "role": "system",
                            "content": "Rewrite the user's visual prompt into a crisp, vivid, cinematographic image/video generation prompt. Output only the improved prompt.",
                        },
                        {"role": "user", "content": prompt},
                    ],
                    "max_tokens": 220,
                    "temperature": 0.4,
                },
            ),
        ):
            try:
                async with httpx.AsyncClient(
                    timeout=15.0,
                    verify=self.config.verify_for(url),
                    headers=self.config.internal_headers(),
                ) as client:
                    r = await client.post(url, json=payload)
                if r.status_code == 200:
                    data = r.json()
                    for k in ("enhanced", "enhanced_prompt"):
                        if isinstance(data.get(k), str) and data[k].strip():
                            return data[k].strip()
                    choices = data.get("choices") or []
                    if choices:
                        msg = (choices[0].get("message") or {}).get("content", "").strip()
                        if msg:
                            return msg
            except Exception:  # noqa: BLE001
                continue
        return prompt

    async def execute_image_job(self, job_token: str, req: Dict[str, Any]) -> None:
        self.store.update_job(job_token, status="started", progress=15, extra_status="Routing to local Iris / MediaForge / AitherCanvas")
        try:
            prompt = str(req.get("prompt") or "").strip()
            neg = str(req.get("negative_prompt") or "").strip()
            model = str(req.get("model") or "flux_1_dev")
            aspect = str(req.get("aspect_ratio") or "square")
            w, h = ASPECT_DIMENSIONS.get(aspect, (1024, 1024))

            # Angle / zoom steering if present
            h_angle = req.get("horizontal_angle")
            v_angle = req.get("vertical_angle")
            zoom = req.get("zoom")
            if any(v is not None for v in (h_angle, v_angle, zoom)):
                angle_bits = []
                if h_angle is not None:
                    angle_bits.append(f"camera yaw {h_angle} degrees")
                if v_angle is not None:
                    angle_bits.append(f"camera pitch {v_angle} degrees")
                if zoom is not None:
                    angle_bits.append(f"camera zoom {zoom}")
                prompt = f"{prompt}, {', '.join(angle_bits)}".strip(", ")

            # Resolve reference/canvas/mask tokens
            ref_tokens: List[str] = []
            for key in ("image_media_tokens", "reference_image_media_tokens", "scene_image_media_tokens"):
                val = req.get(key)
                if isinstance(val, list):
                    ref_tokens.extend(str(t) for t in val if t)
            for key in ("image_media_token", "canvas_image_media_token", "source_image_media_token"):
                val = req.get(key)
                if val:
                    ref_tokens.insert(0, str(val))
            mask_token = req.get("inpainting_mask_image_media_token") or req.get("mask_image_media_token")

            op_name = str(req.get("_force_op") or "")
            if not op_name:
                if mask_token:
                    op_name = "inpaint"
                elif ref_tokens and model in {"gpt_image_1p5", "qwen_edit_2511_angles", "flux_2_lora_angles"}:
                    op_name = "edit_instruct"
                elif ref_tokens:
                    op_name = "restyle"
                else:
                    op_name = "txt2img"

            base = await self._pick_mediaforge_base()
            if not base:
                raise RuntimeError("No local Iris / MediaForge engine is reachable")

            params: Dict[str, Any] = {"prompt": prompt or "high quality studio artwork", "width": w, "height": h}
            if neg:
                params["negative_prompt"] = neg
            if ref_tokens:
                mid = await self._upload_to_mediaforge(base, ref_tokens[0])
                if mid is not None:
                    params["image"] = mid
                    params["media_id"] = mid
            if mask_token:
                mmid = await self._upload_to_mediaforge(base, str(mask_token))
                if mmid is not None:
                    params["mask"] = mmid

            self.store.update_job(job_token, progress=45, extra_status=f"Running local op `{op_name}` on {base}")
            used_base, res = await self._run_mediaforge_op(op_name, params)
            if not res.get("ok") and op_name != "txt2img":
                # Graceful fallback to txt2img if specialized op isn't available on this engine
                self.store.update_job(job_token, progress=55, extra_status=f"Fallback to local txt2img ({res.get('error', '')[:80]})")
                used_base, res = await self._run_mediaforge_op("txt2img", {"prompt": params["prompt"], "width": w, "height": h})

            if not res.get("ok") or not used_base:
                raise RuntimeError(str(res.get("error") or "Local image generation failed"))

            self.store.update_job(job_token, progress=85, extra_status="Saving media & syncing to Eusyra Studio")
            downloaded = await self._download_mediaforge_output(used_base, res)
            if not downloaded:
                raise RuntimeError("Local engine succeeded but returned no downloadable image bytes")
            raw, fname, mime = downloaded
            job = self.store.get_job(job_token) or {}
            rec = self.store.save_media_bytes(
                raw,
                filename=fname,
                media_type="image",
                media_class="image",
                mime_type=mime,
                title=prompt[:80] or f"Aither {op_name}",
                prompt_token=job.get("prompt_token"),
                prompt_text=prompt,
                batch_token=job.get("batch_token"),
                model_name=model,
            )
            await self.sync_to_eusyra(rec)
            self.store.update_job(
                job_token,
                status="complete_success",
                progress=100,
                extra_status="Done (local GPU · synced to Eusyra Studio)",
                result_media_token=rec["token"],
                completed=True,
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("Image job %s failed: %s", job_token, exc)
            self.store.update_job(
                job_token,
                status="complete_failure",
                progress=100,
                failure_message=str(exc),
                extra_status=f"Failed: {exc}",
                completed=True,
            )

    async def execute_video_job(self, job_token: str, req: Dict[str, Any]) -> None:
        self.store.update_job(job_token, status="started", progress=15, extra_status="Routing video to Eusyra Studio & local MediaForge")
        try:
            prompt = str(req.get("prompt") or "cinematic motion shot").strip()
            model = str(req.get("model") or "wan_3p0")
            duration = int(req.get("duration_seconds") or 5)
            start_tok = req.get("start_frame_image_media_token") or req.get("image_media_token")
            end_tok = req.get("end_frame_image_media_token")
            refs = req.get("reference_image_media_tokens") or []
            if not start_tok and isinstance(refs, list) and refs:
                start_tok = refs[0]

            base = await self._pick_mediaforge_base()
            if not base:
                raise RuntimeError("No local Iris / MediaForge engine is reachable")

            params: Dict[str, Any] = {"prompt": prompt, "duration": duration}
            if start_tok and end_tok:
                op_name = "flf2v"
                s_id = await self._upload_to_mediaforge(base, str(start_tok))
                e_id = await self._upload_to_mediaforge(base, str(end_tok))
                if s_id is not None:
                    params["first_image"] = s_id
                    params["image"] = s_id
                if e_id is not None:
                    params["last_image"] = e_id
            elif start_tok:
                op_name = "animate"
                s_id = await self._upload_to_mediaforge(base, str(start_tok))
                if s_id is not None:
                    params["image"] = s_id
                    params["media_id"] = s_id
            else:
                op_name = "direct_clip"

            self.store.update_job(job_token, progress=40, extra_status=f"Rendering local `{op_name}` via {base}")
            used_base, res = await self._run_mediaforge_op(op_name, params, timeout=600.0)
            if not res.get("ok") and op_name != "animate":
                used_base, res = await self._run_mediaforge_op("animate", params, timeout=600.0)
            if not res.get("ok") or not used_base:
                raise RuntimeError(str(res.get("error") or "Local video generation failed"))

            downloaded = await self._download_mediaforge_output(used_base, res)
            if not downloaded:
                raise RuntimeError("Local video op succeeded without downloadable video bytes")
            raw, fname, mime = downloaded
            if not fname.lower().endswith((".mp4", ".webm", ".mov")):
                fname = f"{fname}.mp4"
            job = self.store.get_job(job_token) or {}
            rec = self.store.save_media_bytes(
                raw,
                filename=fname,
                media_type="video",
                media_class="video",
                mime_type=mime if mime.startswith("video/") else "video/mp4",
                title=prompt[:80] or f"Aither {op_name}",
                prompt_token=job.get("prompt_token"),
                prompt_text=prompt,
                batch_token=job.get("batch_token"),
                model_name=model,
                duration_millis=duration * 1000,
            )
            await self.sync_to_eusyra(rec)
            self.store.update_job(
                job_token,
                status="complete_success",
                progress=100,
                extra_status="Done (local GPU · synced to Eusyra Studio)",
                result_media_token=rec["token"],
                completed=True,
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("Video job %s failed: %s", job_token, exc)
            self.store.update_job(
                job_token,
                status="complete_failure",
                progress=100,
                failure_message=str(exc),
                extra_status=f"Failed: {exc}",
                completed=True,
            )

    async def execute_audio_job(self, job_token: str, req: Dict[str, Any]) -> None:
        self.store.update_job(job_token, status="started", progress=20, extra_status="Synthesizing via local AitherVoice / Eusyra Sound / MediaForge")
        try:
            prompt = str(req.get("prompt") or req.get("inference_text") or "ambient synth texture").strip()
            model = str(req.get("model") or "suno_music")
            raw: Optional[bytes] = None
            fname = "aither_audio.wav"
            mime = "audio/wav"

            # Direct Chatterbox-Turbo TTS for speech / seed_audio_1p0 / tts_inference
            if model == "seed_audio_1p0" or req.get("_is_tts"):
                try:
                    async with httpx.AsyncClient(timeout=60.0) as client:
                        r = await client.post(
                            f"{self.config.voice_url}/synthesize",
                            json={"text": prompt, "voice": "aither"},
                        )
                        if r.status_code == 200 and r.content:
                            raw = r.content
                            mime = (r.headers.get("content-type") or "audio/wav").split(";")[0]
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Voice cloner direct synth failed, trying MediaForge: %s", exc)

            if raw is None:
                op_name = "song_compose" if model in {"suno_music", "suno_remix"} else "audio_generate"
                used_base, res = await self._run_mediaforge_op(
                    op_name,
                    {"prompt": prompt, "style": req.get("style_prompt") or "", "bpm": req.get("bpm") or 120},
                    timeout=300.0,
                )
                if not res.get("ok") and op_name != "audio_generate":
                    used_base, res = await self._run_mediaforge_op("audio_generate", {"prompt": prompt}, timeout=300.0)
                if not res.get("ok") or not used_base:
                    raise RuntimeError(str(res.get("error") or "Local audio generation failed"))
                downloaded = await self._download_mediaforge_output(used_base, res)
                if not downloaded:
                    raise RuntimeError("Audio op returned no downloadable audio bytes")
                raw, fname, mime = downloaded

            job = self.store.get_job(job_token) or {}
            rec = self.store.save_media_bytes(
                raw,
                filename=fname,
                media_type="audio",
                media_class="audio",
                mime_type=mime,
                title=prompt[:80] or "Aither Audio",
                prompt_token=job.get("prompt_token"),
                prompt_text=prompt,
                batch_token=job.get("batch_token"),
                model_name=model,
            )
            await self.sync_to_eusyra(rec)
            self.store.update_job(
                job_token,
                status="complete_success",
                progress=100,
                extra_status="Done (local audio · synced to Eusyra Studio)",
                result_media_token=rec["token"],
                completed=True,
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("Audio job %s failed: %s", job_token, exc)
            self.store.update_job(
                job_token,
                status="complete_failure",
                progress=100,
                failure_message=str(exc),
                extra_status=f"Failed: {exc}",
                completed=True,
            )

    async def execute_mesh_job(self, job_token: str, req: Dict[str, Any]) -> None:
        self.store.update_job(job_token, status="started", progress=20, extra_status="Generating 3D mesh via local Hunyuan3D / MediaForge")
        try:
            prompt = str(req.get("prompt") or "3d studio prop").strip()
            model = str(req.get("model") or "hunyuan_3d_2p1")
            refs = req.get("reference_image_media_tokens") or []
            src = req.get("front_image_media_token") or req.get("image_media_token") or (refs[0] if refs else None)

            base = await self._pick_mediaforge_base()
            if not base:
                raise RuntimeError("No local Iris / MediaForge engine is reachable")

            params: Dict[str, Any] = {"prompt": prompt, "enable_pbr": bool(req.get("enable_pbr", True))}
            if src:
                mid = await self._upload_to_mediaforge(base, str(src))
                if mid is not None:
                    params["image"] = mid
                    params["media_id"] = mid

            used_base, res = await self._run_mediaforge_op("image_to_3d", params, timeout=600.0)
            if not res.get("ok") and base:
                # Consolidated Iris exposes 3D generation at POST /api/studio/txt2img3d
                try:
                    async with httpx.AsyncClient(
                        timeout=600.0,
                        verify=self.config.verify_for(base),
                        headers=self.config.internal_headers(),
                    ) as client:
                        r3d = await client.post(f"{base}/api/studio/txt2img3d", json=params)
                        if r3d.status_code == 200:
                            d3d = r3d.json()
                            if isinstance(d3d, dict) and d3d.get("ok"):
                                used_base, res = base, d3d
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Iris txt2img3d fallback failed: %s", exc)
            if not res.get("ok") or not used_base:
                raise RuntimeError(str(res.get("error") or "Local 3D mesh generation failed"))
            downloaded = await self._download_mediaforge_output(used_base, res)
            if not downloaded:
                raise RuntimeError("3D mesh op returned no downloadable GLB bytes")
            raw, fname, mime = downloaded
            if not fname.lower().endswith((".glb", ".gltf", ".fbx")):
                fname = f"{fname}.glb"
            job = self.store.get_job(job_token) or {}
            rec = self.store.save_media_bytes(
                raw,
                filename=fname,
                media_type="glb",
                media_class="prop",
                mime_type="model/gltf-binary",
                title=prompt[:80] or "Aither 3D Mesh",
                prompt_token=job.get("prompt_token"),
                prompt_text=prompt,
                batch_token=job.get("batch_token"),
                model_name=model,
            )
            self.store.update_job(
                job_token,
                status="complete_success",
                progress=100,
                extra_status="Done (local 3D mesh)",
                result_media_token=rec["token"],
                completed=True,
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("Mesh job %s failed: %s", job_token, exc)
            self.store.update_job(
                job_token,
                status="complete_failure",
                progress=100,
                failure_message=str(exc),
                extra_status=f"Failed: {exc}",
                completed=True,
            )


def create_app(config: Optional[BridgeConfig] = None) -> FastAPI:
    cfg = config or BridgeConfig()
    store = BridgeStore(cfg)
    router = LocalAIRouter(cfg, store)

    app = FastAPI(
        title="AitherOS ArtCraft Local AI Bridge",
        version="1.0.0",
        description="Sovereign local AI backend for forked ArtCraft -> Iris, MediaForge, Eusyra Studio, AitherCanvas, ComfyUI",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^(https?://(localhost|127\.0\.0\.1|tauri\.localhost)(:\d+)?|(tauri|app)://localhost|(chrome|moz|edge)-extension://[^/]+)$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ── AitherOS health & studio bridge endpoints ───────────────────────────

    @app.get("/health")
    @app.get("/v1/aither/health")
    async def health() -> Dict[str, Any]:
        return {
            "ok": True,
            "service": "aither-artcraft-bridge",
            "version": "1.1.0",
            "public_base": cfg.public_base,
            "eusyra_url": cfg.eusyra_url,
            "eusyra_studio_url": f"{cfg.eusyra_url}/eusyra-studio",
            "eusyra_sound_url": cfg.eusyra_sound_url,
            "aitherone_url": cfg.aitherone_url,
            "iris_studio_url": cfg.iris_studio_url,
            "mediaforge_url": cfg.mediaforge_url,
            "iris_url": cfg.iris_url,
            "comfyui_url": cfg.comfyui_url,
            "mcp_url": f"{cfg.public_base}/mcp",
            "webmcp_url": f"{cfg.public_base}/webmcp.js",
            "studio_url": f"{cfg.public_base}/studio",
        }

    @app.get("/v1/aither/status")
    async def aither_status() -> Dict[str, Any]:
        backends = await router.probe_backends()
        return {
            "ok": True,
            "service": "aither-artcraft-bridge",
            "version": "1.1.0",
            "mode": "sovereign_local",
            "paywalls_removed": True,
            "backends": backends,
            "eusyra_studio_url": f"{cfg.eusyra_url}/eusyra-studio",
            "eusyra_sound_url": cfg.eusyra_sound_url,
            "aitherone_url": cfg.aitherone_url,
            "iris_studio_url": cfg.iris_studio_url,
            "iris_url": cfg.iris_url,
        }

    @app.post("/v1/aither/enhance-prompt")
    async def aither_enhance_prompt(request: Request) -> Dict[str, Any]:
        body = await request.json()
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            return {"ok": True, "enhanced_prompt": "", "enhanced": ""}
        enhanced = await router.enhance_prompt(prompt)
        return {"ok": True, "enhanced_prompt": enhanced, "enhanced": enhanced}

    @app.get("/v1/aither/gallery")
    async def aither_gallery(
        media_class: Optional[str] = None,
        limit: int = 40,
        sync_eusyra: bool = True,
    ) -> Dict[str, Any]:
        if sync_eusyra:
            await router.import_eusyra_media_catalog()
        classes = [media_class] if media_class else None
        items = store.list_media(media_classes=classes, limit=max(1, min(200, limit)))
        out = []
        for r in items:
            out.append(
                {
                    "token": r["token"],
                    "media_class": r["media_class"],
                    "media_type": r["media_type"],
                    "filename": r["filename"],
                    "mime_type": r["mime_type"],
                    "title": r.get("title") or r.get("prompt_text") or r["filename"],
                    "prompt": r.get("prompt_text") or "",
                    "model": r.get("model_name") or "aither_local",
                    "url": f"{cfg.public_base}{r['rel_path']}",
                    "eusyra_media_id": r.get("eusyra_media_id"),
                    "created_at": r["created_at"],
                }
            )
        return {"ok": True, "count": len(out), "items": out}

    @app.post("/v1/aither/generate")
    async def aither_generate(request: Request) -> Dict[str, Any]:
        """Single-call generation for AitherOne / desktop callers routed through ArtCraft -> Iris -> Eusyra."""
        body = await request.json()
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            raise HTTPException(status_code=400, detail={"ok": False, "error": "prompt is required"})
        model = str(body.get("model") or "flux_1_dev")
        aspect = str(body.get("aspect_ratio") or "wide_sixteen_by_nine")
        wait_s = max(0.0, min(180.0, float(body.get("wait_seconds", 90.0))))
        if body.get("enhance"):
            prompt = await router.enhance_prompt(prompt)
        job = store.create_job(
            inference_category="image_generation",
            model_type=model,
            model_title=f"Aither Local ({model})",
            prompt_text=prompt,
        )
        req_payload = dict(body)
        req_payload["prompt"] = prompt
        req_payload["model"] = model
        req_payload["aspect_ratio"] = aspect
        task = asyncio.create_task(router.execute_image_job(job["job_token"], req_payload))
        if wait_s > 0:
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=wait_s)
            except asyncio.TimeoutError:
                pass
        cur = store.get_job(job["job_token"]) or job
        media_rec = store.get_media(cur["result_media_token"]) if cur.get("result_media_token") else None
        resp: Dict[str, Any] = {
            "ok": cur["status"] != "complete_failure",
            "job_token": cur["job_token"],
            "status": cur["status"],
            "progress": cur.get("progress", 0),
            "extra_status": cur.get("extra_status"),
            "error": cur.get("failure_message"),
            "prompt": prompt,
            "model": model,
        }
        if media_rec:
            resp["media_token"] = media_rec["token"]
            resp["media_url"] = f"{cfg.public_base}{media_rec['rel_path']}"
            resp["filename"] = media_rec["filename"]
            resp["mime_type"] = media_rec["mime_type"]
            resp["eusyra_media_id"] = media_rec.get("eusyra_media_id")
            if body.get("sync_aitherone"):
                resp["aitherone"] = await router.sync_to_aitherone(
                    media_rec,
                    workspace=str(body.get("workspace_id") or "aitherium"),
                    target=str(body.get("target") or "strata"),
                )
        return resp

    @app.post("/v1/aither/send-to-eusyra/{media_token}")
    async def send_to_eusyra(media_token: str, request: Request) -> Dict[str, Any]:
        rec = store.get_media(media_token)
        if not rec:
            raise HTTPException(status_code=404, detail={"error": "media file not found"})
        body: Dict[str, Any] = {}
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        eid = rec.get("eusyra_media_id") or await router.sync_to_eusyra(rec)
        shot_info = None
        shot_error = None
        if eid and body.get("create_shot", False):
            is_video = rec.get("media_class") == "video"
            mode = str(body.get("mode") or ("reshoot" if is_video else "i2v"))
            shot_payload: Dict[str, Any] = {
                "mode": mode,
                "prompt": str(body.get("prompt") or rec.get("prompt_text") or rec.get("title") or "ArtCraft Shot"),
                "quality": str(body.get("quality") or "draft"),
            }
            if is_video or mode == "reshoot":
                shot_payload["source_media_id"] = eid
            else:
                shot_payload["start_media_id"] = eid
            try:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    sr = await client.post(f"{cfg.eusyra_url}/api/shots", json=shot_payload)
                    if sr.status_code < 300:
                        shot_info = sr.json()
                    else:
                        shot_error = f"HTTP {sr.status_code}: {sr.text[:200]}"
            except Exception as exc:  # noqa: BLE001
                shot_error = str(exc)
        return {
            "ok": bool(eid),
            "media_token": media_token,
            "eusyra_media_id": eid,
            "eusyra_media_url": f"{cfg.eusyra_url}/api/media/{eid}" if eid else None,
            "shot": shot_info,
            "shot_error": shot_error,
            "eusyra_url": f"{cfg.eusyra_url}/eusyra-studio",
        }

    @app.post("/v1/aither/send-to-aitherone/{media_token}")
    async def send_to_aitherone(media_token: str, request: Request) -> Dict[str, Any]:
        rec = store.get_media(media_token)
        if not rec:
            raise HTTPException(status_code=404, detail={"error": "media file not found"})
        body: Dict[str, Any] = {}
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        res = await router.sync_to_aitherone(
            rec,
            workspace=str(body.get("workspace_id") or body.get("workspace") or "aitherium"),
            target=str(body.get("target") or "strata"),
            title=body.get("title"),
        )
        return {
            "ok": bool(res.get("ok")),
            "media_token": media_token,
            "aitherone": res,
            "aitherone_url": cfg.aitherone_url,
        }

    # ── Session, Auth, Credits, Subscription (100% sovereign unlimited) ────

    @app.get("/v1/session")
    async def get_session() -> Dict[str, Any]:
        return {"success": True, "logged_in": True, "user": _session_user_info()}

    @app.get("/v1/session_token")
    async def get_session_token() -> Dict[str, Any]:
        return {"success": True, "session_token": "aither_local_sovereign_session"}

    @app.post("/v1/login")
    @app.post("/v1/create_account")
    async def local_login() -> JSONResponse:
        resp = JSONResponse(
            content={
                "success": True,
                "logged_in": True,
                "signed_session": "aither_local_sovereign_session",
                "user": _session_user_info(),
            }
        )
        resp.set_cookie("session", "aither_local_sovereign_session", httponly=False, samesite="lax")
        return resp

    @app.post("/v1/logout")
    async def local_logout() -> Dict[str, Any]:
        return {"success": True}

    @app.post("/v1/login_challenges/create")
    async def login_challenge_create() -> Dict[str, Any]:
        return {
            "success": True,
            "challenge_token": _crockford_token("session_"),
            "verification_url": f"{cfg.public_base}/health",
            "expires_at": _now_iso(),
        }

    @app.post("/v1/login_challenges/poll")
    @app.get("/v1/login_challenges/poll")
    async def login_challenge_poll() -> Dict[str, Any]:
        return {
            "success": True,
            "status": "completed",
            "signed_session": "aither_local_sovereign_session",
            "user": _session_user_info(),
        }

    @app.get("/v1/user/{username}/profile")
    async def user_profile(username: str) -> Dict[str, Any]:
        return {"success": True, "user": _user_details_light()}

    @app.get("/v1/credits/namespace/{namespace}")
    async def get_credits(namespace: str) -> Dict[str, Any]:
        return {
            "success": True,
            "free_credits": 999999,
            "monthly_credits": 999999,
            "banked_credits": 999999,
            "sum_total_credits": 2999997,
        }

    @app.get("/v1/subscriptions/namespace/{namespace}")
    async def get_subscription(namespace: str) -> Dict[str, Any]:
        return {
            "success": True,
            "active_subscription": {
                "subscription_token": DEFAULT_SUB_TOKEN,
                "product_slug": "artcraft_max",
                "namespace": "artcraft",
                "next_bill_at": None,
                "subscription_end_at": None,
            },
        }

    @app.get("/v1/billing/active_subscriptions")
    async def active_subscriptions() -> Dict[str, Any]:
        return {
            "success": True,
            "active_subscriptions": [
                {"namespace": "artcraft", "product_slug": "artcraft_max"}
            ],
            "maybe_loyalty_program": None,
        }

    # Neutralize any legacy Stripe checkout/portal hits safely (no external redirect)
    @app.get("/v1/stripe_artcraft/{rest:path}", operation_id="stripe_disabled_get")
    @app.post("/v1/stripe_artcraft/{rest:path}", operation_id="stripe_disabled_post")
    async def stripe_disabled(rest: str) -> Dict[str, Any]:
        return {
            "success": False,
            "error_code": "local_sovereign_mode",
            "message": "Aither Local AI mode is active — all local GPU models are free and unlimited.",
        }

    @app.post("/v1/analytics/{rest:path}")
    @app.post("/v1/web_referrals/{rest:path}")
    async def analytics_noop(rest: str) -> Dict[str, Any]:
        return {"success": True}

    # ── OmniGen Model Catalogs ─────────────────────────────────────────────

    @app.get("/v1/omni_gen/models/image")
    async def omni_models_image() -> Dict[str, Any]:
        models = [
            {
                "model": m["model"],
                "model_creator": m["model_creator"],
                "full_name": m["full_name"],
                "extra_info_short": m["extra_info_short"],
                "extra_info": m["extra_info"],
                "is_disabled": False,
                "text_prompt_supported": True,
                "text_prompt_max_length": 4000,
                "negative_text_prompt_supported": True,
                "negative_text_prompt_max_length": 2000,
                "image_refs_supported": True,
                "image_refs_max": 8,
                "has_fixed_editing_aspect_ratio": False,
                "aspect_ratio_options": [
                    "auto",
                    "square",
                    "wide_sixteen_by_nine",
                    "wide_three_by_two",
                    "wide_four_by_three",
                    "tall_nine_by_sixteen",
                    "tall_two_by_three",
                    "tall_three_by_four",
                ],
                "aspect_ratio_default": "square",
                "aspect_ratio_default_when_editing": "auto",
                "resolution_options": ["one_k", "two_k"],
                "resolution_default": "one_k",
                "quality_options": ["auto", "high", "medium", "low"],
                "default_quality": "high",
                "batch_size_options": [1, 2, 4],
                "batch_size_default": 1,
                "batch_size_min": 1,
                "batch_size_max": 4,
            }
            for m in LOCAL_IMAGE_MODELS
        ]
        return {
            "success": True,
            "models": models,
            "providers": [
                {
                    "provider": "artcraft",
                    "models": [{"model": m["model"]} for m in LOCAL_IMAGE_MODELS],
                }
            ],
        }

    @app.get("/v1/omni_gen/models/video")
    async def omni_models_video() -> Dict[str, Any]:
        models = [
            {
                "model": m["model"],
                "model_creator": m["model_creator"],
                "full_name": m["full_name"],
                "extra_info_short": m["extra_info_short"],
                "extra_info": m["extra_info"],
                "is_disabled": False,
                "text_prompt_supported": True,
                "negative_text_prompt_supported": True,
                "start_frame_supported": True,
                "end_frame_supported": True,
                "image_refs_supported": True,
                "image_refs_max": 4,
                "aspect_ratio_options": ["wide_sixteen_by_nine", "tall_nine_by_sixteen", "square"],
                "aspect_ratio_default": "wide_sixteen_by_nine",
                "resolution_options": ["four_eighty_p", "seven_twenty_p", "ten_eighty_p"],
                "resolution_default": "seven_twenty_p",
                "duration_seconds_options": [3, 5, 8],
                "duration_seconds_default": 5,
                "batch_size_options": [1, 2],
                "batch_size_default": 1,
                "generate_audio_supported": True,
            }
            for m in LOCAL_VIDEO_MODELS
        ]
        return {
            "success": True,
            "models": models,
            "providers": [
                {
                    "provider": "artcraft",
                    "models": [{"model": m["model"]} for m in LOCAL_VIDEO_MODELS],
                }
            ],
        }

    @app.get("/v1/omni_gen/models/audio")
    async def omni_models_audio() -> Dict[str, Any]:
        models = [
            {
                "model": m["model"],
                "model_creator": m["model_creator"],
                "full_name": m["full_name"],
                "extra_info_short": m["extra_info_short"],
                "is_disabled": False,
                "text_prompt_supported": True,
                "style_prompt_supported": True,
                "audio_references_supported": True,
                "audio_references_max": 2,
                "image_references_supported": True,
                "image_references_max": 1,
                "instrumental_toggle_supported": True,
                "loopable_toggle_supported": True,
                "bpm_supported": True,
                "musical_key_supported": True,
                "sample_rate_hz_options": [24000, 44100, 48000],
                "sample_rate_hz_default": 44100,
            }
            for m in LOCAL_AUDIO_MODELS
        ]
        return {
            "success": True,
            "models": models,
            "providers": [
                {
                    "provider": "artcraft",
                    "models": [{"model": m["model"]} for m in LOCAL_AUDIO_MODELS],
                }
            ],
        }

    @app.get("/v1/omni_gen/models/mesh")
    async def omni_models_mesh() -> Dict[str, Any]:
        models = [
            {
                "model": m["model"],
                "model_creator": m["model_creator"],
                "full_name": m["full_name"],
                "extra_info_short": m["extra_info_short"],
                "is_disabled": False,
                "text_prompt_supported": True,
                "image_references_supported": True,
                "image_references_max": 4,
                "enable_pbr_supported": True,
                "enable_texture_supported": True,
            }
            for m in LOCAL_MESH_MODELS
        ]
        return {
            "success": True,
            "models": models,
            "providers": [
                {
                    "provider": "artcraft",
                    "models": [{"model": m["model"]} for m in LOCAL_MESH_MODELS],
                }
            ],
        }

    @app.get("/v1/omni_gen/models/splat")
    async def omni_models_splat() -> Dict[str, Any]:
        models = [
            {
                "model": m["model"],
                "model_creator": m["model_creator"],
                "full_name": m["full_name"],
                "extra_info_short": m["extra_info_short"],
                "is_disabled": False,
                "text_prompt_supported": True,
                "image_references_supported": True,
                "image_references_max": 4,
            }
            for m in LOCAL_SPLAT_MODELS
        ]
        return {
            "success": True,
            "models": models,
            "providers": [
                {
                    "provider": "artcraft",
                    "models": [{"model": m["model"]} for m in LOCAL_SPLAT_MODELS],
                }
            ],
        }

    # ── Cost Estimates (always free & unlimited local GPU) ─────────────────

    @app.post("/v1/omni_gen/cost/{modality}")
    @app.post("/v1/generate/{modality}/cost")
    @app.post("/v1/generate/{modality}/cost_estimate")
    async def estimate_cost(modality: str) -> Dict[str, Any]:
        return _zero_cost_response()

    # ── OmniGen & Legacy Generation Endpoints ──────────────────────────────

    @app.post("/v1/omni_gen/generate/image")
    @app.post("/v1/omni_api/generate/image")
    async def omni_generate_image(request: Request) -> Dict[str, Any]:
        body = await request.json()
        batch_count = max(1, min(4, int(body.get("image_batch_count") or body.get("batch_size") or 1)))
        batch_tok = _crockford_token("batch_g_")
        tokens: List[str] = []
        for _ in range(batch_count):
            job = store.create_job(
                inference_category="image_generation",
                model_type=str(body.get("model") or "flux_1_dev"),
                model_title=f"Aither Local ({body.get('model') or 'flux_1_dev'})",
                prompt_text=str(body.get("prompt") or ""),
                batch_token=batch_tok,
            )
            tokens.append(job["job_token"])
            asyncio.create_task(router.execute_image_job(job["job_token"], dict(body)))
        return {
            "success": True,
            "inference_job_token": tokens[0],
            "all_job_tokens": tokens,
            "batch_token": batch_tok,
        }

    @app.post("/v1/omni_gen/generate/video")
    @app.post("/v1/omni_api/generate/video")
    async def omni_generate_video(request: Request) -> Dict[str, Any]:
        body = await request.json()
        job = store.create_job(
            inference_category="video_generation",
            model_type=str(body.get("model") or "wan_3p0"),
            model_title=f"Aither Eusyra Video ({body.get('model') or 'wan_3p0'})",
            prompt_text=str(body.get("prompt") or ""),
        )
        asyncio.create_task(router.execute_video_job(job["job_token"], dict(body)))
        return {
            "success": True,
            "inference_job_token": job["job_token"],
            "all_job_tokens": [job["job_token"]],
        }

    @app.post("/v1/omni_gen/generate/audio")
    @app.post("/v1/omni_api/generate/audio")
    @app.post("/v1/tts/inference")
    async def omni_generate_audio(request: Request) -> Dict[str, Any]:
        body = await request.json()
        is_tts = request.url.path.endswith("/tts/inference")
        if is_tts:
            body["_is_tts"] = True
        job = store.create_job(
            inference_category="audio_generation",
            model_type=str(body.get("model") or ("seed_audio_1p0" if is_tts else "suno_music")),
            model_title="AitherVoice / Eusyra Sound",
            prompt_text=str(body.get("prompt") or body.get("inference_text") or ""),
        )
        asyncio.create_task(router.execute_audio_job(job["job_token"], dict(body)))
        return {
            "success": True,
            "inference_job_token": job["job_token"],
            "all_job_tokens": [job["job_token"]],
        }

    @app.post("/v1/omni_gen/generate/mesh")
    @app.post("/v1/omni_api/generate/mesh")
    async def omni_generate_mesh(request: Request) -> Dict[str, Any]:
        body = await request.json()
        job = store.create_job(
            inference_category="object_generation",
            model_type=str(body.get("model") or "hunyuan_3d_2p1"),
            model_title="Aither Hunyuan3D Local",
            prompt_text=str(body.get("prompt") or ""),
        )
        asyncio.create_task(router.execute_mesh_job(job["job_token"], dict(body)))
        return {
            "success": True,
            "inference_job_token": job["job_token"],
            "all_job_tokens": [job["job_token"]],
        }

    @app.post("/v1/omni_gen/generate/splat")
    @app.post("/v1/omni_api/generate/splat")
    async def omni_generate_splat(request: Request) -> Dict[str, Any]:
        body = await request.json()
        body["_force_op"] = "parallax_bg"
        job = store.create_job(
            inference_category="splat_generation",
            model_type=str(body.get("model") or "marble_1p0"),
            model_title="Aither World / DarkMatter Stage",
            prompt_text=str(body.get("prompt") or ""),
        )
        asyncio.create_task(router.execute_image_job(job["job_token"], dict(body)))
        return {
            "success": True,
            "inference_job_token": job["job_token"],
            "all_job_tokens": [job["job_token"]],
        }

    # Catch-all for ArtCraft's legacy /v1/generate/<modality>/<model_path> routes
    @app.post("/v1/generate/{rest:path}")
    async def legacy_generate(rest: str, request: Request) -> Dict[str, Any]:
        body = await request.json()
        low = rest.lower()
        if "cost" in low:
            return _zero_cost_response()
        if "bg_removal" in low or "remove_background" in low or "remove_image_background" in low:
            body["_force_op"] = "remove_bg"
            job = store.create_job(
                inference_category="background_removal",
                model_type="remove_bg",
                model_title="Aither Remove Background",
                prompt_text="remove background",
            )
            asyncio.create_task(router.execute_image_job(job["job_token"], dict(body)))
            return {"success": True, "inference_job_token": job["job_token"], "all_job_tokens": [job["job_token"]]}
        if low.startswith("video/"):
            job = store.create_job(
                inference_category="video_generation",
                model_type=rest.split("/")[-1],
                model_title=f"Aither Video ({rest.split('/')[-1]})",
                prompt_text=str(body.get("prompt") or ""),
            )
            asyncio.create_task(router.execute_video_job(job["job_token"], dict(body)))
            return {"success": True, "inference_job_token": job["job_token"], "all_job_tokens": [job["job_token"]]}
        if low.startswith("object/"):
            job = store.create_job(
                inference_category="object_generation",
                model_type=rest.split("/")[-1],
                model_title="Aither Hunyuan3D Local",
                prompt_text=str(body.get("prompt") or ""),
            )
            asyncio.create_task(router.execute_mesh_job(job["job_token"], dict(body)))
            return {"success": True, "inference_job_token": job["job_token"], "all_job_tokens": [job["job_token"]]}
        if low.startswith("splat/"):
            body["_force_op"] = "parallax_bg"
            job = store.create_job(
                inference_category="splat_generation",
                model_type=rest.split("/")[-1],
                model_title="Aither World Stage",
                prompt_text=str(body.get("prompt") or ""),
            )
            asyncio.create_task(router.execute_image_job(job["job_token"], dict(body)))
            return {"success": True, "inference_job_token": job["job_token"], "all_job_tokens": [job["job_token"]]}
        if "inpaint" in low:
            body["_force_op"] = "inpaint"
        elif "edit" in low or "angle" in low:
            body["_force_op"] = "edit_instruct"
        job = store.create_job(
            inference_category="image_generation",
            model_type=rest.split("/")[-1],
            model_title=f"Aither Canvas ({rest.split('/')[-1]})",
            prompt_text=str(body.get("prompt") or ""),
        )
        asyncio.create_task(router.execute_image_job(job["job_token"], dict(body)))
        return {"success": True, "inference_job_token": job["job_token"], "all_job_tokens": [job["job_token"]]}

    # ── Jobs & Polling ─────────────────────────────────────────────────────

    @app.get("/v1/jobs/session")
    async def list_session_jobs(
        include_states: Optional[str] = None,
        exclude_states: Optional[str] = None,
    ) -> Dict[str, Any]:
        inc = [s.strip() for s in include_states.split(",") if s.strip()] if include_states else None
        exc = [s.strip() for s in exclude_states.split(",") if s.strip()] if exclude_states else None
        jobs = store.list_jobs(include_states=inc, exclude_states=exc)
        return {"success": True, "jobs": [_serialize_job(cfg, store, j) for j in jobs]}

    @app.get("/v1/jobs/batch")
    async def list_jobs_batch() -> Dict[str, Any]:
        jobs = store.list_jobs()
        return {"success": True, "job_states": [_serialize_job(cfg, store, j) for j in jobs]}

    @app.get("/v1/jobs/job/{job_token}")
    @app.get("/v1/workflows/preview_status/{job_token}")
    async def get_job(job_token: str) -> Dict[str, Any]:
        job = store.get_job(job_token)
        if not job:
            raise HTTPException(status_code=404, detail={"success": False, "message": "Job not found"})
        ser = _serialize_job(cfg, store, job)
        return {"success": True, "state": ser, "data": ser}

    @app.delete("/v1/jobs/job/{job_token}")
    async def delete_job(job_token: str) -> Dict[str, Any]:
        store.delete_job(job_token)
        return {"success": True}

    # ── Media Files, Uploads & Projects ────────────────────────────────────

    async def _handle_upload(
        file: UploadFile,
        *,
        media_type: str,
        media_class: str,
        is_intermediate: bool = False,
        project_type: Optional[str] = None,
        title: Optional[str] = None,
        token: Optional[str] = None,
    ) -> Dict[str, Any]:
        data = await file.read()
        rec = store.save_media_bytes(
            data,
            filename=file.filename or f"upload.{media_type}",
            media_type=media_type,
            media_class=media_class,
            mime_type=file.content_type,
            title=title or file.filename,
            project_type=project_type,
            is_user_upload=not is_intermediate,
            is_intermediate=is_intermediate,
            token=token,
        )
        return {
            "success": True,
            "media_file_token": rec["token"],
            "token": rec["token"],
            "media_file": _serialize_media_file(cfg, rec),
        }

    @app.post("/v1/media_files/upload/image")
    @app.post("/v1/media_files/upload/studio_shot")
    @app.post("/v1/media_files/upload/scene_snapshot")
    async def upload_image(
        file: UploadFile = File(...),
        is_intermediate_system_file: Optional[str] = Form(default=None),
    ) -> Dict[str, Any]:
        inter = str(is_intermediate_system_file or "").lower() in {"1", "true", "yes"}
        return await _handle_upload(file, media_type="image", media_class="image", is_intermediate=inter)

    @app.post("/v1/media_files/upload/new_video")
    async def upload_video(file: UploadFile = File(...)) -> Dict[str, Any]:
        return await _handle_upload(file, media_type="video", media_class="video")

    @app.post("/v1/media_files/upload/audio")
    async def upload_audio(file: UploadFile = File(...)) -> Dict[str, Any]:
        return await _handle_upload(file, media_type="audio", media_class="audio")

    @app.post("/v1/media_files/upload/new_engine_asset")
    @app.post("/v1/media_files/upload/spz")
    @app.post("/v1/media_files/upload/pmx")
    async def upload_3d_asset(file: UploadFile = File(...)) -> Dict[str, Any]:
        ext = Path(file.filename or "asset.glb").suffix.lower().lstrip(".")
        mtype = ext if ext in {"glb", "gltf", "fbx", "bvh", "mmd"} else "glb"
        return await _handle_upload(file, media_type=mtype, media_class="prop")

    @app.post("/v1/media_files/upload/new_scene")
    async def upload_new_scene(file: UploadFile = File(...)) -> Dict[str, Any]:
        return await _handle_upload(file, media_type="scene", media_class="scene", project_type="scene_3d")

    @app.post("/v1/media_files/upload/saved_scene/{media_token}")
    async def upload_saved_scene(media_token: str, file: UploadFile = File(...)) -> Dict[str, Any]:
        return await _handle_upload(
            file, media_type="scene", media_class="scene", project_type="scene_3d", token=media_token
        )

    @app.post("/v1/media_files/upload/project/{project_type}/new")
    async def upload_project_new(
        project_type: str,
        file: UploadFile = File(...),
        title: Optional[str] = Form(default=None),
    ) -> Dict[str, Any]:
        return await _handle_upload(
            file, media_type="scene_json", media_class="project", project_type=project_type, title=title
        )

    @app.post("/v1/media_files/upload/project/{project_type}/update/{media_token}")
    async def upload_project_update(
        project_type: str,
        media_token: str,
        file: UploadFile = File(...),
        title: Optional[str] = Form(default=None),
    ) -> Dict[str, Any]:
        return await _handle_upload(
            file,
            media_type="scene_json",
            media_class="project",
            project_type=project_type,
            title=title,
            token=media_token,
        )

    @app.get("/v1/media_files/file/{media_token}")
    async def get_media_file(media_token: str) -> Dict[str, Any]:
        rec = store.get_media(media_token)
        if not rec:
            raise HTTPException(status_code=404, detail={"success": False, "message": "Media file not found"})
        ser = _serialize_media_file(cfg, rec)
        return {"success": True, "media_file": ser}

    @app.delete("/v1/media_files/file/{media_token}")
    async def delete_media_file(media_token: str) -> Dict[str, Any]:
        store.delete_media(media_token)
        return {"success": True}

    @app.get("/v1/media_files/batch")
    async def list_media_batch(tokens: List[str] = Query(default=[])) -> Dict[str, Any]:
        files = []
        for t in tokens:
            rec = store.get_media(t)
            if rec:
                files.append(_serialize_media_file(cfg, rec))
        return {"success": True, "media_files": files}

    @app.get("/v1/media_files/batch/{batch_token}")
    async def list_media_by_batch_token(batch_token: str) -> Dict[str, Any]:
        with store._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM media_files WHERE batch_token=? ORDER BY created_at DESC", (batch_token,)
            ).fetchall()
        return {"success": True, "media_files": [_serialize_media_file(cfg, dict(r)) for r in rows]}

    @app.get("/v1/media_files/list")
    @app.get("/v1/media_files/list_featured")
    @app.get("/v1/media_files/list/user/{username}")
    @app.get("/v1/media_files/search_featured")
    @app.get("/v1/media_files/search_session")
    async def list_media_files(
        username: Optional[str] = None,
        search_term: Optional[str] = None,
        filter_media_classes: Optional[List[str]] = Query(default=None),
        filter_media_type: Optional[List[str]] = Query(default=None),
        page_size: int = 50,
    ) -> Dict[str, Any]:
        await router.import_eusyra_media_catalog()
        items = store.list_media(
            media_classes=filter_media_classes,
            media_types=filter_media_type,
            search=search_term,
            limit=max(1, min(200, page_size)),
        )
        return {
            "success": True,
            "media_files": [_serialize_media_file(cfg, r) for r in items],
            "cursor_next": None,
            "cursor_previous": None,
        }

    @app.get("/v1/media_files/mesh/list")
    async def list_meshes(page_size: int = 50) -> Dict[str, Any]:
        items = store.list_media(media_classes=["prop"], limit=page_size)
        return {
            "success": True,
            "media_files": [_serialize_media_file(cfg, r) for r in items],
            "cursor_next": None,
            "cursor_previous": None,
        }

    @app.get("/v1/media_files/splat/list")
    async def list_splats(page_size: int = 50) -> Dict[str, Any]:
        items = store.list_media(media_classes=["scene"], limit=page_size)
        return {
            "success": True,
            "media_files": [_serialize_media_file(cfg, r) for r in items],
            "cursor_next": None,
            "cursor_previous": None,
        }

    @app.get("/v1/media_files/project/list")
    async def list_projects(filter_project_type: Optional[str] = None, page_size: int = 50) -> Dict[str, Any]:
        items = store.list_media(media_classes=["project"], project_type=filter_project_type, limit=page_size)
        return {
            "success": True,
            "media_files": [_serialize_media_file(cfg, r) for r in items],
            "cursor_next": None,
            "cursor_previous": None,
        }

    @app.post("/v1/media_files/rename/{media_token}")
    async def rename_media(media_token: str, request: Request) -> Dict[str, Any]:
        body = await request.json()
        title = body.get("title") or body.get("new_title") or body.get("name")
        rec = store.update_media_fields(media_token, title=title)
        if not rec:
            raise HTTPException(status_code=404, detail={"success": False, "message": "Not found"})
        return {"success": True, "media_file": _serialize_media_file(cfg, rec)}

    @app.post("/v1/media_files/visibility/{media_token}")
    async def visibility_media(media_token: str, request: Request) -> Dict[str, Any]:
        body = await request.json()
        vis = body.get("visibility") or "private"
        store.update_media_fields(media_token, visibility=vis)
        return {"success": True}

    @app.post("/v1/media_files/cover_image/{media_token}")
    async def cover_image_media(media_token: str) -> Dict[str, Any]:
        return {"success": True}

    # ── Folders ────────────────────────────────────────────────────────────

    def _serialize_folder(row: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "token": row["token"],
            "name": row["name"],
            "color_code": row["color_code"],
            "is_starred": bool(row["starred"]),
            "maybe_cover_image": None,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @app.get("/v1/folders/list_all")
    async def folders_list_all() -> Dict[str, Any]:
        with store._conn() as conn:
            rows = conn.execute("SELECT * FROM folders ORDER BY starred DESC, name COLLATE NOCASE").fetchall()
        return {"success": True, "folders": [_serialize_folder(dict(r)) for r in rows]}

    @app.post("/v1/folders/create")
    async def folder_create(request: Request) -> Dict[str, Any]:
        body = await request.json()
        tok = _crockford_token("folder_")
        name = str(body.get("name") or "New Folder").strip()[:80]
        color = str(body.get("color_code") or "#A855F7")
        now = _now_iso()
        with store._conn() as conn:
            conn.execute(
                "INSERT INTO folders(token, name, color_code, starred, parent_token, created_at, updated_at) "
                "VALUES (?,?,?,0,?,?,?)",
                (tok, name, color, body.get("parent_folder_token"), now, now),
            )
            row = conn.execute("SELECT * FROM folders WHERE token=?", (tok,)).fetchone()
        return {"success": True, "folder": _serialize_folder(dict(row))}

    @app.get("/v1/folders/folder/{folder_token}")
    async def folder_get(folder_token: str) -> Dict[str, Any]:
        with store._conn() as conn:
            row = conn.execute("SELECT * FROM folders WHERE token=?", (folder_token,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail={"success": False, "message": "Folder not found"})
        return {"success": True, "folder": _serialize_folder(dict(row))}

    @app.delete("/v1/folders/folder/{folder_token}")
    async def folder_delete(folder_token: str) -> Dict[str, Any]:
        with store._conn() as conn:
            conn.execute("DELETE FROM folder_media WHERE folder_token=?", (folder_token,))
            conn.execute("DELETE FROM folders WHERE token=?", (folder_token,))
        return {"success": True}

    @app.post("/v1/folders/folder/{folder_token}/{action}")
    async def folder_action(folder_token: str, action: str, request: Request) -> Dict[str, Any]:
        body = await request.json()
        now = _now_iso()
        with store._conn() as conn:
            if action == "rename":
                conn.execute(
                    "UPDATE folders SET name=?, updated_at=? WHERE token=?",
                    (str(body.get("name") or "Folder"), now, folder_token),
                )
            elif action == "color_code":
                conn.execute(
                    "UPDATE folders SET color_code=?, updated_at=? WHERE token=?",
                    (str(body.get("color_code") or "#A855F7"), now, folder_token),
                )
            elif action == "star":
                conn.execute(
                    "UPDATE folders SET starred=?, updated_at=? WHERE token=?",
                    (1 if body.get("starred", True) else 0, now, folder_token),
                )
        return {"success": True}

    @app.get("/v1/folders/media_files/{folder_token}")
    async def folder_media_list(folder_token: str) -> Dict[str, Any]:
        if folder_token == EUSYRA_VIRTUAL_FOLDER_TOKEN:
            await router.import_eusyra_media_catalog()
        with store._conn() as conn:
            rows = conn.execute(
                "SELECT m.* FROM media_files m INNER JOIN folder_media fm ON m.token = fm.media_token "
                "WHERE fm.folder_token=? ORDER BY fm.added_at DESC",
                (folder_token,),
            ).fetchall()
        return {
            "success": True,
            "media_files": [_serialize_media_file(cfg, dict(r)) for r in rows],
            "cursor_next": None,
            "cursor_previous": None,
        }

    @app.get("/v1/folders/media_files_without_folder")
    async def folder_media_unassigned() -> Dict[str, Any]:
        with store._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM media_files WHERE is_intermediate=0 AND token NOT IN "
                "(SELECT media_token FROM folder_media) ORDER BY created_at DESC LIMIT 100"
            ).fetchall()
        return {
            "success": True,
            "media_files": [_serialize_media_file(cfg, dict(r)) for r in rows],
            "cursor_next": None,
            "cursor_previous": None,
        }

    @app.post("/v1/folders/media_files/{folder_token}/bulk_add")
    @app.post("/v1/folders/media_files/{folder_token}/bulk_move")
    async def folder_media_bulk_add(folder_token: str, request: Request) -> Dict[str, Any]:
        body = await request.json()
        tokens = body.get("media_file_tokens") or body.get("tokens") or []
        for t in tokens:
            store.add_media_to_folder(folder_token, str(t))
        return {"success": True}

    @app.post("/v1/folders/media_files/{folder_token}/bulk_remove")
    async def folder_media_bulk_remove(folder_token: str, request: Request) -> Dict[str, Any]:
        body = await request.json()
        tokens = body.get("media_file_tokens") or body.get("tokens") or []
        with store._conn() as conn:
            for t in tokens:
                conn.execute(
                    "DELETE FROM folder_media WHERE folder_token=? AND media_token=?",
                    (folder_token, str(t)),
                )
        return {"success": True}

    @app.get("/v1/folders/subfolders/{folder_token}")
    async def folder_subfolders(folder_token: str) -> Dict[str, Any]:
        with store._conn() as conn:
            rows = conn.execute("SELECT * FROM folders WHERE parent_token=?", (folder_token,)).fetchall()
        return {"success": True, "folders": [_serialize_folder(dict(r)) for r in rows]}

    # ── Characters (bidirectional with Eusyra Studio) ──────────────────────

    def _serialize_character(row: Dict[str, Any]) -> Dict[str, Any]:
        media = store.get_media(row["image_media_token"])
        return {
            "token": row["token"],
            "name": row["name"],
            "description": row["description"],
            "image_media_token": row["image_media_token"],
            "media_links": _media_links(cfg, media) if media else None,
            "model": row["model"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @app.post("/v1/character/create")
    async def character_create(request: Request) -> Dict[str, Any]:
        body = await request.json()
        ctok = _crockford_token("character_")
        name = str(body.get("character_name") or "Character").strip()[:80]
        desc = str(body.get("character_description") or "").strip()
        img_tok = str(body.get("image_media_token") or "")
        now = _now_iso()
        with store._conn() as conn:
            conn.execute(
                "INSERT INTO characters(token, name, description, image_media_token, model, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (ctok, name, desc, img_tok, str(body.get("model") or "aither_local"), now, now),
            )
        eusyra_cid = await router.sync_character_to_eusyra(ctok, name, img_tok)
        job = store.create_job(
            inference_category="character_generation",
            model_type="aither_local",
            model_title="Aither Character Registry",
            prompt_text=name,
        )
        store.update_job(
            job["job_token"],
            status="complete_success",
            progress=100,
            extra_status="Synced to Eusyra Studio" if eusyra_cid else "Saved locally",
            result_media_token=img_tok or None,
            completed=True,
        )
        return {
            "success": True,
            "character_token": ctok,
            "eusyra_character_id": eusyra_cid,
            "inference_job_token": job["job_token"],
        }

    @app.post("/v1/character/edit")
    async def character_edit(request: Request) -> Dict[str, Any]:
        body = await request.json()
        tok = str(body.get("token") or "")
        now = _now_iso()
        with store._conn() as conn:
            if body.get("updated_name"):
                conn.execute("UPDATE characters SET name=?, updated_at=? WHERE token=?", (body["updated_name"], now, tok))
            if body.get("updated_description") is not None:
                conn.execute("UPDATE characters SET description=?, updated_at=? WHERE token=?", (body["updated_description"], now, tok))
        return {"success": True}

    @app.get("/v1/characters/session")
    async def characters_session() -> Dict[str, Any]:
        await router.import_eusyra_characters()
        with store._conn() as conn:
            rows = conn.execute("SELECT * FROM characters ORDER BY created_at DESC").fetchall()
        return {"success": True, "characters": [_serialize_character(dict(r)) for r in rows]}

    @app.get("/v1/character/{character_token}")
    async def character_get(character_token: str) -> Dict[str, Any]:
        with store._conn() as conn:
            row = conn.execute("SELECT * FROM characters WHERE token=?", (character_token,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail={"success": False, "message": "Character not found"})
        return {"success": True, "character": _serialize_character(dict(row))}

    @app.delete("/v1/character/{character_token}")
    async def character_delete(character_token: str) -> Dict[str, Any]:
        with store._conn() as conn:
            conn.execute("DELETE FROM characters WHERE token=?", (character_token,))
        return {"success": True}

    # ── Prompts ────────────────────────────────────────────────────────────

    @app.post("/v1/prompts/create")
    async def prompt_create(request: Request) -> Dict[str, Any]:
        body = await request.json()
        text = str(body.get("prompt_text") or body.get("prompt") or "")
        neg = body.get("negative_prompt")
        rec = store.create_prompt(text, neg)
        return {"success": True, "prompt_token": rec["token"], "prompt": rec}

    @app.get("/v1/prompt/batch")
    async def prompt_batch(tokens: List[str] = Query(default=[])) -> Dict[str, Any]:
        return {"success": True, "prompts": store.get_prompts(tokens)}

    @app.get("/v1/prompts/{prompt_token}")
    async def prompt_get(prompt_token: str) -> Dict[str, Any]:
        rows = store.get_prompts([prompt_token])
        if not rows:
            raise HTTPException(status_code=404, detail={"success": False, "message": "Prompt not found"})
        return {"success": True, "prompt": rows[0]}

    # ── Local Media & CDN-Compatible Asset Serving ─────────────────────────

    @app.get("/media/{media_token}/{filename:path}")
    @app.get("/cdn-cgi/image/{opts:path}/media/{media_token}/{filename:path}")
    async def serve_media(media_token: str, filename: str, opts: str = "") -> Response:
        disk = store.media_disk_path(media_token)
        rec = store.get_media(media_token)
        if not disk or not rec:
            raise HTTPException(status_code=404, detail="Media not found")
        return FileResponse(
            path=disk,
            media_type=rec["mime_type"],
            headers={"Cache-Control": "public, max-age=3600"},
        )

    # ── MCP (Streamable HTTP JSON-RPC 2.0) + WebMCP Surface ────────────────

    _MCP_PROTOCOL_VERSION = "2025-03-26"
    _ARTCRAFT_MCP_TOOLS: List[Dict[str, Any]] = [
        {
            "name": "artcraft_status",
            "description": "Probe local ArtCraft bridge and connected AitherOS creative backends (Iris, ComfyUI, Eusyra, AitherOne).",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "artcraft_list_models",
            "description": "List available local ArtCraft generation models by modality (image, video, audio, mesh, splat, or all).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "modality": {
                        "type": "string",
                        "enum": ["all", "image", "video", "audio", "mesh", "splat"],
                        "default": "all",
                    }
                },
            },
        },
        {
            "name": "artcraft_enhance_prompt",
            "description": "Enhance a raw creative prompt into a richer local ArtCraft / Iris generation prompt.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "prompt": {"type": "string", "description": "Creative prompt to enhance."},
                },
                "required": ["prompt"],
            },
        },
        {
            "name": "artcraft_generate_image",
            "description": "Generate an image locally via ArtCraft -> Iris / MediaForge / ComfyUI, optionally syncing directly to AitherOne.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "prompt": {"type": "string", "description": "Image generation prompt."},
                    "model": {"type": "string", "default": "flux_1_dev", "description": "Local model id (e.g. flux_1_dev, flux_1_schnell, flux_pro_1p1)."},
                    "aspect_ratio": {"type": "string", "default": "wide_sixteen_by_nine"},
                    "enhance": {"type": "boolean", "default": False},
                    "wait_seconds": {"type": "number", "default": 90.0},
                    "sync_aitherone": {"type": "boolean", "default": False},
                    "workspace_id": {"type": "string", "default": "aitherium"},
                    "target": {"type": "string", "default": "strata"},
                },
                "required": ["prompt"],
            },
        },
        {
            "name": "artcraft_gallery",
            "description": "List generated local ArtCraft media assets (images, videos, audio, 3D meshes).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "media_class": {"type": "string", "description": "Optional filter: image, video, audio, mesh, splat."},
                    "limit": {"type": "integer", "default": 20},
                    "sync_eusyra": {"type": "boolean", "default": False},
                },
            },
        },
        {
            "name": "artcraft_get_job",
            "description": "Check the status and output media URL of an ArtCraft generation job.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "job_token": {"type": "string", "description": "ArtCraft job token."},
                },
                "required": ["job_token"],
            },
        },
        {
            "name": "artcraft_send_to_aitherone",
            "description": "Push a generated ArtCraft media asset directly into local AitherOne (:8224).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "media_token": {"type": "string", "description": "Media token from artcraft_generate_image or artcraft_gallery."},
                    "workspace_id": {"type": "string", "default": "aitherium"},
                    "target": {"type": "string", "default": "strata"},
                    "title": {"type": "string", "description": "Optional display title in AitherOne."},
                },
                "required": ["media_token"],
            },
        },
        {
            "name": "artcraft_send_to_eusyra",
            "description": "Push a generated ArtCraft media asset to Eusyra Studio (:8765), optionally creating a shot.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "media_token": {"type": "string"},
                    "create_shot": {"type": "boolean", "default": False},
                    "mode": {"type": "string", "default": "i2v"},
                    "prompt": {"type": "string"},
                    "quality": {"type": "string", "default": "draft"},
                },
                "required": ["media_token"],
            },
        },
    ]

    async def _call_artcraft_mcp_tool(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        args = arguments if isinstance(arguments, dict) else {}
        if name == "artcraft_status":
            return await aither_status()
        if name == "artcraft_list_models":
            mod = str(args.get("modality") or "all").lower()
            catalog = {
                "image": LOCAL_IMAGE_MODELS,
                "video": LOCAL_VIDEO_MODELS,
                "audio": LOCAL_AUDIO_MODELS,
                "mesh": LOCAL_MESH_MODELS,
                "splat": LOCAL_SPLAT_MODELS,
            }
            if mod in catalog:
                return {"ok": True, "modality": mod, "models": catalog[mod]}
            return {"ok": True, "modality": "all", "models": catalog}
        if name == "artcraft_enhance_prompt":
            prompt = str(args.get("prompt") or "").strip()
            enhanced = await router.enhance_prompt(prompt) if prompt else ""
            return {"ok": True, "prompt": prompt, "enhanced_prompt": enhanced}
        if name == "artcraft_generate_image":
            prompt = str(args.get("prompt") or "").strip()
            if not prompt:
                return {"ok": False, "error": "prompt is required"}
            model = str(args.get("model") or "flux_1_dev")
            aspect = str(args.get("aspect_ratio") or "wide_sixteen_by_nine")
            wait_s = max(0.0, min(180.0, float(args.get("wait_seconds", 90.0))))
            if args.get("enhance"):
                prompt = await router.enhance_prompt(prompt)
            job = store.create_job(
                inference_category="image_generation",
                model_type=model,
                model_title=f"Aither Local ({model})",
                prompt_text=prompt,
            )
            req_payload = dict(args)
            req_payload["prompt"] = prompt
            req_payload["model"] = model
            req_payload["aspect_ratio"] = aspect
            task = asyncio.create_task(router.execute_image_job(job["job_token"], req_payload))
            if wait_s > 0:
                try:
                    await asyncio.wait_for(asyncio.shield(task), timeout=wait_s)
                except asyncio.TimeoutError:
                    pass
            cur = store.get_job(job["job_token"]) or job
            media_rec = store.get_media(cur["result_media_token"]) if cur.get("result_media_token") else None
            resp: Dict[str, Any] = {
                "ok": cur["status"] != "complete_failure",
                "job_token": cur["job_token"],
                "status": cur["status"],
                "progress": cur.get("progress", 0),
                "extra_status": cur.get("extra_status"),
                "error": cur.get("failure_message"),
                "prompt": prompt,
                "model": model,
            }
            if media_rec:
                resp["media_token"] = media_rec["token"]
                resp["media_url"] = f"{cfg.public_base}{media_rec['rel_path']}"
                resp["filename"] = media_rec["filename"]
                resp["mime_type"] = media_rec["mime_type"]
                resp["eusyra_media_id"] = media_rec.get("eusyra_media_id")
                if args.get("sync_aitherone"):
                    resp["aitherone"] = await router.sync_to_aitherone(
                        media_rec,
                        workspace=str(args.get("workspace_id") or "aitherium"),
                        target=str(args.get("target") or "strata"),
                    )
            return resp
        if name == "artcraft_gallery":
            return await aither_gallery(
                media_class=args.get("media_class"),
                limit=int(args.get("limit", 20)),
                sync_eusyra=bool(args.get("sync_eusyra", False)),
            )
        if name == "artcraft_get_job":
            jt = str(args.get("job_token") or "").strip()
            cur = store.get_job(jt)
            if not cur:
                return {"ok": False, "error": f"job not found: {jt}"}
            media_rec = store.get_media(cur["result_media_token"]) if cur.get("result_media_token") else None
            out = dict(cur)
            if media_rec:
                out["media_token"] = media_rec["token"]
                out["media_url"] = f"{cfg.public_base}{media_rec['rel_path']}"
            return {"ok": True, "job": out}
        if name == "artcraft_send_to_aitherone":
            mt = str(args.get("media_token") or "").strip()
            rec = store.get_media(mt)
            if not rec:
                return {"ok": False, "error": f"media file not found: {mt}"}
            res = await router.sync_to_aitherone(
                rec,
                workspace=str(args.get("workspace_id") or args.get("workspace") or "aitherium"),
                target=str(args.get("target") or "strata"),
                title=args.get("title"),
            )
            return {"ok": bool(res.get("ok")), "media_token": mt, "aitherone": res, "aitherone_url": cfg.aitherone_url}
        if name == "artcraft_send_to_eusyra":
            mt = str(args.get("media_token") or "").strip()
            rec = store.get_media(mt)
            if not rec:
                return {"ok": False, "error": f"media file not found: {mt}"}
            eid = rec.get("eusyra_media_id") or await router.sync_to_eusyra(rec)
            return {
                "ok": bool(eid),
                "media_token": mt,
                "eusyra_media_id": eid,
                "eusyra_media_url": f"{cfg.eusyra_url}/api/media/{eid}" if eid else None,
            }
        raise ValueError(f"Unknown ArtCraft MCP tool: {name}")

    @app.get("/mcp")
    async def mcp_info() -> Dict[str, Any]:
        return {
            "ok": True,
            "name": "aither-artcraft-bridge",
            "version": "1.1.0",
            "transport": "streamable-http",
            "protocolVersion": _MCP_PROTOCOL_VERSION,
            "tools_count": len(_ARTCRAFT_MCP_TOOLS),
            "tools": [t["name"] for t in _ARTCRAFT_MCP_TOOLS],
            "webmcp_url": f"{cfg.public_base}/webmcp.js",
        }

    @app.post("/mcp")
    async def mcp_endpoint(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:  # noqa: BLE001
            return JSONResponse(
                status_code=400,
                content={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
            )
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
                        "capabilities": {"tools": {"listChanged": False}, "resources": {"listChanged": False}},
                        "serverInfo": {"name": "aither-artcraft-bridge", "version": "1.1.0"},
                    },
                }
            )
        if method in ("notifications/initialized", "initialized"):
            return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "result": {}})
        if method == "ping":
            return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "result": {"ok": True}})
        if method == "tools/list":
            return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "result": {"tools": _ARTCRAFT_MCP_TOOLS}})
        if method == "resources/list":
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {
                        "resources": [
                            {"uri": "artcraft://status", "name": "ArtCraft Bridge Status", "mimeType": "application/json"},
                            {"uri": "artcraft://gallery", "name": "ArtCraft Local Gallery", "mimeType": "application/json"},
                        ]
                    },
                }
            )
        if method == "resources/read":
            uri = str(params.get("uri") or "")
            if uri == "artcraft://status":
                data = await aither_status()
            elif uri == "artcraft://gallery":
                data = await aither_gallery(limit=30, sync_eusyra=False)
            else:
                return JSONResponse(
                    {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32602, "message": f"Unknown resource: {uri}"}}
                )
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {"contents": [{"uri": uri, "mimeType": "application/json", "text": json.dumps(data)}]},
                }
            )
        if method == "tools/call":
            tname = str(params.get("name") or "")
            targs = params.get("arguments") or {}
            try:
                res = await _call_artcraft_mcp_tool(tname, targs)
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
                return JSONResponse(
                    {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32602, "message": str(exc)}}
                )
            except Exception as exc:  # noqa: BLE001
                return JSONResponse(
                    {
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "result": {
                            "content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(exc)})}],
                            "isError": True,
                        },
                    }
                )
        return JSONResponse(
            {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
        )

    @app.get("/webmcp.js")
    async def artcraft_webmcp_js() -> Response:
        specs_json = json.dumps(_ARTCRAFT_MCP_TOOLS)
        js = f"""/* ArtCraft Local Bridge WebMCP — registers ArtCraft tools on navigator.modelContext / document.modelContext */
(function () {{
  var TOOLS = {specs_json};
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
    TOOLS.forEach(function (t) {{
      try {{
        var def = {{
          name: t.name,
          description: t.description,
          inputSchema: t.inputSchema,
          execute: function (input) {{ return callMcp(t.name, input); }}
        }};
        if (controller) mc.registerTool(def, {{ signal: controller.signal }});
        else mc.registerTool(def);
      }} catch (_e) {{}}
    }});
    window.__aitherArtCraftWebMCP = {{ registered: TOOLS.map(function (t) {{ return t.name; }}), call: callMcp }};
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

    @app.get("/studio")
    async def artcraft_webmcp_studio() -> Response:
        html = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>ArtCraft Local Bridge · MCP + WebMCP</title>
<style>body{background:#090b10;color:#e6edf7;font-family:system-ui,sans-serif;margin:24px}code{background:#141925;padding:2px 6px;border-radius:4px}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:12px;margin-top:16px}.card{background:#121722;border:1px solid #222b3d;border-radius:10px;padding:10px}.card img{width:100%;border-radius:6px}</style>
<script src="/webmcp.js" defer></script></head>
<body><h1>ArtCraft Sovereign Local Bridge</h1>
<p>MCP: <code>POST /mcp</code> · WebMCP: <code>/webmcp.js</code> (registered on <code>navigator.modelContext</code>)</p>
<pre id="status">Loading status…</pre><div id="gallery" class="grid"></div>
<script>
fetch('/v1/aither/status').then(r=>r.json()).then(d=>{document.getElementById('status').textContent=JSON.stringify(d,null,2);});
fetch('/v1/aither/gallery?limit=12&sync_eusyra=false').then(r=>r.json()).then(d=>{
  const g=document.getElementById('gallery');
  (d.items||[]).forEach(it=>{
    const el=document.createElement('div'); el.className='card';
    el.innerHTML=`${it.media_class==='image'?`<img src="${it.url}" alt="">`:''}<div><b>${it.title||it.filename}</b></div><small>${it.token}</small>`;
    g.appendChild(el);
  });
});
</script></body></html>"""
        return Response(content=html, media_type="text/html; charset=utf-8")

    return app


def write_artcraft_env_config(
    artcraft_root: Optional[Path] = None,
    port: int = DEFAULT_BRIDGE_PORT,
) -> Path:
    """Write ~/Artcraft/settings/env_configs.json pointing ArtCraft at the local Aither bridge."""
    root = artcraft_root or (Path.home() / "Artcraft")
    settings_dir = root / "settings"
    settings_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = settings_dir / "env_configs.json"
    payload = {
        "version": "1",
        "storyteller_host": "localhost",
        "storyteller_port": int(port),
    }
    cfg_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return cfg_path


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="AitherOS ArtCraft Local AI Bridge")
    parser.add_argument("--host", default=os.environ.get("AITHER_ARTCRAFT_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("AITHER_ARTCRAFT_PORT", str(DEFAULT_BRIDGE_PORT))))
    parser.add_argument(
        "--write-artcraft-env",
        action="store_true",
        help="Write ~/Artcraft/settings/env_configs.json pointing at this local bridge and exit",
    )
    args = parser.parse_args(argv)

    if args.write_artcraft_env:
        written = write_artcraft_env_config(port=args.port)
        print(f"Wrote {written}")
        return

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    cfg = BridgeConfig()
    cfg.host = args.host
    cfg.port = args.port
    cfg.public_base = (os.environ.get("AITHER_ARTCRAFT_PUBLIC_BASE") or f"http://localhost:{args.port}").rstrip("/")
    app = create_app(cfg)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
