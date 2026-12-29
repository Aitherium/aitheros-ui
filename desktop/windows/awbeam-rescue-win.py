#!/usr/bin/env python3
"""awbeam-rescue-win — Windows AitherMesh CPU-Capture Rescue Viewer & Remote Bridge (:9449).

Windows parity counterpart to Linux `awnix-remote` (`desktop/linux/awnix-remote`).
Designed specifically as a zero-NVENC, zero-D3D11 rescue transport: when an RTX GPU
hits an `nvlddmkm` TDR (Event 153) and deadlocks Sunshine NVENC, this service keeps
capturing via CPU GDI BitBlt / Pillow and serves the Aitherium Obsidian viewer over
AitherMesh (`127.0.0.1` + `100.64.x.x` ONLY — never `0.0.0.0`).

CLI:
  python awbeam-rescue-win.py serve [--port 9449]
  python awbeam-rescue-win.py status
  python awbeam-rescue-win.py --self-test
"""
from __future__ import annotations

import argparse
import http.server
import io
import json
import os
import secrets
import socket
import socketserver
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PORT = int(os.environ.get("AWNIX_REMOTE_PORT", "9449"))
_NVENC_CODEC_BITS = 0x000200 | 0x010000 | 0x020000
_ASSIST_LOCK = threading.Lock()
_ACTIVE_ASSIST: Optional[Dict[str, Any]] = None


def detect_mesh_ip() -> str:
    """Return local Tailscale/AitherMesh 100.64.x.x IPv4 address if present, else ''."""
    ts_bins = ["tailscale"]
    if os.name == "nt":
        ts_bins.append(r"C:\Program Files\Tailscale\tailscale.exe")
    for ts_bin in ts_bins:
        try:
            p = subprocess.run(
                [ts_bin, "ip", "-4"],
                capture_output=True, text=True, timeout=2.5, check=False,
            )
            if p.returncode == 0:
                for ln in p.stdout.splitlines():
                    ip = ln.strip()
                    if ip.startswith("100."):
                        return ip
        except (OSError, subprocess.SubprocessError):
            continue
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip.startswith("100."):
                return ip
    except OSError:
        pass
    return ""


def parse_sunshine_serverinfo(xml_text: str) -> Optional[Dict[str, Any]]:
    if not xml_text or "<root" not in xml_text:
        return None
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError:
        return None

    def _txt(tag: str) -> str:
        el = root.find(tag)
        return (el.text or "").strip() if el is not None else ""

    raw_mask = _txt("ServerCodecModeSupport")
    try:
        mask = int(raw_mask) if raw_mask else 0
    except ValueError:
        mask = 0
    return {
        "hostname": _txt("hostname"),
        "state": _txt("state"),
        "currentgame": _txt("currentgame"),
        "codec_mask": mask,
        "nvenc_capable": bool(mask & _NVENC_CODEC_BITS),
    }


def probe_sunshine_local(port: int = 47989) -> Optional[Dict[str, Any]]:
    for host in ("127.0.0.1", detect_mesh_ip()):
        if not host:
            continue
        try:
            req = urllib.request.Request(f"http://{host}:{port}/serverinfo", headers={"User-Agent": "awbeam-rescue-win/0.1"})
            with urllib.request.urlopen(req, timeout=1.2) as resp:
                if resp.status == 200:
                    return parse_sunshine_serverinfo(resp.read().decode("utf-8", errors="replace"))
        except (OSError, urllib.error.URLError, ValueError):
            continue
    return None


def read_gpu_guard_state() -> Optional[Dict[str, Any]]:
    cands = []
    for env_k, sub in (
        ("AWDESK_LIBRARY_HOST", "Data/compute/host_vram/state.json"),
        ("AITHER_LIBRARY_DIR", "Data/compute/host_vram/state.json"),
        ("AITHER_LIBRARY", "Data/compute/host_vram/state.json"),
        ("AITHER_DATA_DIR", "Library/Data/compute/host_vram/state.json"),
        ("AITHEROS_DATA", "Library/Data/compute/host_vram/state.json"),
        ("AITHEROS_DATA", "compute/host_vram/state.json"),
    ):
        val = (os.environ.get(env_k) or "").strip()
        if val:
            cands.append(Path(val).expanduser() / sub)
    cands.append(Path.home() / ".aither" / "library" / "Data" / "compute" / "host_vram" / "state.json")
    cands.append(Path.home() / ".aither" / "compute" / "host_vram" / "state.json")
    for cand in cands:
        try:
            if cand.is_file():
                doc = json.loads(cand.read_text(encoding="utf-8"))
                return (doc.get("report") or {}).get("attribution")
        except (OSError, ValueError):
            continue
    return None


