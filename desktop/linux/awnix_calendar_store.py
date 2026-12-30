#!/usr/bin/env python3
"""awnix_calendar_store.py — Local-first SQLite engine for AitherOS Calendar, Tasks, Alarms & Timers.

Shared module imported by `awnix-mission-control-server` (:9446/calendar & /api/calendar/*)
and agent tool packs. Pure Python stdlib (sqlite3, zoneinfo, wave, math, threading).
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import threading
import time
import uuid
import wave
from datetime import datetime, timedelta, timezone as dt_tz
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    from zoneinfo import ZoneInfo
except Exception:
    ZoneInfo = None  # type: ignore[assignment]

WEEKDAY_KEYS: Tuple[str, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
PRIORITIES: Tuple[str, ...] = ("low", "med", "high")
EVENT_COLORS: Tuple[str, ...] = ("#38BDF8", "#10B981", "#F59E0B", "#A78BFA", "#F472B6", "#FB7185")


def default_db_path(home: Optional[Path] = None) -> Path:
    return (home or Path.home()) / ".local/state/awnix/calendar.sqlite"


def _now_iso() -> str:
    return datetime.now(dt_tz.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def resolve_local_tzinfo() -> Any:
    """Resolve current system timezone dynamically (honors live TZ changes without restart)."""
    tz_name = str(os.environ.get("TZ") or "").strip()
    if not tz_name:
        try:
            lp = os.path.realpath("/etc/localtime")
            if "/zoneinfo/" in lp:
                tz_name = lp.split("/zoneinfo/", 1)[1].strip()
        except Exception:
            pass
    if not tz_name:
        try:
            cfg_p = Path.home() / ".config/awnix/timezone.json"
            if cfg_p.is_file():
                tz_name = str(json.loads(cfg_p.read_text(encoding="utf-8", errors="ignore")).get("last_tz") or "").strip()
        except Exception:
            pass
    if tz_name and ZoneInfo is not None:
        try:
            return ZoneInfo(tz_name)
        except Exception:
            pass
    return datetime.now().astimezone().tzinfo


def ensure_chime_wav(path: Optional[Path] = None) -> Path:
    """Synthesize a crisp, warm Obsidian harmonic chime WAV (pure stdlib, cached on disk)."""
    out = path or (Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp") / "awnix-calendar-chime.wav")
    if out.is_file() and out.stat().st_size > 1024:
        return out
    sr = 22050
    notes = ((523.25, 0.00, 0.42), (659.25, 0.14, 0.48), (783.99, 0.28, 0.65), (1046.50, 0.44, 0.85))
    total_s = 1.35
    n_samples = int(sr * total_s)
    buf = [0.0] * n_samples
    for freq, start_s, dur_s in notes:
        i0 = int(start_s * sr)
        n_note = int(dur_s * sr)
        for k in range(n_note):
            idx = i0 + k
            if idx >= n_samples:
                break
            t = k / sr
            env = min(1.0, t / 0.012) * math.exp(-3.4 * t / max(0.05, dur_s))
            val = (
                0.55 * math.sin(2.0 * math.pi * freq * t)
                + 0.22 * math.sin(2.0 * math.pi * (freq * 2.0) * t)
                + 0.08 * math.sin(2.0 * math.pi * (freq * 3.0) * t)
            )
            buf[idx] += val * env * 0.42
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".wav.tmp")
    with wave.open(str(tmp), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for s in buf:
            clamped = max(-0.98, min(0.98, s))
            frames.extend(struct.pack("<h", int(clamped * 32767)))
        wf.writeframes(bytes(frames))
    os.replace(tmp, out)
    return out


def fire_desktop_alert(title: str, body: str, *, urgency: str = "critical", sound: bool = True) -> None:
    """Trigger native Wayland/Mako desktop notification + PipeWire chime."""
    try:
        if shutil.which("notify-send"):
            subprocess.Popen(
                [
                    "notify-send",
                    "-a", "AitherOS Calendar",
                    "-u", urgency,
                    "-t", "15000",
                    title,
                    body,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
    except Exception:
        pass
    if sound:
        try:
            wav = ensure_chime_wav()
            for player in ("pw-play", "paplay", "aplay"):
                if shutil.which(player):
                    subprocess.Popen([player, str(wav)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    break
        except Exception:
            pass


class CalendarStore:
    """Thread-safe local SQLite store for Events, Tasks, Alarms, Timers, and active Alerts."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._active_alerts: Dict[str, Dict[str, Any]] = {}
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=4000")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS events (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    date TEXT NOT NULL,
                    start_time TEXT NOT NULL DEFAULT '',
                    end_time TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    color TEXT NOT NULL DEFAULT '#38BDF8',
                    remind_min INTEGER NOT NULL DEFAULT 10,
                    reminded_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_events_date ON events(date, start_time);

                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    due_date TEXT NOT NULL DEFAULT '',
                    priority TEXT NOT NULL DEFAULT 'med',
                    done INTEGER NOT NULL DEFAULT 0,
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    completed_at TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_tasks_done_due ON tasks(done, due_date);

                CREATE TABLE IF NOT EXISTS alarms (
                    id TEXT PRIMARY KEY,
                    label TEXT NOT NULL DEFAULT 'Alarm',
                    time_hm TEXT NOT NULL,
                    days_json TEXT NOT NULL DEFAULT '[]',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    snooze_until REAL NOT NULL DEFAULT 0,
                    last_fired_key TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS timers (
                    id TEXT PRIMARY KEY,
                    label TEXT NOT NULL DEFAULT 'Timer',
                    duration_sec INTEGER NOT NULL,
                    remaining_sec REAL NOT NULL,
                    state TEXT NOT NULL DEFAULT 'running',
                    ends_at REAL NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                """
            )

    # ---- Events ----

    def list_events(self, *, date: str = "", month: str = "") -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if date:
                rows = conn.execute(
                    "SELECT * FROM events WHERE date = ? ORDER BY start_time ASC, created_at ASC",
                    (date.strip(),),
                ).fetchall()
            elif month:
                rows = conn.execute(
                    "SELECT * FROM events WHERE date LIKE ? ORDER BY date ASC, start_time ASC",
                    (f"{month.strip()}%",),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM events ORDER BY date ASC, start_time ASC, created_at ASC"
                ).fetchall()
            return [dict(r) for r in rows]

    def create_event(
        self,
        title: str,
        date: str,
        *,
        start_time: str = "",
        end_time: str = "",
        notes: str = "",
        color: str = "#38BDF8",
        remind_min: int = 10,
    ) -> Dict[str, Any]:
        clean_title = str(title or "").strip()
        clean_date = str(date or "").strip()
        if not clean_title:
            raise ValueError("Event title is required")
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", clean_date):
            raise ValueError("Event date must be YYYY-MM-DD")
        st = str(start_time or "").strip()
        et = str(end_time or "").strip()
        if st and not re.match(r"^\d{2}:\d{2}$", st):
            raise ValueError("Start time must be HH:MM")
        if et and not re.match(r"^\d{2}:\d{2}$", et):
            raise ValueError("End time must be HH:MM")
        col = color if color in EVENT_COLORS else "#38BDF8"
        rmin = max(-1, min(1440, int(remind_min)))
        eid = f"ev_{uuid.uuid4().hex[:10]}"
        now_s = _now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO events (id, title, date, start_time, end_time, notes, color, remind_min, reminded_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', ?)",
                (eid, clean_title, clean_date, st, et, str(notes or "").strip(), col, rmin, now_s),
            )
            row = conn.execute("SELECT * FROM events WHERE id = ?", (eid,)).fetchone()
            return dict(row)

    def delete_event(self, event_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM events WHERE id = ?", (str(event_id or "").strip(),))
            return cur.rowcount > 0

    def export_ics(self) -> str:
        evs = self.list_events()
        lines = [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//Aitherium//AitherOS Calendar//EN",
            "CALSCALE:GREGORIAN",
        ]
        stamp = datetime.now(dt_tz.utc).strftime("%Y%m%dT%H%M%SZ")
        for ev in evs:
            d_compact = ev["date"].replace("-", "")
            st = ev.get("start_time") or ""
            et = ev.get("end_time") or ""
            summary = str(ev["title"]).replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;").replace("\n", "\\n")
            desc = str(ev.get("notes") or "").replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;").replace("\n", "\\n")
            lines.append("BEGIN:VEVENT")
            lines.append(f"UID:{ev['id']}@awnix.local")
            lines.append(f"DTSTAMP:{stamp}")
            if st:
                lines.append(f"DTSTART:{d_compact}T{st.replace(':', '')}00")
                if et:
                    lines.append(f"DTEND:{d_compact}T{et.replace(':', '')}00")
            else:
                lines.append(f"DTSTART;VALUE=DATE:{d_compact}")
            lines.append(f"SUMMARY:{summary}")
            if desc:
                lines.append(f"DESCRIPTION:{desc}")
            lines.append("END:VEVENT")
        lines.append("END:VCALENDAR")
        return "\r\n".join(lines) + "\r\n"

    # ---- Tasks (To-Do) ----

    def list_tasks(self) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM tasks ORDER BY done ASC, "
                "CASE priority WHEN 'high' THEN 0 WHEN 'med' THEN 1 ELSE 2 END ASC, "
                "CASE WHEN due_date = '' THEN '9999-99-99' ELSE due_date END ASC, created_at DESC"
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["done"] = bool(d["done"])
                out.append(d)
            return out

    def create_task(self, title: str, *, due_date: str = "", priority: str = "med", notes: str = "") -> Dict[str, Any]:
        clean_title = str(title or "").strip()
        if not clean_title:
            raise ValueError("Task title is required")
        dd = str(due_date or "").strip()
        if dd and not re.match(r"^\d{4}-\d{2}-\d{2}$", dd):
            raise ValueError("Due date must be YYYY-MM-DD")
        prio = str(priority or "med").strip().lower()
        if prio not in PRIORITIES:
            prio = "med"
        tid = f"tsk_{uuid.uuid4().hex[:10]}"
        now_s = _now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO tasks (id, title, due_date, priority, done, notes, created_at, completed_at) "
                "VALUES (?, ?, ?, ?, 0, ?, ?, '')",
                (tid, clean_title, dd, prio, str(notes or "").strip(), now_s),
            )
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
            d = dict(row)
            d["done"] = bool(d["done"])
            return d

    def toggle_task(self, task_id: str, done: Optional[bool] = None) -> Optional[Dict[str, Any]]:
        tid = str(task_id or "").strip()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
            if not row:
                return None
            nxt = (not bool(row["done"])) if done is None else bool(done)
            comp = _now_iso() if nxt else ""
            conn.execute("UPDATE tasks SET done = ?, completed_at = ? WHERE id = ?", (1 if nxt else 0, comp, tid))
            row2 = conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
            d = dict(row2)
            d["done"] = bool(d["done"])
            return d

    def delete_task(self, task_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM tasks WHERE id = ?", (str(task_id or "").strip(),))
            return cur.rowcount > 0

    def clear_completed_tasks(self) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM tasks WHERE done = 1")
            return int(cur.rowcount or 0)

    # ---- Alarms ----

    def _row_to_alarm(self, row: sqlite3.Row, now_dt: datetime) -> Dict[str, Any]:
        d = dict(row)
        try:
            days = [x for x in json.loads(d.pop("days_json", "[]") or "[]") if x in WEEKDAY_KEYS]
        except Exception:
            days = []
        d["days"] = days
        d["enabled"] = bool(d["enabled"])
        d["snoozed"] = float(d.get("snooze_until") or 0) > now_dt.timestamp()
        d["next_in_sec"] = self._alarm_next_seconds(d, now_dt) if d["enabled"] else -1
        return d

    def _alarm_next_seconds(self, alarm: Dict[str, Any], now_dt: datetime) -> int:
        snz = float(alarm.get("snooze_until") or 0)
        now_ts = now_dt.timestamp()
        if snz > now_ts:
            return max(0, int(snz - now_ts))
        try:
            hh, mm = [int(x) for x in str(alarm["time_hm"]).split(":", 1)]
        except Exception:
            return -1
        days = alarm.get("days") or []
        for offset in range(8):
            cand_date = (now_dt + timedelta(days=offset)).date()
            cand = datetime(cand_date.year, cand_date.month, cand_date.day, hh, mm, tzinfo=now_dt.tzinfo)
            if cand <= now_dt:
                continue
            wk = WEEKDAY_KEYS[cand.weekday()]
            if not days or wk in days:
                return max(0, int((cand - now_dt).total_seconds()))
        return -1

    def list_alarms(self, now_dt: Optional[datetime] = None) -> List[Dict[str, Any]]:
        ref = now_dt or datetime.now(resolve_local_tzinfo())
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM alarms ORDER BY time_hm ASC, created_at ASC").fetchall()
            return [self._row_to_alarm(r, ref) for r in rows]

    def create_alarm(self, time_hm: str, *, label: str = "Alarm", days: Optional[List[str]] = None) -> Dict[str, Any]:
        hm = str(time_hm or "").strip()
        if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", hm):
            raise ValueError("Alarm time must be HH:MM (24-hour)")
        clean_days = [str(x).strip().lower()[:3] for x in (days or []) if str(x).strip().lower()[:3] in WEEKDAY_KEYS]
        aid = f"alm_{uuid.uuid4().hex[:10]}"
        lbl = str(label or "Alarm").strip() or "Alarm"
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO alarms (id, label, time_hm, days_json, enabled, snooze_until, last_fired_key, created_at) "
                "VALUES (?, ?, ?, ?, 1, 0, '', ?)",
                (aid, lbl, hm, json.dumps(clean_days), _now_iso()),
            )
            row = conn.execute("SELECT * FROM alarms WHERE id = ?", (aid,)).fetchone()
            return self._row_to_alarm(row, datetime.now(resolve_local_tzinfo()))

    def toggle_alarm(self, alarm_id: str, enabled: Optional[bool] = None) -> Optional[Dict[str, Any]]:
        aid = str(alarm_id or "").strip()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM alarms WHERE id = ?", (aid,)).fetchone()
            if not row:
                return None
            nxt = (not bool(row["enabled"])) if enabled is None else bool(enabled)
            conn.execute(
                "UPDATE alarms SET enabled = ?, snooze_until = 0, last_fired_key = '' WHERE id = ?",
                (1 if nxt else 0, aid),
            )
            row2 = conn.execute("SELECT * FROM alarms WHERE id = ?", (aid,)).fetchone()
            if not nxt:
                self._active_alerts.pop(aid, None)
            return self._row_to_alarm(row2, datetime.now(resolve_local_tzinfo()))

    def snooze_alarm(self, alarm_id: str, minutes: int = 5, *, now_ts: Optional[float] = None) -> Optional[Dict[str, Any]]:
        aid = str(alarm_id or "").strip()
        ts = float(now_ts if now_ts is not None else time.time())
        snz_until = ts + max(1, min(60, int(minutes))) * 60.0
        with self._lock, self._connect() as conn:
            cur = conn.execute("UPDATE alarms SET enabled = 1, snooze_until = ? WHERE id = ?", (snz_until, aid))
            if cur.rowcount == 0:
                return None
            self._active_alerts.pop(aid, None)
            row = conn.execute("SELECT * FROM alarms WHERE id = ?", (aid,)).fetchone()
            return self._row_to_alarm(row, datetime.fromtimestamp(ts, tz=resolve_local_tzinfo()))

    def delete_alarm(self, alarm_id: str) -> bool:
        aid = str(alarm_id or "").strip()
        with self._lock, self._connect() as conn:
            self._active_alerts.pop(aid, None)
            cur = conn.execute("DELETE FROM alarms WHERE id = ?", (aid,))
            return cur.rowcount > 0

    # ---- Countdown Timers ----

    def _row_to_timer(self, row: sqlite3.Row, now_ts: float) -> Dict[str, Any]:
        d = dict(row)
        if d["state"] == "running":
            rem = max(0.0, float(d["ends_at"]) - now_ts)
            d["remaining_sec"] = round(rem, 2)
        else:
            d["remaining_sec"] = round(max(0.0, float(d["remaining_sec"])), 2)
        return d

    def list_timers(self, *, now_ts: Optional[float] = None) -> List[Dict[str, Any]]:
        ts = float(now_ts if now_ts is not None else time.time())
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM timers ORDER BY created_at DESC").fetchall()
            return [self._row_to_timer(r, ts) for r in rows]

    def create_timer(self, duration_sec: int, *, label: str = "Timer", start: bool = True, now_ts: Optional[float] = None) -> Dict[str, Any]:
        dur = int(duration_sec)
        if dur <= 0 or dur > 86400 * 7:
            raise ValueError("Timer duration must be between 1s and 7d")
        ts = float(now_ts if now_ts is not None else time.time())
        tid = f"tmr_{uuid.uuid4().hex[:10]}"
        lbl = str(label or "Timer").strip() or "Timer"
        st = "running" if start else "paused"
        ends = (ts + dur) if start else 0.0
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO timers (id, label, duration_sec, remaining_sec, state, ends_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (tid, lbl, dur, float(dur), st, ends, _now_iso()),
            )
            row = conn.execute("SELECT * FROM timers WHERE id = ?", (tid,)).fetchone()
            return self._row_to_timer(row, ts)

    def control_timer(self, timer_id: str, action: str, *, add_sec: int = 60, now_ts: Optional[float] = None) -> Optional[Dict[str, Any]]:
        tid = str(timer_id or "").strip()
        act = str(action or "").strip().lower()
        ts = float(now_ts if now_ts is not None else time.time())
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM timers WHERE id = ?", (tid,)).fetchone()
            if not row:
                return None
            cur_state = str(row["state"])
            dur = int(row["duration_sec"])
            rem = max(0.0, float(row["ends_at"]) - ts) if cur_state == "running" else float(row["remaining_sec"])
            if act == "pause" and cur_state == "running":
                conn.execute("UPDATE timers SET state = 'paused', remaining_sec = ?, ends_at = 0 WHERE id = ?", (rem, tid))
            elif act == "resume" and cur_state in ("paused", "done"):
                use_rem = rem if rem > 0.5 else float(dur)
                conn.execute("UPDATE timers SET state = 'running', remaining_sec = ?, ends_at = ? WHERE id = ?", (use_rem, ts + use_rem, tid))
                self._active_alerts.pop(tid, None)
            elif act == "reset":
                conn.execute("UPDATE timers SET state = 'paused', remaining_sec = ?, ends_at = 0 WHERE id = ?", (float(dur), tid))
                self._active_alerts.pop(tid, None)
            elif act == "add":
                delta = max(1, int(add_sec))
                if cur_state == "running":
                    new_rem = rem + delta
                    conn.execute("UPDATE timers SET duration_sec = duration_sec + ?, remaining_sec = ?, ends_at = ? WHERE id = ?", (delta, new_rem, ts + new_rem, tid))
                else:
                    new_rem = rem + delta
                    conn.execute("UPDATE timers SET state = 'running', duration_sec = duration_sec + ?, remaining_sec = ?, ends_at = ? WHERE id = ?", (delta, new_rem, ts + new_rem, tid))
                    self._active_alerts.pop(tid, None)
            elif act == "dismiss":
                conn.execute("UPDATE timers SET state = 'done', remaining_sec = 0, ends_at = 0 WHERE id = ?", (tid,))
                self._active_alerts.pop(tid, None)
            row2 = conn.execute("SELECT * FROM timers WHERE id = ?", (tid,)).fetchone()
            return self._row_to_timer(row2, ts)

    def delete_timer(self, timer_id: str) -> bool:
        tid = str(timer_id or "").strip()
        with self._lock, self._connect() as conn:
            self._active_alerts.pop(tid, None)
            cur = conn.execute("DELETE FROM timers WHERE id = ?", (tid,))
            return cur.rowcount > 0

    # ---- Alerts & Background Tick ----

    def dismiss_alert(self, alert_id: str = "") -> int:
        with self._lock:
            if not alert_id:
                n = len(self._active_alerts)
                for aid, info in list(self._active_alerts.items()):
                    if info.get("kind") == "timer":
                        self.control_timer(aid, "dismiss")
                self._active_alerts.clear()
                return n
            info = self._active_alerts.pop(str(alert_id).strip(), None)
            if info and info.get("kind") == "timer":
                self.control_timer(alert_id, "dismiss")
            return 1 if info else 0

    def active_alerts(self) -> List[Dict[str, Any]]:
        with self._lock:
            return sorted(self._active_alerts.values(), key=lambda x: x.get("fired_at", 0.0), reverse=True)

    def tick(
        self,
        *,
        now_ts: Optional[float] = None,
        now_dt: Optional[datetime] = None,
        notify_fn: Callable[[str, str], None] = lambda t, b: fire_desktop_alert(t, b),
    ) -> List[Dict[str, Any]]:
        """Evaluate running timers, due alarms, and upcoming event reminders once."""
        tzinfo = resolve_local_tzinfo()
        if now_dt is not None:
            local_now = now_dt
            ts = float(now_ts if now_ts is not None else now_dt.timestamp())
        else:
            ts = float(now_ts if now_ts is not None else time.time())
            local_now = datetime.fromtimestamp(ts, tz=tzinfo)

        fired: List[Dict[str, Any]] = []
        with self._lock, self._connect() as conn:
            # 1. Countdown timers
            trows = conn.execute("SELECT * FROM timers WHERE state = 'running' AND ends_at <= ?", (ts,)).fetchall()
            for r in trows:
                tid = r["id"]
                lbl = r["label"]
                conn.execute("UPDATE timers SET state = 'ringing', remaining_sec = 0 WHERE id = ?", (tid,))
                alert = {
                    "id": tid,
                    "kind": "timer",
                    "title": f"Timer Done · {lbl}",
                    "body": f"{int(r['duration_sec'])}s countdown finished.",
                    "fired_at": ts,
                }
                self._active_alerts[tid] = alert
                fired.append(alert)

            # 2. Alarms (snoozed OR matching current local HH:MM + weekday)
            hm_now = local_now.strftime("%H:%M")
            date_now = local_now.strftime("%Y-%m-%d")
            wk_now = WEEKDAY_KEYS[local_now.weekday()]
            fire_key = f"{date_now} {hm_now}"
            arows = conn.execute("SELECT * FROM alarms WHERE enabled = 1").fetchall()
            for r in arows:
                aid = r["id"]
                lbl = r["label"]
                snz = float(r["snooze_until"] or 0.0)
                try:
                    days = [x for x in json.loads(r["days_json"] or "[]") if x in WEEKDAY_KEYS]
                except Exception:
                    days = []
                should_fire = False
                if snz > 0.0 and ts >= snz:
                    should_fire = True
                    conn.execute("UPDATE alarms SET snooze_until = 0, last_fired_key = ? WHERE id = ?", (fire_key, aid))
                elif r["time_hm"] == hm_now and r["last_fired_key"] != fire_key:
                    if not days or wk_now in days:
                        should_fire = True
                        if not days:
                            # One-shot alarm auto-disables after ringing
                            conn.execute("UPDATE alarms SET enabled = 0, snooze_until = 0, last_fired_key = ? WHERE id = ?", (fire_key, aid))
                        else:
                            conn.execute("UPDATE alarms SET snooze_until = 0, last_fired_key = ? WHERE id = ?", (fire_key, aid))
                if should_fire:
                    alert = {
                        "id": aid,
                        "kind": "alarm",
                        "title": f"Alarm · {r['time_hm']} — {lbl}",
                        "body": f"Scheduled alarm ({local_now.strftime('%a %d %b %H:%M %Z')})",
                        "fired_at": ts,
                    }
                    self._active_alerts[aid] = alert
                    fired.append(alert)

            # 3. Event reminders (remind_min >= 0 with explicit start_time)
            erows = conn.execute(
                "SELECT * FROM events WHERE date = ? AND start_time != '' AND remind_min >= 0 AND reminded_at = ''",
                (date_now,),
            ).fetchall()
            for r in erows:
                try:
                    eh, em = [int(x) for x in str(r["start_time"]).split(":", 1)]
                    ev_dt = datetime(local_now.year, local_now.month, local_now.day, eh, em, tzinfo=local_now.tzinfo)
                    trig_dt = ev_dt - timedelta(minutes=int(r["remind_min"]))
                except Exception:
                    continue
                if trig_dt <= local_now <= ev_dt + timedelta(minutes=5):
                    eid = r["id"]
                    conn.execute("UPDATE events SET reminded_at = ? WHERE id = ?", (_now_iso(), eid))
                    lead = f"in {r['remind_min']}m" if int(r["remind_min"]) > 0 else "now"
                    alert = {
                        "id": eid,
                        "kind": "event",
                        "title": f"Event ({lead}) · {r['title']}",
                        "body": f"{r['date']} at {r['start_time']}" + (f" — {r['notes']}" if r["notes"] else ""),
                        "fired_at": ts,
                    }
                    self._active_alerts[eid] = alert
                    fired.append(alert)

        for a in fired:
            try:
                notify_fn(a["title"], a["body"])
            except Exception:
                pass
        return fired

    def snapshot(self) -> Dict[str, Any]:
        now_dt = datetime.now(resolve_local_tzinfo())
        now_ts = now_dt.timestamp()
        return {
            "ok": True,
            "server_ts": now_ts,
            "events": self.list_events(),
            "tasks": self.list_tasks(),
            "alarms": self.list_alarms(now_dt),
            "timers": self.list_timers(now_ts=now_ts),
            "alerts": self.active_alerts(),
        }

    def export_sync_items(self) -> List[Dict[str, Any]]:
        """Export normalized event & task records for Core-8 sync and AitherNexus ingest."""
        items: List[Dict[str, Any]] = []
        for ev in self.list_events():
            when_parts = [str(ev.get("date") or "")]
            st = str(ev.get("start_time") or "").strip()
            et = str(ev.get("end_time") or "").strip()
            if st and et:
                when_parts.append(f"{st}-{et}")
            elif st:
                when_parts.append(st)
            when_str = " ".join(p for p in when_parts if p).strip()
            notes = str(ev.get("notes") or "").strip()
            content_lines = [f"Event: {ev['title']}"]
            if when_str:
                content_lines.append(f"When: {when_str}")
            if notes:
                content_lines.append(notes)
            items.append(
                {
                    "id": str(ev["id"]),
                    "kind": "event",
                    "title": str(ev["title"]),
                    "date": str(ev.get("date") or ""),
                    "start_time": st,
                    "end_time": et,
                    "notes": notes,
                    "updated_at": str(ev.get("created_at") or ""),
                    "content": "\n".join(content_lines),
                    "tags": ["calendar", "event"],
                }
            )
        for tsk in self.list_tasks():
            done = bool(tsk.get("done"))
            prio = str(tsk.get("priority") or "med")
            due = str(tsk.get("due_date") or "").strip()
            notes = str(tsk.get("notes") or "").strip()
            content_lines = [f"Task: {tsk['title']}", f"Status: {'done' if done else 'open'} | Priority: {prio}"]
            if due:
                content_lines.append(f"Due: {due}")
            if notes:
                content_lines.append(notes)
            items.append(
                {
                    "id": str(tsk["id"]),
                    "kind": "task",
                    "title": str(tsk["title"]),
                    "due_date": due,
                    "priority": prio,
                    "done": done,
                    "notes": notes,
                    "updated_at": str(tsk.get("completed_at") or tsk.get("created_at") or ""),
                    "content": "\n".join(content_lines),
                    "tags": ["calendar", "task", f"priority-{prio}", "done" if done else "open"],
                }
            )
        return items


def export_calendar_json(
    db_path: Optional[Path] = None,
    *,
    create_if_missing: bool = False,
) -> Dict[str, Any]:
    """Read-safe JSON export of events, tasks, and normalized sync items from CalendarStore."""
    target = Path(db_path) if db_path is not None else default_db_path()
    if not create_if_missing and not target.is_file():
        return {
            "ok": True,
            "exists": False,
            "db_path": str(target),
            "events": [],
            "tasks": [],
            "items": [],
            "count": 0,
        }
    store = CalendarStore(target)
    events = store.list_events()
    tasks = store.list_tasks()
    items = store.export_sync_items()
    return {
        "ok": True,
        "exists": True,
        "db_path": str(target),
        "events": events,
        "tasks": tasks,
        "items": items,
        "count": len(items),
    }


class CalendarAlertDaemon:
    """1-second background thread firing timers, alarms, and event reminders even when UI is closed."""

    def __init__(self, store: CalendarStore) -> None:
        self.store = store
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="awnix-calendar-alerts", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.store.tick()
            except Exception:
                pass
            self._stop.wait(1.0)


CALENDAR_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>AitherOS Calendar & Clock</title>
<style>
  :root {
    --bg: #07080B;
    --panel: #0C0E13;
    --card: #121621;
    --card-hi: #181E2D;
    --line: rgba(148,163,184,0.16);
    --line-hi: rgba(56,189,248,0.48);
    --text: #F1F5F9;
    --dim: #CBD5E1;
    --muted: #7C8BA1;
    --blue: #38BDF8;
    --green: #34D399;
    --amber: #F59E0B;
    --red: #FB7185;
  }
  * { box-sizing: border-box; }
  html, body {
    margin: 0; width: 100%; height: 100%; overflow: hidden;
    background: var(--bg); color: var(--text);
    font: 13px/1.38 "Inter", "Segoe UI", system-ui, sans-serif;
  }
  ::-webkit-scrollbar { width: 6px; height: 6px; }
  ::-webkit-scrollbar-track { background: #07080B; }
  ::-webkit-scrollbar-thumb { background: #222B3D; border-radius: 3px; }
  ::-webkit-scrollbar-thumb:hover { background: #334155; }
  .mono { font-family: "JetBrains Mono", ui-monospace, Consolas, monospace; }
  .wrap {
    height: 100vh; display: flex; flex-direction: column;
    background: var(--bg); border: 1px solid #1E2433;
  }
  .hdr {
    padding: 12px 14px 10px; border-bottom: 1px solid var(--line);
    background: var(--panel); display: flex; align-items: flex-start; justify-content: space-between; gap: 8px;
    border-top: 2px solid var(--blue);
  }
  .time-now { font-size: 26px; font-weight: 750; letter-spacing: 0.02em; color: #F8FAFC; line-height: 1.08; }
  .date-now { font-size: 11.5px; color: var(--blue); margin-top: 2px; }
  .tz-chip {
    margin-top: 4px; display: inline-flex; align-items: center; gap: 6px;
    font-size: 10.5px; color: var(--muted); background: rgba(255,255,255,0.03);
    border: 1px solid var(--line); border-radius: 5px; padding: 2px 7px; cursor: pointer;
  }
  .tz-chip:hover { color: var(--text); border-color: var(--line-hi); }
  .dot-ok { width: 6px; height: 6px; border-radius: 50%; background: var(--green); display: inline-block; }
  .hdr-right { display: flex; align-items: center; gap: 6px; }
  .icon-btn {
    background: rgba(255,255,255,0.04); border: 1px solid var(--line); border-radius: 6px;
    color: var(--muted); padding: 4px 8px; font-size: 11.5px; font-weight: 600; cursor: pointer;
  }
  .icon-btn:hover { color: #FFF; border-color: var(--line-hi); background: rgba(56,189,248,0.12); }

  .alert-bar {
    display: none; padding: 9px 12px; background: rgba(251,113,133,0.14);
    border-bottom: 1px solid rgba(251,113,133,0.55); align-items: center; justify-content: space-between; gap: 8px;
  }
  .alert-bar.show { display: flex; }
  .alert-txt { font-size: 12px; font-weight: 700; color: #FFE4E6; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .alert-acts { display: flex; gap: 5px; flex-shrink: 0; }

  .tabs {
    display: grid; grid-template-columns: repeat(5, 1fr); gap: 4px;
    padding: 7px 10px; border-bottom: 1px solid var(--line); background: #090B10;
  }
  .tab {
    background: transparent; border: 1px solid transparent; border-radius: 6px;
    color: var(--muted); font-size: 11.5px; font-weight: 650; padding: 6px 4px; cursor: pointer;
    display: flex; align-items: center; justify-content: center; gap: 4px;
  }
  .tab:hover { color: var(--text); background: rgba(255,255,255,0.04); }
  .tab.active { color: var(--blue); background: rgba(56,189,248,0.10); border-color: rgba(56,189,248,0.42); }
  .badge {
    font-size: 9.5px; padding: 0 4px; border-radius: 99px;
    background: rgba(56,189,248,0.18); color: var(--blue); font-weight: 700;
  }
  .badge.zero { display: none; }

  .pane-host { flex: 1; overflow-y: auto; padding: 10px 12px 12px; }
  .pane { display: none; flex-direction: column; gap: 9px; }
  .pane.active { display: flex; }

  .nav { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
  .month-lbl { font-weight: 700; font-size: 13px; color: #F1F5F9; }
  .nav-btns { display: flex; align-items: center; gap: 5px; }
  .btn {
    background: var(--card); border: 1px solid var(--line); border-radius: 6px;
    color: var(--text); font-size: 11.5px; font-weight: 600; padding: 5px 9px; cursor: pointer;
  }
  .btn:hover { background: rgba(56,189,248,0.12); border-color: var(--line-hi); color: #FFF; }
  .btn.primary { color: #041014; background: var(--blue); border-color: var(--blue); font-weight: 750; }
  .btn.primary:hover { background: #38EEFF; }
  .btn.danger { color: var(--red); border-color: rgba(251,113,133,0.4); }
  .btn.danger:hover { background: rgba(251,113,133,0.16); color: #FFF; }
  .btn.sm { padding: 3px 7px; font-size: 10.5px; }
  .btn.active { color: #041014; background: var(--blue); border-color: var(--blue); font-weight: 750; }

  .dow {
    display: grid; grid-template-columns: repeat(7, 1fr); gap: 3px;
    font-size: 10px; font-weight: 700; color: var(--muted); text-align: center; text-transform: uppercase;
  }
  .days { display: grid; grid-template-columns: repeat(7, 1fr); gap: 3px; }
  .day {
    height: 34px; display: flex; flex-direction: column; align-items: center; justify-content: center;
    border-radius: 6px; font-size: 12px; font-weight: 500; color: #DCE6F2;
    border: 1px solid transparent; cursor: pointer; position: relative;
  }
  .day:hover { background: rgba(255,255,255,0.06); border-color: var(--line); }
  .day.dim { color: #475569; }
  .day.today { background: rgba(56,189,248,0.12); border-color: rgba(56,189,248,0.45); color: var(--blue); font-weight: 750; }
  .day.selected { background: rgba(56,189,248,0.22); border-color: var(--blue); color: #FFF; font-weight: 800; }
  .dots { display: flex; gap: 2px; position: absolute; bottom: 3px; }
  .dot { width: 4px; height: 4px; border-radius: 50%; }

  .sec-hdr {
    display: flex; align-items: center; justify-content: space-between; gap: 6px;
    font-size: 10.5px; font-weight: 750; letter-spacing: 0.08em; text-transform: uppercase;
    color: var(--muted); padding-top: 2px;
  }
  .card {
    background: var(--panel); border: 1px solid var(--line); border-radius: 8px;
    padding: 9px 10px; display: flex; flex-direction: column; gap: 7px;
  }
  .row { display: flex; align-items: center; gap: 6px; }
  .inp, .sel {
    background: #07090F; color: var(--text); border: 1px solid var(--line); border-radius: 6px;
    padding: 6px 8px; font: 12px/1.25 "Inter", system-ui, sans-serif; outline: none; min-width: 0;
  }
  .inp.mono, .sel.mono { font-family: "JetBrains Mono", ui-monospace, monospace; }
  .inp:focus, .sel:focus { border-color: var(--line-hi); }

  .item {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
    background: var(--card); border: 1px solid var(--line); border-radius: 7px;
    padding: 7px 9px;
  }
  .item-main { flex: 1; min-width: 0; }
  .item-title { font-size: 12.5px; font-weight: 600; color: var(--text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .item-title.done { text-decoration: line-through; color: var(--muted); }
  .item-sub { font-size: 10.5px; color: var(--muted); margin-top: 2px; }
  .prio { font-size: 9.5px; font-weight: 750; padding: 1px 5px; border-radius: 4px; text-transform: uppercase; }
  .prio.high { color: var(--red); background: rgba(251,113,133,0.16); border: 1px solid rgba(251,113,133,0.4); }
  .prio.med { color: var(--amber); background: rgba(245,158,11,0.14); border: 1px solid rgba(245,158,11,0.38); }
  .prio.low { color: var(--muted); background: rgba(148,163,184,0.12); border: 1px solid var(--line); }

  .wk-row { display: grid; grid-template-columns: repeat(7, 1fr); gap: 4px; }
  .wk-btn {
    background: #080B12; border: 1px solid var(--line); border-radius: 5px;
    color: var(--muted); font-size: 10.5px; font-weight: 700; padding: 4px 0; cursor: pointer; text-align: center;
  }
  .wk-btn.on { color: #041014; background: var(--blue); border-color: var(--blue); }

  .presets { display: grid; grid-template-columns: repeat(4, 1fr); gap: 5px; }
  .tmr-time { font-size: 22px; font-weight: 750; color: #F8FAFC; letter-spacing: 0.03em; }
  .tmr-time.ringing { color: var(--red); }
  .prog-bg { height: 4px; background: #1B2335; border-radius: 99px; overflow: hidden; margin-top: 5px; }
  .prog-fill { height: 100%; background: var(--blue); transition: width 0.25s linear; }

  .sw-display { font-size: 28px; font-weight: 750; text-align: center; letter-spacing: 0.04em; padding: 4px 0; color: var(--blue); }
  .empty { text-align: center; color: var(--muted); font-size: 11.5px; padding: 14px 6px; border: 1px dashed var(--line); border-radius: 7px; }
  .msg { font-size: 10.5px; color: var(--blue); min-height: 14px; }
</style>
</head>
<body>
<div class="wrap">
  <div class="hdr">
    <div>
      <div class="time-now mono" id="clockTime">--:--:--</div>
      <div class="date-now" id="clockDate">---</div>
      <div class="tz-chip mono" id="hdrTzChip" title="Click to configure Timezone & Auto-Sync">
        <span class="dot-ok" id="hdrNtpDot"></span>
        <span id="hdrTzText">Detecting timezone...</span>
      </div>
    </div>
    <div class="hdr-right">
      <a class="icon-btn" href="/api/calendar/export.ics" download="aitheros-calendar.ics" title="Export events (.ics)" style="text-decoration:none">.ics</a>
      <button class="icon-btn" id="btnClose" title="Close (Esc)">✕</button>
    </div>
  </div>

  <div class="alert-bar" id="alertBar">
    <div class="alert-txt" id="alertTxt">Alert</div>
    <div class="alert-acts">
      <button class="btn sm" id="btnAlertSnooze">Snooze 5m</button>
      <button class="btn sm primary" id="btnAlertDismiss">Dismiss</button>
    </div>
  </div>

  <div class="tabs">
    <button class="tab active" data-tab="cal">Calendar <span class="badge zero" id="bdgCal">0</span></button>
    <button class="tab" data-tab="tasks">Tasks <span class="badge zero" id="bdgTasks">0</span></button>
    <button class="tab" data-tab="alarms">Alarms <span class="badge zero" id="bdgAlarms">0</span></button>
    <button class="tab" data-tab="timers">Timers <span class="badge zero" id="bdgTimers">0</span></button>
    <button class="tab" data-tab="tz">Timezone</button>
  </div>

  <div class="pane-host">
    <!-- TAB 1: CALENDAR & EVENTS -->
    <div class="pane active" id="pane-cal">
      <div class="nav">
        <div class="month-lbl" id="monthLbl">---</div>
        <div class="nav-btns">
          <button class="btn sm" id="btnPrev">◀</button>
          <button class="btn sm" id="btnToday">Today</button>
          <button class="btn sm" id="btnNext">▶</button>
        </div>
      </div>
      <div class="dow mono"><span>Su</span><span>Mo</span><span>Tu</span><span>We</span><span>Th</span><span>Fr</span><span>Sa</span></div>
      <div class="days mono" id="daysGrid"></div>

      <div class="sec-hdr">
        <span id="selDateLbl">SELECTED DAY</span>
        <button class="btn sm primary" id="btnToggleEvForm">+ Add Event</button>
      </div>
      <div class="card" id="evForm" style="display:none">
        <input class="inp" id="evTitle" placeholder="Event title (e.g. Demo dry run)" />
        <div class="row">
          <input class="inp mono" id="evStart" type="time" style="flex:1" title="Start time" />
          <input class="inp mono" id="evEnd" type="time" style="flex:1" title="End time" />
          <select class="sel mono" id="evRemind" title="Reminder before event">
            <option value="10">10m before</option>
            <option value="0">At time</option>
            <option value="5">5m before</option>
            <option value="15">15m before</option>
            <option value="30">30m before</option>
            <option value="60">1h before</option>
            <option value="-1">No alert</option>
          </select>
        </div>
        <div class="row">
          <input class="inp" id="evNotes" placeholder="Notes (optional)" style="flex:1" />
          <button class="btn primary" id="btnSaveEv">Save</button>
        </div>
      </div>
      <div id="dayAgenda"></div>
    </div>

    <!-- TAB 2: TASKS / TO-DO -->
    <div class="pane" id="pane-tasks">
      <div class="card">
        <div class="row">
          <input class="inp" id="tskTitle" placeholder="Add a to-do task (Enter)..." style="flex:1" />
          <button class="btn primary" id="btnAddTask">Add</button>
        </div>
        <div class="row">
          <select class="sel" id="tskPrio">
            <option value="med">Medium Priority</option>
            <option value="high">High Priority</option>
            <option value="low">Low Priority</option>
          </select>
          <input class="inp mono" id="tskDue" type="date" style="flex:1" title="Due date (optional)" />
        </div>
      </div>
      <div class="sec-hdr">
        <div class="row">
          <button class="btn sm active" data-tfilter="open">Open</button>
          <button class="btn sm" data-tfilter="done">Done</button>
          <button class="btn sm" data-tfilter="all">All</button>
        </div>
        <button class="btn sm" id="btnClearDone">Clear Done</button>
      </div>
      <div id="tasksList"></div>
    </div>

    <!-- TAB 3: ALARMS -->
    <div class="pane" id="pane-alarms">
      <div class="card">
        <div class="row">
          <input class="inp mono" id="almTime" type="time" value="08:00" style="width:116px;font-size:14px;font-weight:700" />
          <input class="inp" id="almLabel" placeholder="Alarm label (e.g. Demo Standup)" style="flex:1" />
          <button class="btn primary" id="btnAddAlarm">Add</button>
        </div>
        <div class="wk-row mono" id="almDays">
          <button type="button" class="wk-btn" data-d="mon">M</button>
          <button type="button" class="wk-btn" data-d="tue">T</button>
          <button type="button" class="wk-btn" data-d="wed">W</button>
          <button type="button" class="wk-btn" data-d="thu">T</button>
          <button type="button" class="wk-btn" data-d="fri">F</button>
          <button type="button" class="wk-btn" data-d="sat">S</button>
          <button type="button" class="wk-btn" data-d="sun">S</button>
        </div>
        <div class="item-sub">Leave weekdays unselected for a one-shot alarm. Rings with chime + desktop alert even when closed.</div>
      </div>
      <div class="sec-hdr"><span>SCHEDULED ALARMS</span></div>
      <div id="alarmsList"></div>
    </div>

    <!-- TAB 4: TIMERS & STOPWATCH -->
    <div class="pane" id="pane-timers">
      <div class="sec-hdr"><span>QUICK COUNTDOWN PRESETS</span></div>
      <div class="presets mono">
        <button class="btn" data-preset="60">1m</button>
        <button class="btn" data-preset="180">3m</button>
        <button class="btn" data-preset="300">5m</button>
        <button class="btn" data-preset="600">10m</button>
        <button class="btn" data-preset="900">15m</button>
        <button class="btn" data-preset="1500">25m Pomo</button>
        <button class="btn" data-preset="2700">45m</button>
        <button class="btn" data-preset="3600">60m</button>
      </div>
      <div class="card">
        <div class="row">
          <input class="inp mono" id="tmrMin" type="number" min="0" max="999" value="5" style="width:66px" title="Minutes" />
          <span class="mono" style="color:var(--muted)">m</span>
          <input class="inp mono" id="tmrSec" type="number" min="0" max="59" value="0" style="width:62px" title="Seconds" />
          <span class="mono" style="color:var(--muted)">s</span>
          <input class="inp" id="tmrLabel" placeholder="Label" style="flex:1" />
          <button class="btn primary" id="btnAddTimer">Start</button>
        </div>
      </div>
      <div class="sec-hdr"><span>ACTIVE TIMERS</span></div>
      <div id="timersList"></div>

      <div class="sec-hdr" style="margin-top:6px"><span>STOPWATCH</span></div>
      <div class="card">
        <div class="sw-display mono" id="swDisplay">00:00.0</div>
        <div class="row" style="justify-content:center">
          <button class="btn primary" id="btnSwToggle">Start</button>
          <button class="btn" id="btnSwLap">Lap</button>
          <button class="btn" id="btnSwReset">Reset</button>
        </div>
        <div id="swLaps" class="mono" style="font-size:11px;color:var(--dim);max-height:84px;overflow-y:auto"></div>
      </div>
    </div>

    <!-- TAB 5: TIMEZONE & AUTO-SYNC -->
    <div class="pane" id="pane-tz">
      <div class="card">
        <div class="sec-hdr"><span>SYSTEM TIMEZONE</span><span id="tzNtp" class="mono">NTP</span></div>
        <div class="mono" id="tzCur" style="font-size:13px;color:var(--blue);font-weight:700">Detecting timezone...</div>
        <div class="row">
          <button class="btn" id="btnAutoTz" style="flex:1">Auto TZ: ...</button>
          <button class="btn" id="btnSyncTz">Sync Now</button>
        </div>
        <div class="row">
          <input class="inp mono" id="tzInput" list="tzOptions" placeholder="Timezone (e.g. America/New_York)" style="flex:1" />
          <datalist id="tzOptions"></datalist>
          <button class="btn primary" id="btnSetTz">Set</button>
        </div>
        <div class="msg mono" id="tzMsg"></div>
      </div>
    </div>
  </div>
</div>
<script>
(() => {
  const $ = (id) => document.getElementById(id);
  const pad2 = (n) => String(Math.floor(n)).padStart(2, "0");
  const esc = (s) => String(s || "").replace(/[&<>"']/g, (c) => ({ "&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;" }[c]));

  function todayStr() {
    const d = new Date();
    if (activeTz) {
      try {
        const parts = new Intl.DateTimeFormat("en-CA", { timeZone: activeTz, year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(d);
        const m = Object.fromEntries(parts.map(p => [p.type, p.value]));
        if (m.year && m.month && m.day) return `${m.year}-${m.month}-${m.day}`;
      } catch (_) {}
    }
    return `${d.getFullYear()}-${pad2(d.getMonth()+1)}-${pad2(d.getDate())}`;
  }

  let activeTz = "";
  let autoTz = true;
  let activeTab = "cal";
  let taskFilter = "open";
  let viewYear = new Date().getFullYear();
  let viewMonth = new Date().getMonth();
  let selectedDate = todayStr();
  let state = { events: [], tasks: [], alarms: [], timers: [], alerts: [], server_ts: Date.now()/1000 };
  let lastSyncMs = Date.now();
  let lastAlertKey = "";

  // Stopwatch state
  let swRunning = false, swElapsedMs = 0, swStartMs = 0, swLaps = [];

  function playWebChime() {
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      [523.25, 659.25, 783.99, 1046.5].forEach((f, idx) => {
        const osc = ctx.createOscillator(), g = ctx.createGain();
        osc.type = "sine"; osc.frequency.value = f;
        g.gain.setValueAtTime(0.001, ctx.currentTime + idx * 0.12);
        g.gain.exponentialRampToValueAtTime(0.14, ctx.currentTime + idx * 0.12 + 0.02);
        g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + idx * 0.12 + 0.55);
        osc.connect(g); g.connect(ctx.destination);
        osc.start(ctx.currentTime + idx * 0.12); osc.stop(ctx.currentTime + idx * 0.12 + 0.6);
      });
    } catch (_) {}
  }

  function switchTab(name) {
    activeTab = name;
    document.querySelectorAll(".tab").forEach(b => b.classList.toggle("active", b.dataset.tab === name));
    document.querySelectorAll(".pane").forEach(p => p.classList.toggle("active", p.id === "pane-" + name));
  }
  document.querySelectorAll(".tab").forEach(b => b.addEventListener("click", () => switchTab(b.dataset.tab)));
  $("hdrTzChip").addEventListener("click", () => switchTab("tz"));

  function tickClock() {
    const now = new Date();
    const tOpts = { hour: "2-digit", minute: "2-digit", second: "2-digit" };
    const dOpts = { weekday: "long", month: "long", day: "numeric", year: "numeric" };
    if (activeTz) { tOpts.timeZone = activeTz; dOpts.timeZone = activeTz; }
    try {
      $("clockTime").textContent = now.toLocaleTimeString([], tOpts);
      $("clockDate").textContent = now.toLocaleDateString([], dOpts);
    } catch (_) {
      $("clockTime").textContent = now.toLocaleTimeString();
      $("clockDate").textContent = now.toDateString();
    }
    if (activeTab === "timers") renderTimers();
  }

  function fmtDur(sec) {
    sec = Math.max(0, Math.ceil(sec));
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    return h > 0 ? `${pad2(h)}:${pad2(m)}:${pad2(s)}` : `${pad2(m)}:${pad2(s)}`;
  }

  function fmtNext(sec) {
    if (sec < 0) return "Off";
    if (sec < 60) return "Rings in <1m";
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60);
    return h > 0 ? `Rings in ${h}h ${m}m` : `Rings in ${m}m`;
  }

  function renderBadges() {
    const openT = (state.tasks || []).filter(t => !t.done).length;
    const onA = (state.alarms || []).filter(a => a.enabled).length;
    const runTm = (state.timers || []).filter(t => t.state === "running" || t.state === "ringing").length;
    const todayEv = (state.events || []).filter(e => e.date === todayStr()).length;
    [["bdgCal", todayEv], ["bdgTasks", openT], ["bdgAlarms", onA], ["bdgTimers", runTm]].forEach(([id, n]) => {
      const el = $(id); el.textContent = String(n); el.classList.toggle("zero", n === 0);
    });
  }

  function renderAlerts() {
    const alerts = state.alerts || [];
    const bar = $("alertBar");
    if (!alerts.length) { bar.classList.remove("show"); lastAlertKey = ""; return; }
    const top = alerts[0];
    $("alertTxt").textContent = `${top.title}`;
    $("btnAlertSnooze").style.display = top.kind === "alarm" ? "" : "none";
    bar.classList.add("show");
    const key = `${top.id}:${top.fired_at}`;
    if (key !== lastAlertKey) { lastAlertKey = key; playWebChime(); }
  }

  function renderGrid() {
    const tStr = todayStr();
    const first = new Date(viewYear, viewMonth, 1);
    $("monthLbl").textContent = first.toLocaleDateString([], { month: "long", year: "numeric" });
    const startDow = first.getDay();
    const daysInMonth = new Date(viewYear, viewMonth + 1, 0).getDate();
    const prevMonthDays = new Date(viewYear, viewMonth, 0).getDate();
    const evByDate = {};
    (state.events || []).forEach(e => { (evByDate[e.date] ||= []).push(e.color || "#38BDF8"); });
    const tskByDate = {};
    (state.tasks || []).forEach(t => { if (!t.done && t.due_date) tskByDate[t.due_date] = true; });

    const grid = $("daysGrid");
    grid.innerHTML = "";
    for (let i = 0; i < 42; i++) {
      const cell = document.createElement("div");
      cell.className = "day";
      let y = viewYear, m = viewMonth, dNum = 0;
      if (i < startDow) {
        dNum = prevMonthDays - startDow + 1 + i;
        m = viewMonth - 1; if (m < 0) { m = 11; y -= 1; }
        cell.classList.add("dim");
      } else if (i < startDow + daysInMonth) {
        dNum = i - startDow + 1;
      } else {
        dNum = i - (startDow + daysInMonth) + 1;
        m = viewMonth + 1; if (m > 11) { m = 0; y += 1; }
        cell.classList.add("dim");
      }
      const iso = `${y}-${pad2(m+1)}-${pad2(dNum)}`;
      if (iso === tStr) cell.classList.add("today");
      if (iso === selectedDate) cell.classList.add("selected");
      const numEl = document.createElement("span");
      numEl.textContent = String(dNum);
      cell.appendChild(numEl);
      const colors = (evByDate[iso] || []).slice(0, 3);
      if (tskByDate[iso]) colors.push("#F59E0B");
      if (colors.length) {
        const dots = document.createElement("div");
        dots.className = "dots";
        colors.slice(0, 3).forEach(col => {
          const dt = document.createElement("span");
          dt.className = "dot"; dt.style.background = col;
          dots.appendChild(dt);
        });
        cell.appendChild(dots);
      }
      cell.addEventListener("click", () => { selectedDate = iso; renderGrid(); renderDayAgenda(); });
      grid.appendChild(cell);
    }
  }

  function renderDayAgenda() {
    $("selDateLbl").textContent = selectedDate === todayStr() ? `TODAY · ${selectedDate}` : `SCHEDULE · ${selectedDate}`;
    const evs = (state.events || []).filter(e => e.date === selectedDate);
    const dueT = (state.tasks || []).filter(t => t.due_date === selectedDate && !t.done);
    const box = $("dayAgenda");
    if (!evs.length && !dueT.length) {
      box.innerHTML = `<div class="empty">No events or due tasks on ${esc(selectedDate)}. Click "+ Add Event" to schedule.</div>`;
      return;
    }
    box.innerHTML = evs.map(e => {
      const tm = e.start_time ? (e.end_time ? `${e.start_time}–${e.end_time}` : e.start_time) : "All day";
      const rem = e.remind_min >= 0 && e.start_time ? ` · alert ${e.remind_min}m` : "";
      return `<div class="item" style="border-left:3px solid ${esc(e.color || '#38BDF8')}">
        <div class="item-main">
          <div class="item-title">${esc(e.title)}</div>
          <div class="item-sub mono">${esc(tm)}${esc(rem)}${e.notes ? " · " + esc(e.notes) : ""}</div>
        </div>
        <button class="btn sm danger" data-del-ev="${esc(e.id)}">✕</button>
      </div>`;
    }).join("") + dueT.map(t => `<div class="item" style="border-left:3px solid var(--amber)">
      <div class="item-main">
        <div class="item-title">☐ ${esc(t.title)}</div>
        <div class="item-sub mono">Task due · ${esc(t.priority)}</div>
      </div>
      <button class="btn sm" data-tog-tsk="${esc(t.id)}">Done</button>
    </div>`).join("");
    box.querySelectorAll("[data-del-ev]").forEach(b => b.addEventListener("click", () => apiPost("/api/calendar/events", { action: "delete", id: b.dataset.delEv })));
    box.querySelectorAll("[data-tog-tsk]").forEach(b => b.addEventListener("click", () => apiPost("/api/calendar/tasks", { action: "toggle", id: b.dataset.togTsk })));
  }

  function renderTasks() {
    const all = state.tasks || [];
    const list = all.filter(t => taskFilter === "all" ? true : (taskFilter === "done" ? t.done : !t.done));
    const box = $("tasksList");
    if (!list.length) {
      box.innerHTML = `<div class="empty">${taskFilter === "done" ? "No completed tasks yet." : "All clear — add a task above."}</div>`;
      return;
    }
    box.innerHTML = list.map(t => `<div class="item">
      <button class="btn sm ${t.done ? 'active' : ''}" data-tog-tsk="${esc(t.id)}">${t.done ? '✓' : '○'}</button>
      <div class="item-main">
        <div class="item-title ${t.done ? 'done' : ''}">${esc(t.title)}</div>
        <div class="item-sub mono"><span class="prio ${esc(t.priority)}">${esc(t.priority)}</span>${t.due_date ? " · due " + esc(t.due_date) : ""}</div>
      </div>
      <button class="btn sm danger" data-del-tsk="${esc(t.id)}">✕</button>
    </div>`).join("");
    box.querySelectorAll("[data-tog-tsk]").forEach(b => b.addEventListener("click", () => apiPost("/api/calendar/tasks", { action: "toggle", id: b.dataset.togTsk })));
    box.querySelectorAll("[data-del-tsk]").forEach(b => b.addEventListener("click", () => apiPost("/api/calendar/tasks", { action: "delete", id: b.dataset.delTsk })));
  }

  function renderAlarms() {
    const list = state.alarms || [];
    const box = $("alarmsList");
    if (!list.length) {
      box.innerHTML = `<div class="empty">No alarms scheduled. Set a time above and click Add.</div>`;
      return;
    }
    box.innerHTML = list.map(a => {
      const daysTxt = (a.days && a.days.length) ? a.days.map(d => d.toUpperCase()).join(" ") : "Once";
      const sub = a.snoozed ? "Snoozed · " + fmtNext(a.next_in_sec) : (a.enabled ? fmtNext(a.next_in_sec) : "Disabled");
      return `<div class="item">
        <div class="item-main">
          <div class="item-title mono" style="font-size:15px">${esc(a.time_hm)} <span style="font-family:Inter,sans-serif;font-size:12px;font-weight:600;color:var(--dim)">· ${esc(a.label)}</span></div>
          <div class="item-sub mono">${esc(daysTxt)} · ${esc(sub)}</div>
        </div>
        <button class="btn sm ${a.enabled ? 'active' : ''}" data-tog-alm="${esc(a.id)}">${a.enabled ? 'ON' : 'OFF'}</button>
        <button class="btn sm danger" data-del-alm="${esc(a.id)}">✕</button>
      </div>`;
    }).join("");
    box.querySelectorAll("[data-tog-alm]").forEach(b => b.addEventListener("click", () => apiPost("/api/calendar/alarms", { action: "toggle", id: b.dataset.togAlm })));
    box.querySelectorAll("[data-del-alm]").forEach(b => b.addEventListener("click", () => apiPost("/api/calendar/alarms", { action: "delete", id: b.dataset.delAlm })));
  }

  function renderTimers() {
    const list = state.timers || [];
    const box = $("timersList");
    if (!list.length) {
      box.innerHTML = `<div class="empty">No active timers. Tap a quick preset or start a custom countdown above.</div>`;
      return;
    }
    const elapsedSinceSync = (Date.now() - lastSyncMs) / 1000.0;
    box.innerHTML = list.map(t => {
      const rem = t.state === "running" ? Math.max(0, Number(t.remaining_sec) - elapsedSinceSync) : Number(t.remaining_sec);
      const pct = t.duration_sec > 0 ? Math.max(0, Math.min(100, (rem / t.duration_sec) * 100)) : 0;
      const isRing = t.state === "ringing" || (t.state === "running" && rem <= 0);
      return `<div class="card">
        <div class="row" style="justify-content:space-between">
          <div>
            <div class="item-title">${esc(t.label)}</div>
            <div class="tmr-time mono ${isRing ? 'ringing' : ''}">${isRing ? '00:00 · DONE' : fmtDur(rem)}</div>
          </div>
          <div class="row">
            ${t.state === "running" ? `<button class="btn sm" data-tmr-act="pause" data-id="${esc(t.id)}">Pause</button>` : `<button class="btn sm primary" data-tmr-act="resume" data-id="${esc(t.id)}">Start</button>`}
            <button class="btn sm" data-tmr-act="add" data-id="${esc(t.id)}">+1m</button>
            <button class="btn sm" data-tmr-act="reset" data-id="${esc(t.id)}">↺</button>
            <button class="btn sm danger" data-tmr-act="delete" data-id="${esc(t.id)}">✕</button>
          </div>
        </div>
        <div class="prog-bg"><div class="prog-fill" style="width:${pct.toFixed(1)}%"></div></div>
      </div>`;
    }).join("");
    box.querySelectorAll("[data-tmr-act]").forEach(b => b.addEventListener("click", () => {
      apiPost("/api/calendar/timers", { action: b.dataset.tmrAct, id: b.dataset.id, add_sec: 60 });
    }));
  }

  function renderAll() {
    renderBadges(); renderAlerts(); renderGrid(); renderDayAgenda(); renderTasks(); renderAlarms(); renderTimers();
  }

  async function refreshState() {
    try {
      const r = await fetch("/api/calendar/state");
      const d = await r.json();
      if (d && d.ok) { state = d; lastSyncMs = Date.now(); renderAll(); }
    } catch (_) {}
  }

  async function apiPost(url, payload) {
    try {
      const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
      const d = await r.json();
      if (d && d.state) { state = d.state; lastSyncMs = Date.now(); renderAll(); }
      else await refreshState();
      return d;
    } catch (_) { return null; }
  }

  // Timezone handlers
  function applyTzState(d) {
    if (!d || typeof d !== "object") return;
    if (d.timezone) {
      activeTz = d.timezone;
      $("tzInput").value = d.timezone;
      const city = d.last_city ? (" · " + d.last_city) : "";
      const off = d.utc_offset ? (" (" + d.utc_offset + ")") : "";
      $("tzCur").textContent = d.timezone + off + city;
      $("hdrTzText").textContent = d.timezone + (d.abbr ? " · " + d.abbr : "");
    }
    autoTz = !!d.auto_timezone;
    const ab = $("btnAutoTz");
    ab.textContent = "Auto TZ: " + (autoTz ? "ON" : "OFF");
    ab.classList.toggle("active", autoTz);
    $("tzNtp").textContent = d.ntp_synced ? "NTP ●" : (d.ntp ? "NTP" : "MANUAL");
    $("hdrNtpDot").style.background = d.ntp_synced ? "var(--green)" : "var(--amber)";
    if (Array.isArray(d.timezones) && d.timezones.length && !$("tzOptions").children.length) {
      $("tzOptions").innerHTML = d.timezones.map(z => `<option value="${esc(z)}"></option>`).join("");
    }
    tickClock();
  }
  async function loadTz() { try { applyTzState(await (await fetch("/api/system/timezone")).json()); } catch (_) {} }
  async function postTz(payload, busy) {
    $("tzMsg").textContent = busy;
    try {
      const d = await (await fetch("/api/system/timezone", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) })).json();
      applyTzState(d);
      $("tzMsg").textContent = d.ok ? ("Synced: " + (d.timezone || activeTz)) : ("Error: " + (d.error || "failed"));
    } catch (e) { $("tzMsg").textContent = "Error: " + e; }
  }

  // Wire UI actions
  $("btnPrev").addEventListener("click", () => { viewMonth -= 1; if (viewMonth < 0) { viewMonth = 11; viewYear -= 1; } renderGrid(); });
  $("btnNext").addEventListener("click", () => { viewMonth += 1; if (viewMonth > 11) { viewMonth = 0; viewYear += 1; } renderGrid(); });
  $("btnToday").addEventListener("click", () => { const n = new Date(); viewYear = n.getFullYear(); viewMonth = n.getMonth(); selectedDate = todayStr(); renderGrid(); renderDayAgenda(); });
  $("btnToggleEvForm").addEventListener("click", () => { const f = $("evForm"); f.style.display = f.style.display === "none" ? "flex" : "none"; if (f.style.display === "flex") $("evTitle").focus(); });
  $("btnSaveEv").addEventListener("click", async () => {
    const title = $("evTitle").value.trim(); if (!title) return;
    await apiPost("/api/calendar/events", {
      action: "create", title, date: selectedDate,
      start_time: $("evStart").value, end_time: $("evEnd").value,
      remind_min: Number($("evRemind").value), notes: $("evNotes").value.trim(),
    });
    $("evTitle").value = ""; $("evNotes").value = ""; $("evForm").style.display = "none";
  });
  $("evTitle").addEventListener("keydown", (e) => { if (e.key === "Enter") $("btnSaveEv").click(); });

  $("btnAddTask").addEventListener("click", async () => {
    const title = $("tskTitle").value.trim(); if (!title) return;
    await apiPost("/api/calendar/tasks", { action: "create", title, priority: $("tskPrio").value, due_date: $("tskDue").value });
    $("tskTitle").value = "";
  });
  $("tskTitle").addEventListener("keydown", (e) => { if (e.key === "Enter") $("btnAddTask").click(); });
  document.querySelectorAll("[data-tfilter]").forEach(b => b.addEventListener("click", () => {
    taskFilter = b.dataset.tfilter;
    document.querySelectorAll("[data-tfilter]").forEach(x => x.classList.toggle("active", x === b));
    renderTasks();
  }));
  $("btnClearDone").addEventListener("click", () => apiPost("/api/calendar/tasks", { action: "clear_done" }));

  document.querySelectorAll("#almDays .wk-btn").forEach(b => b.addEventListener("click", () => b.classList.toggle("on")));
  $("btnAddAlarm").addEventListener("click", async () => {
    const time_hm = $("almTime").value; if (!time_hm) return;
    const days = [...document.querySelectorAll("#almDays .wk-btn.on")].map(b => b.dataset.d);
    await apiPost("/api/calendar/alarms", { action: "create", time_hm, label: $("almLabel").value.trim() || "Alarm", days });
    $("almLabel").value = "";
    document.querySelectorAll("#almDays .wk-btn.on").forEach(b => b.classList.remove("on"));
  });

  document.querySelectorAll("[data-preset]").forEach(b => b.addEventListener("click", () => {
    const sec = Number(b.dataset.preset);
    apiPost("/api/calendar/timers", { action: "create", duration_sec: sec, label: b.textContent + " Timer" });
  }));
  $("btnAddTimer").addEventListener("click", async () => {
    const sec = (Number($("tmrMin").value) || 0) * 60 + (Number($("tmrSec").value) || 0);
    if (sec <= 0) return;
    await apiPost("/api/calendar/timers", { action: "create", duration_sec: sec, label: $("tmrLabel").value.trim() || `${fmtDur(sec)} Timer` });
    $("tmrLabel").value = "";
  });

  $("btnAlertDismiss").addEventListener("click", () => {
    const top = (state.alerts || [])[0];
    apiPost("/api/calendar/alerts", { action: "dismiss", id: top ? top.id : "" });
  });
  $("btnAlertSnooze").addEventListener("click", () => {
    const top = (state.alerts || [])[0];
    if (top) apiPost("/api/calendar/alerts", { action: "snooze", id: top.id, minutes: 5 });
  });

  // Stopwatch
  function fmtSw(ms) {
    const totalCs = Math.floor(ms / 100), cs = totalCs % 10, sec = Math.floor(totalCs / 10) % 60, min = Math.floor(totalCs / 600);
    return `${pad2(min)}:${pad2(sec)}.${cs}`;
  }
  function tickSw() {
    if (!swRunning) return;
    $("swDisplay").textContent = fmtSw(swElapsedMs + (performance.now() - swStartMs));
  }
  $("btnSwToggle").addEventListener("click", () => {
    if (swRunning) { swElapsedMs += performance.now() - swStartMs; swRunning = false; $("btnSwToggle").textContent = "Resume"; }
    else { swStartMs = performance.now(); swRunning = true; $("btnSwToggle").textContent = "Pause"; }
  });
  $("btnSwLap").addEventListener("click", () => {
    const ms = swRunning ? (swElapsedMs + (performance.now() - swStartMs)) : swElapsedMs;
    if (ms <= 0) return;
    swLaps.unshift(`#${swLaps.length + 1}  ${fmtSw(ms)}`);
    $("swLaps").innerHTML = swLaps.map(l => `<div style="padding:2px 0;border-bottom:1px solid var(--line)">${esc(l)}</div>`).join("");
  });
  $("btnSwReset").addEventListener("click", () => {
    swRunning = false; swElapsedMs = 0; swLaps = [];
    $("swDisplay").textContent = "00:00.0"; $("btnSwToggle").textContent = "Start"; $("swLaps").innerHTML = "";
  });

  $("btnAutoTz").addEventListener("click", () => postTz({ action: "auto", enabled: !autoTz }, autoTz ? "Disabling auto-timezone..." : "Enabling & syncing timezone..."));
  $("btnSyncTz").addEventListener("click", () => postTz({ action: "sync", force: true }, "Detecting timezone from network..."));
  $("btnSetTz").addEventListener("click", () => { const tz = $("tzInput").value.trim(); if (tz) postTz({ action: "set", timezone: tz }, "Applying " + tz + "..."); });
  $("tzInput").addEventListener("keydown", (e) => { if (e.key === "Enter") $("btnSetTz").click(); });
  $("btnClose").addEventListener("click", () => window.close());
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") window.close();
    if (document.activeElement && ["INPUT","TEXTAREA","SELECT"].includes(document.activeElement.tagName)) return;
    const map = { "1": "cal", "2": "tasks", "3": "alarms", "4": "timers", "5": "tz" };
    if (map[e.key]) switchTab(map[e.key]);
  });

  loadTz();
  refreshState();
  tickClock();
  setInterval(tickClock, 500);
  setInterval(tickSw, 100);
  setInterval(refreshState, 2000);
})();
</script>
</body>
</html>
"""
