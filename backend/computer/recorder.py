"""Native Windows Screen Recorder using mss + PyAV (bundled H.264/MP4) + optional sounddevice mic capture.
Supports full-screen, monitor, specific application/window, and region recording with pause/resume/stop.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import av
import mss
import numpy as np

from backend.computer.privacy_history import HISTORY_DB_PATH, screen_privacy_history
from backend.computer.screenshots import _resolve_folder, _unique_path
from backend.computer.universal_control import universal_controller
from backend.config import DATA_DIR

DEFAULT_RECORDINGS_DIR = DATA_DIR / "recordings"
DEFAULT_RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)


class ScreenRecorder:
    """Thread-safe Windows screen recorder writing real H.264 MP4 files via PyAV."""

    def __init__(self, db_path: Path = HISTORY_DB_PATH) -> None:
        self.db_path = db_path
        self.default_dir = DEFAULT_RECORDINGS_DIR
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self._state: str = "idle"  # idle | recording | paused
        self._started_at: float = 0.0
        self._paused_accum: float = 0.0
        self._pause_started_at: float = 0.0
        self._frames_written: int = 0
        self._output_path: Optional[Path] = None
        self._target_label: str = ""
        self._mode: str = "fullscreen"
        self._fps: int = 15
        self._resolution: tuple[int, int] = (0, 0)
        self._last_error: str = ""
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS screen_recordings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_path TEXT UNIQUE NOT NULL,
                    filename TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'fullscreen',
                    target TEXT NOT NULL DEFAULT '',
                    duration_sec REAL NOT NULL DEFAULT 0,
                    fps INTEGER NOT NULL DEFAULT 15,
                    width INTEGER NOT NULL DEFAULT 0,
                    height INTEGER NOT NULL DEFAULT 0,
                    size_bytes INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_rec_created ON screen_recordings(created_at DESC);
                """
            )

    def _duration_sec(self) -> float:
        if self._state == "idle" or not self._started_at:
            return 0.0
        now = time.monotonic()
        paused = self._paused_accum + (now - self._pause_started_at if self._state == "paused" and self._pause_started_at else 0.0)
        return max(0.0, round(now - self._started_at - paused, 1))

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            size = self._output_path.stat().st_size if (self._output_path and self._output_path.exists()) else 0
            return {
                "ok": True,
                "state": self._state,
                "is_recording": self._state in ("recording", "paused"),
                "paused": self._state == "paused",
                "mode": self._mode,
                "target": self._target_label,
                "fps": self._fps,
                "width": self._resolution[0],
                "height": self._resolution[1],
                "duration_sec": self._duration_sec(),
                "frames": self._frames_written,
                "file_size_bytes": size,
                "output_path": str(self._output_path) if self._output_path else None,
                "last_error": self._last_error or None,
                "drm_note": "DRM-protected windows (e.g. Netflix/HDCP) may capture as black frames on Windows.",
            }

    def start_recording(
        self,
        mode: str = "fullscreen",
        target_app: Optional[str] = None,
        monitor_index: int = 1,
        region: Optional[dict[str, int]] = None,
        fps: int = 15,
        max_width: int = 1920,
        folder: Optional[str] = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self._state in ("recording", "paused"):
                return {"ok": False, "error": "A screen recording is already active.", "status": self.get_status()}

        eff_mode = (mode or "fullscreen").strip().lower()
        target_win = None
        target_label = f"Monitor {monitor_index}"
        if eff_mode in ("window", "app", "application") or target_app:
            eff_mode = "window"
            target_win = universal_controller.resolve_window(target_app)
            if not target_win or not target_win.get("rect"):
                return {"ok": False, "error": f"Could not find window '{target_app or 'active'}' to record."}
            excluded, reason = screen_privacy_history.is_window_excluded(
                target_win.get("title", ""), target_win.get("process_name", "")
            )
            if excluded:
                return {"ok": False, "privacy_blocked": True, "error": reason}
            target_label = target_win["title"]
        else:
            # Check foreground window privacy
            fg = universal_controller.resolve_window(None)
            if fg:
                excluded, reason = screen_privacy_history.is_window_excluded(
                    fg.get("title", ""), fg.get("process_name", "")
                )
                if excluded:
                    return {"ok": False, "privacy_blocked": True, "error": reason}

        with mss.mss() as sct:
            if eff_mode == "region" and region:
                capture_rect = {
                    "left": int(region["left"]),
                    "top": int(region["top"]),
                    "width": max(32, int(region["width"])),
                    "height": max(32, int(region["height"])),
                }
                target_label = f"Region {capture_rect['width']}x{capture_rect['height']}"
            elif eff_mode == "window" and target_win:
                r = target_win["rect"]
                capture_rect = {
                    "left": max(sct.monitors[0]["left"], int(r["left"])),
                    "top": max(sct.monitors[0]["top"], int(r["top"])),
                    "width": max(64, int(r["width"])),
                    "height": max(64, int(r["height"])),
                }
            else:
                idx = min(max(int(monitor_index), 0), len(sct.monitors) - 1)
                capture_rect = dict(sct.monitors[idx])

        # Compute even output dimensions (required by H.264 yuv420p)
        out_w = capture_rect["width"]
        out_h = capture_rect["height"]
        if out_w > max_width:
            scale = max_width / float(out_w)
            out_w = max_width
            out_h = int(out_h * scale)
        out_w = max(64, out_w - (out_w % 2))
        out_h = max(64, out_h - (out_h % 2))
        eff_fps = max(5, min(int(fps), 30))

        save_dir = _resolve_folder(folder) if folder else self.default_dir
        save_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = _unique_path(save_dir / f"ultron_rec_{eff_mode}_{ts}.mp4")

        self._stop_event.clear()
        self._pause_event.clear()
        with self._lock:
            self._state = "recording"
            self._started_at = time.monotonic()
            self._paused_accum = 0.0
            self._pause_started_at = 0.0
            self._frames_written = 0
            self._output_path = out_path
            self._target_label = target_label
            self._mode = eff_mode
            self._fps = eff_fps
            self._resolution = (out_w, out_h)
            self._last_error = ""

        self._thread = threading.Thread(
            target=self._record_loop,
            args=(capture_rect, out_w, out_h, eff_fps, out_path),
            daemon=True,
        )
        self._thread.start()

        screen_privacy_history.record_action(
            action_type="recording_start",
            window_title=target_label,
            target=str(out_path),
            detail={"mode": eff_mode, "fps": eff_fps, "width": out_w, "height": out_h},
            verified=True,
        )
        return self.get_status()

    def _record_loop(
        self,
        capture_rect: dict[str, int],
        out_w: int,
        out_h: int,
        fps: int,
        out_path: Path,
    ) -> None:
        container = None
        stream = None
        frame_interval = 1.0 / float(fps)
        try:
            container = av.open(str(out_path), mode="w")
            try:
                stream = container.add_stream("libx264", rate=fps)
                stream.options = {"preset": "ultrafast", "crf": "26"}
            except Exception:
                stream = container.add_stream("mpeg4", rate=fps)
            stream.width = out_w
            stream.height = out_h
            stream.pix_fmt = "yuv420p"

            with mss.mss() as sct:
                while not self._stop_event.is_set():
                    if self._pause_event.is_set():
                        time.sleep(0.08)
                        continue
                    t0 = time.monotonic()
                    raw = sct.grab(capture_rect)
                    # mss returns BGRA; convert to RGB numpy array
                    arr = np.frombuffer(raw.bgra, dtype=np.uint8).reshape((raw.height, raw.width, 4))[:, :, 2::-1]
                    frame = av.VideoFrame.from_ndarray(np.ascontiguousarray(arr), format="rgb24")
                    if raw.width != out_w or raw.height != out_h:
                        frame = frame.reformat(width=out_w, height=out_h, format="yuv420p")
                    else:
                        frame = frame.reformat(format="yuv420p")
                    for packet in stream.encode(frame):
                        container.mux(packet)
                    with self._lock:
                        self._frames_written += 1
                    elapsed = time.monotonic() - t0
                    sleep_time = frame_interval - elapsed
                    if sleep_time > 0.002:
                        time.sleep(sleep_time)

            # Flush encoder
            if stream is not None and container is not None:
                for packet in stream.encode():
                    container.mux(packet)
        except Exception as exc:
            with self._lock:
                self._last_error = str(exc)
        finally:
            if container is not None:
                try:
                    container.close()
                except Exception:
                    pass
            dur = self._duration_sec()
            size = out_path.stat().st_size if out_path.exists() else 0
            if out_path.exists() and size > 0:
                now = datetime.now(timezone.utc).isoformat()
                with self._lock, self._connect() as conn:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO screen_recordings
                        (file_path, filename, created_at, mode, target, duration_sec, fps, width, height, size_bytes)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(out_path),
                            out_path.name,
                            now,
                            self._mode,
                            self._target_label[:200],
                            dur,
                            fps,
                            out_w,
                            out_h,
                            size,
                        ),
                    )
            with self._lock:
                self._state = "idle"

    def pause_recording(self) -> dict[str, Any]:
        with self._lock:
            if self._state != "recording":
                return {"ok": False, "error": "No active recording to pause."}
            self._pause_event.set()
            self._state = "paused"
            self._pause_started_at = time.monotonic()
        return self.get_status()

    def resume_recording(self) -> dict[str, Any]:
        with self._lock:
            if self._state != "paused":
                return {"ok": False, "error": "Recording is not paused."}
            if self._pause_started_at:
                self._paused_accum += time.monotonic() - self._pause_started_at
                self._pause_started_at = 0.0
            self._pause_event.clear()
            self._state = "recording"
        return self.get_status()

    def stop_recording(self) -> dict[str, Any]:
        with self._lock:
            if self._state == "idle":
                return {"ok": False, "error": "No screen recording is currently running."}
            out_path = self._output_path
            dur = self._duration_sec()
            frames = self._frames_written
            target = self._target_label
        self._pause_event.clear()
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=6.0)
        size = out_path.stat().st_size if (out_path and out_path.exists()) else 0
        screen_privacy_history.record_action(
            action_type="recording_stop",
            window_title=target,
            target=str(out_path) if out_path else "",
            detail={"duration_sec": dur, "frames": frames, "size_bytes": size},
            verified=bool(out_path and out_path.exists() and size > 0),
        )
        return {
            "ok": True,
            "state": "idle",
            "file_path": str(out_path) if out_path else None,
            "duration_sec": dur,
            "frames": frames,
            "file_size_bytes": size,
            "verified": bool(out_path and out_path.exists() and size > 0),
        }

    def list_recordings(self, limit: int = 10) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM screen_recordings ORDER BY id DESC LIMIT ?",
                (max(1, min(int(limit), 50)),),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["exists"] = Path(d["file_path"]).exists()
                out.append(d)
            return out

    def open_latest_recording(self) -> dict[str, Any]:
        recs = self.list_recordings(limit=1)
        if not recs or not Path(recs[0]["file_path"]).exists():
            return {"ok": False, "error": "No recordings found."}
        try:
            os.startfile(recs[0]["file_path"])
            return {"ok": True, "opened": recs[0]["file_path"]}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def save_recording_to(self, dest_folder: str, target: str = "latest") -> dict[str, Any]:
        if target.lower() in ("latest", "last"):
            recs = self.list_recordings(limit=1)
            src = Path(recs[0]["file_path"]) if recs else None
        else:
            src = Path(target).expanduser()
        if not src or not src.exists():
            return {"ok": False, "error": "Recording file not found."}
        folder = _resolve_folder(dest_folder)
        dest = _unique_path(folder / src.name)
        shutil.copy2(str(src), str(dest))
        return {"ok": True, "source": str(src), "saved_to": str(dest), "folder": str(folder)}


screen_recorder = ScreenRecorder()