def get_active_assist() -> Optional[Dict[str, Any]]:
    global _ACTIVE_ASSIST
    with _ASSIST_LOCK:
        if _ACTIVE_ASSIST is None:
            return None
        if time.time() >= float(_ACTIVE_ASSIST.get("expires_at", 0.0)):
            _ACTIVE_ASSIST = None
            return None
        rec = dict(_ACTIVE_ASSIST)
        rec["remaining_seconds"] = max(0, int(rec["expires_at"] - time.time()))
        return rec


def grant_assist(*, mode: str = "view_only", ttl_seconds: int = 900, issue: str = "") -> Dict[str, Any]:
    global _ACTIVE_ASSIST
    norm_mode = "control" if str(mode).lower() in ("control", "interactive") else "view_only"
    ttl = max(60, min(int(ttl_seconds or 900), 7200))
    now = time.time()
    rec = {
        "ok": True,
        "grant_id": f"asst_{secrets.token_hex(6)}",
        "mode": norm_mode,
        "issue": str(issue or "")[:240],
        "granted_at": now,
        "expires_at": now + ttl,
        "ttl_seconds": ttl,
        "remaining_seconds": ttl,
    }
    with _ASSIST_LOCK:
        _ACTIVE_ASSIST = rec
    return dict(rec)


def revoke_assist() -> Dict[str, Any]:
    global _ACTIVE_ASSIST
    with _ASSIST_LOCK:
        had = _ACTIVE_ASSIST is not None
        _ACTIVE_ASSIST = None
    return {"ok": True, "revoked": had}


def capture_screen_jpeg(quality: int = 68, max_width: int = 1600) -> Optional[bytes]:
    """Capture desktop via CPU GDI (Pillow ImageGrab) — zero D3D11/NVENC dependency."""
    try:
        from PIL import ImageGrab  # type: ignore
    except Exception:
        return None
    try:
        img = ImageGrab.grab(all_screens=False)
        if img.width > max_width:
            ratio = max_width / float(img.width)
            img = img.resize((max_width, max(1, int(img.height * ratio))))
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=max(30, min(92, int(quality))))
        return buf.getvalue()
    except Exception:
        return None


def dispatch_windows_input(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Dispatch mouse click or keystroke on Windows when control assist is active."""
    if os.name != "nt":
        return {"ok": False, "error": "windows_input_unavailable_off_nt"}
    import ctypes  # noqa: PLC0415

    kind = str(payload.get("type") or "").lower()
    user32 = ctypes.windll.user32
    if kind == "click":
        x_norm = float(payload.get("x", 0.5))
        y_norm = float(payload.get("y", 0.5))
        sw = user32.GetSystemMetrics(0)
        sh = user32.GetSystemMetrics(1)
        px = max(0, min(sw - 1, int(x_norm * sw)))
        py = max(0, min(sh - 1, int(y_norm * sh)))
        user32.SetCursorPos(px, py)
        btn = str(payload.get("button") or "left").lower()
        down, up = (0x0008, 0x0010) if btn == "right" else (0x0002, 0x0004)
        user32.mouse_event(down, 0, 0, 0, 0)
        user32.mouse_event(up, 0, 0, 0, 0)
        return {"ok": True, "type": "click", "x": px, "y": py, "button": btn}
    return {"ok": False, "error": f"unsupported input type {kind!r}"}


def collect_status() -> Dict[str, Any]:
    mesh_ip = detect_mesh_ip()
    sunshine = probe_sunshine_local()
    guard_attr = read_gpu_guard_state() or {}
    return {
        "ok": True,
        "platform": "win32",
        "service": "awbeam-rescue-win",
        "hostname": socket.gethostname(),
        "mesh_ip": mesh_ip,
        "port": PORT,
        "remote_url": f"http://{mesh_ip or '127.0.0.1'}:{PORT}/",
        "transport": "cpu_gdi_rescue",
        "input_capable": os.name == "nt",
        "input_backend": "SendInput" if os.name == "nt" else None,
        "sunshine": sunshine,
        "sunshine_running": sunshine is not None,
        "remote_streaming_guard": guard_attr.get("remote_streaming"),
        "host_commit": guard_attr.get("host_commit"),
        "assist": get_active_assist(),
    }


_VIEWER_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>awbeam Rescue Viewer — Windows Host</title>
<style>
  :root{--bg:#07080B;--card:#0C0E13;--line:#1E2532;--text:#E2E8F0;--muted:#94A3B8;--cyan:#22D3EE;--ok:#10B981;--warn:#F59E0B}
  *{box-sizing:border-box} body{margin:0;background:var(--bg);color:var(--text);font-family:Inter,system-ui,sans-serif}
  header{display:flex;align-items:center;justify-content:space-between;padding:10px 16px;background:var(--card);border-bottom:1px solid var(--line);gap:12px;flex-wrap:wrap}
  .badge{font-family:'JetBrains Mono',monospace;font-size:11px;padding:3px 8px;border-radius:6px;border:1px solid var(--line);background:#10141D}
  .badge.ok{border-color:rgba(16,185,129,.45);color:var(--ok)} .badge.warn{border-color:rgba(245,158,11,.45);color:var(--warn)}
  main{padding:14px;display:grid;gap:12px}
  #stage{width:100%;max-height:82vh;object-fit:contain;background:#000;border:1px solid var(--line);border-radius:8px;cursor:crosshair}
  .row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
  button{background:#10141D;border:1px solid var(--line);color:var(--text);padding:6px 12px;border-radius:6px;font-size:12px;cursor:pointer}
  button.primary{border-color:rgba(34,211,238,.55);color:var(--cyan)}
</style></head><body>
<header>
  <div class="row"><strong>awbeam Rescue Viewer</strong><span id="host" class="badge">loading...</span><span id="nvenc" class="badge">checking NVENC...</span><span id="inputState" class="badge">view-only</span></div>
  <div class="row"><button class="primary" onclick="refreshFrame()">Refresh Frame</button><button onclick="toggleStream()" id="streamBtn">Start Live</button></div>
</header>
<main>
  <img id="stage" src="/frame.jpg" alt="Windows desktop rescue frame" />
</main>
<script>
let timer=null;
function setInputBadge(txt, cls){
  const el=document.getElementById('inputState');
  if(!el) return;
  el.textContent=txt;
  el.className='badge'+(cls ? ' '+cls : '');
}
async function pollStatus(){
  try{
    const r=await fetch('/api/status'); const d=await r.json();
    document.getElementById('host').textContent=`${d.hostname} (${d.mesh_ip||'local'})`;
    const nb=document.getElementById('nvenc');
    if(d.sunshine && d.sunshine.nvenc_capable){nb.textContent='Sunshine NVENC: OK';nb.className='badge ok';}
    else if(d.sunshine){nb.textContent='Sunshine: SOFTWARE FALLBACK';nb.className='badge warn';}
    else{nb.textContent='Sunshine: OFFLINE (CPU Rescue Active)';nb.className='badge warn';}
    if(d.assist && d.assist.mode==='control'){setInputBadge('control active','ok');}
    else{setInputBadge('view-only','');}
  }catch{}
}
function refreshFrame(){document.getElementById('stage').src='/frame.jpg?t='+Date.now();}
function toggleStream(){
  const b=document.getElementById('streamBtn');
  if(timer){clearInterval(timer);timer=null;b.textContent='Start Live';return;}
  timer=setInterval(refreshFrame, 800); b.textContent='Stop Live';
}
document.getElementById('stage').addEventListener('click', async (ev)=>{
  const rect=ev.target.getBoundingClientRect();
  if(!rect.width || !rect.height) return;
  const x=(ev.clientX-rect.left)/rect.width, y=(ev.clientY-rect.top)/rect.height;
  try{
    const resp=await fetch('/api/input',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({type:'click',x,y,button:'left'})});
    const out=await resp.json().catch(()=>({}));
    if(!resp.ok || out.ok===false){
      setInputBadge(resp.status===403 ? 'view-only (grant control assist to click)' : (out.error || 'click blocked'), 'warn');
      return;
    }
    setInputBadge('click sent','ok');
    setTimeout(refreshFrame, 250);
  }catch{
    setInputBadge('rescue host unreachable','warn');
  }
});
pollStatus(); setInterval(pollStatus, 8000);
</script></body></html>"""


class ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    # On Windows, SO_REUSEADDR allows hijacking an active listener (e.g. wslrelay on 127.0.0.1:9449)
    # or double-binding 100.64.x.x; disable it on nt so each target binds exclusively.
    allow_reuse_address = os.name != "nt"


class RescueHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: D401
        return

    def _send_json(self, code: int, obj: Dict[str, Any]) -> None:
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 65536:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8", errors="replace"))
        except ValueError:
            return {}

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            body = _VIEWER_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/status":
            self._send_json(200, collect_status())
            return
        if path == "/frame.jpg":
            jpg = capture_screen_jpeg()
            if not jpg:
                self._send_json(503, {"ok": False, "error": "cpu_capture_unavailable"})
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(jpg)))
            self.end_headers()
            self.wfile.write(jpg)
            return
        self._send_json(404, {"ok": False, "error": "not_found"})

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        body = self._read_json()
        if path == "/api/assist/grant":
            rec = grant_assist(
                mode=str(body.get("mode") or "view_only"),
                ttl_seconds=int(body.get("ttl_seconds") or 900),
                issue=str(body.get("issue") or ""),
            )
            self._send_json(200, rec)
            return
        if path == "/api/assist/revoke":
            self._send_json(200, revoke_assist())
            return
        if path == "/api/input":
            assist = get_active_assist()
            client_ip = self.client_address[0] if self.client_address else ""
            if client_ip != "127.0.0.1" and (not assist or assist.get("mode") != "control"):
                self._send_json(403, {"ok": False, "error": "control_assist_required"})
                return
            res = dispatch_windows_input(body)
            self._send_json(200 if res.get("ok") else 400, res)
            return
        self._send_json(404, {"ok": False, "error": "not_found"})


def bind_targets(port: int) -> List[str]:
    """Fail-closed tailnet-only bind list: 127.0.0.1 + 100.64.x.x (never 0.0.0.0)."""
    hosts = ["127.0.0.1"]
    mesh = detect_mesh_ip()
    if mesh and mesh not in hosts:
        hosts.append(mesh)
    return hosts


def serve(port: int = PORT) -> int:
    servers: List[ThreadingHTTPServer] = []
    bound_hosts: set[str] = set()

    def _bind_missing() -> None:
        for host in bind_targets(port):
            if host in bound_hosts:
                continue
            try:
                srv = ThreadingHTTPServer((host, port), RescueHandler)
                threading.Thread(target=srv.serve_forever, daemon=True).start()
                servers.append(srv)
                bound_hosts.add(host)
                print(f"[awbeam-rescue-win] listening on http://{host}:{port}", flush=True)
            except OSError as exc:
                print(f"[awbeam-rescue-win] bind skipped on {host}:{port}: {exc}", file=sys.stderr, flush=True)

    _bind_missing()
    if not servers:
        return 1
    try:
        while True:
            time.sleep(5.0)
            if not any(h.startswith("100.") for h in bound_hosts):
                _bind_missing()
    except KeyboardInterrupt:
        for srv in servers:
            srv.shutdown()
        return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cmd", nargs="?", default="serve", choices=["serve", "status"])
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)
    if args.self_test:
        st = collect_status()
        assert st["ok"] is True and st["transport"] == "cpu_gdi_rescue"
        hosts = bind_targets(args.port)
        assert "0.0.0.0" not in hosts and "127.0.0.1" in hosts
        g = grant_assist(mode="view_only", ttl_seconds=120, issue="self-test")
        assert g["ok"] is True and get_active_assist() is not None
        assert revoke_assist()["revoked"] is True and get_active_assist() is None
        print(json.dumps({"ok": True, "self_test": "pass", "bind_targets": hosts}))
        return 0
    if args.cmd == "status":
        print(json.dumps(collect_status(), indent=2))
        return 0
    return serve(args.port)


if __name__ == "__main__":
    raise SystemExit(main())
