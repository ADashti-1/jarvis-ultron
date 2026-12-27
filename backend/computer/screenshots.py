"""Advanced Windows Screenshot System & SQLite Metadata Manager.
Supports fullscreen, active/specific window, multi-monitor, region, half/section,
delayed capture, browser full-page capture, annotation/cropping, comparison, and management.
"""
from __future__ import annotations

import base64
import io
import os
import shutil
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import mss
import numpy as np
from PIL import Image, ImageDraw

from backend.computer.privacy_history import HISTORY_DB_PATH, screen_privacy_history
from backend.computer.universal_control import universal_controller
from backend.config import DATA_DIR

DEFAULT_SCREENSHOTS_DIR = DATA_DIR / "screenshots"
DEFAULT_SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)


def _resolve_folder(folder_hint: Optional[str]) -> Path:
    if not folder_hint or not folder_hint.strip():
        return DEFAULT_SCREENSHOTS_DIR
    raw = folder_hint.strip().strip('"').strip("'")
    low = raw.lower()
    home = Path.home()
    known = {
        "downloads": home / "Downloads",
        "desktop": home / "Desktop",
        "documents": home / "Documents",
        "pictures": home / "Pictures",
        "screenshots": DEFAULT_SCREENSHOTS_DIR,
    }
    if low in known:
        known[low].mkdir(parents=True, exist_ok=True)
        return known[low]
    p = Path(raw).expanduser()
    if p.is_absolute():
        p.mkdir(parents=True, exist_ok=True)
        return p
    # Check common project locations (home, Desktop, Documents) for named folders like "Manta Vision"
    for base in (home, home / "Desktop", home / "Documents", home / "Downloads"):
        cand = base / raw
        if cand.exists() and cand.is_dir():
            return cand
        # Fuzzy substring match on direct children
        try:
            for child in base.iterdir():
                if child.is_dir() and low in child.name.lower():
                    return child
        except Exception:
            pass
    fallback = DEFAULT_SCREENSHOTS_DIR / raw
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def _unique_path(dest: Path, overwrite: bool = False) -> Path:
    if overwrite or not dest.exists():
        return dest
    stem, suffix = dest.stem, dest.suffix
    idx = 2
    while True:
        cand = dest.with_name(f"{stem}_{idx}{suffix}")
        if not cand.exists():
            return cand
        idx += 1


def _make_thumbnail_data_url(img: Image.Image, max_width: int = 420) -> str:
    thumb = img.copy()
    if thumb.width > max_width:
        ratio = max_width / float(thumb.width)
        thumb = thumb.resize((max_width, max(1, int(thumb.height * ratio))))
    buf = io.BytesIO()
    thumb.save(buf, format="JPEG", quality=76)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


class ScreenshotManager:
    """Captures, catalogs, annotates, compares, and manages Windows screenshots."""

    def __init__(self, db_path: Path = HISTORY_DB_PATH) -> None:
        self.db_path = db_path
        self.default_dir = DEFAULT_SCREENSHOTS_DIR
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS screenshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_path TEXT UNIQUE NOT NULL,
                    filename TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'fullscreen',
                    app_name TEXT NOT NULL DEFAULT '',
                    window_title TEXT NOT NULL DEFAULT '',
                    width INTEGER NOT NULL DEFAULT 0,
                    height INTEGER NOT NULL DEFAULT 0,
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    source_url TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_ss_created ON screenshots(created_at DESC);
                """
            )

    def _register_screenshot(
        self,
        out_path: Path,
        mode: str,
        app_name: str,
        window_title: str,
        width: int,
        height: int,
        source_url: str = "",
        notes: str = "",
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        size_bytes = out_path.stat().st_size if out_path.exists() else 0
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT OR REPLACE INTO screenshots
                (file_path, filename, created_at, mode, app_name, window_title, width, height, size_bytes, source_url, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(out_path),
                    out_path.name,
                    now,
                    mode,
                    app_name[:120],
                    window_title[:240],
                    int(width),
                    int(height),
                    int(size_bytes),
                    source_url[:500],
                    notes[:500],
                ),
            )
            ss_id = int(cur.lastrowid or 0)
        return {
            "id": ss_id,
            "file_path": str(out_path),
            "filename": out_path.name,
            "created_at": now,
            "mode": mode,
            "app_name": app_name,
            "window_title": window_title,
            "width": width,
            "height": height,
            "size_bytes": size_bytes,
            "source_url": source_url,
            "notes": notes,
        }

    def capture(
        self,
        mode: str = "fullscreen",
        target_app: Optional[str] = None,
        monitor_index: int = 1,
        region: Optional[dict[str, int]] = None,
        section: Optional[str] = None,
        delay_sec: float = 0.0,
        folder: Optional[str] = None,
        filename: Optional[str] = None,
        overwrite: bool = False,
        include_thumbnail: bool = True,
    ) -> dict[str, Any]:
        """Capture a real Windows screenshot in any supported mode."""
        if delay_sec and delay_sec > 0:
            time.sleep(min(float(delay_sec), 30.0))

        eff_mode = (mode or "fullscreen").strip().lower()
        win_info = universal_controller.resolve_window(target_app) if (target_app or eff_mode in ("active_window", "app_window", "window", "section")) else universal_controller.resolve_window(None)
        app_name = win_info.get("process_name", "") if win_info else ""
        window_title = win_info.get("title", "") if win_info else ""

        # Privacy check
        excluded, reason = screen_privacy_history.is_window_excluded(window_title, app_name)
        if excluded:
            return {"ok": False, "privacy_blocked": True, "error": reason}

        save_dir = _resolve_folder(folder) if folder else self.default_dir
        save_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_name = filename.strip() if filename else f"ultron_{eff_mode}_{ts}.png"
        if not safe_name.lower().endswith(".png"):
            safe_name += ".png"
        out_path = _unique_path(save_dir / safe_name, overwrite=overwrite)

        img: Optional[Image.Image] = None

        with mss.mss() as sct:
            if eff_mode == "all_monitors":
                target = sct.monitors[0]
            elif eff_mode == "region" and region:
                target = {
                    "left": int(region["left"]),
                    "top": int(region["top"]),
                    "width": max(8, int(region["width"])),
                    "height": max(8, int(region["height"])),
                }
            elif eff_mode in ("active_window", "app_window", "window"):
                if not win_info or not win_info.get("rect"):
                    return {"ok": False, "error": f"Window '{target_app or 'active'}' not found for screenshot."}
                if target_app:
                    universal_controller.manage_window("focus", target=win_info["title"])
                    time.sleep(0.15)
                r = win_info["rect"]
                target = {
                    "left": max(sct.monitors[0]["left"], int(r["left"])),
                    "top": max(sct.monitors[0]["top"], int(r["top"])),
                    "width": max(16, int(r["width"])),
                    "height": max(16, int(r["height"])),
                }
            else:
                idx = min(max(int(monitor_index), 0), len(sct.monitors) - 1)
                target = dict(sct.monitors[idx])

            # Optional section cropping (top_half, bottom_half, left_half, right_half)
            if section:
                sec = section.strip().lower()
                if sec in ("bottom_half", "bottom"):
                    target = {
                        "left": target["left"],
                        "top": target["top"] + target["height"] // 2,
                        "width": target["width"],
                        "height": max(16, target["height"] // 2),
                    }
                    eff_mode = "bottom_half"
                elif sec in ("top_half", "top"):
                    target = {
                        "left": target["left"],
                        "top": target["top"],
                        "width": target["width"],
                        "height": max(16, target["height"] // 2),
                    }
                    eff_mode = "top_half"
                elif sec in ("left_half", "left"):
                    target = {
                        "left": target["left"],
                        "top": target["top"],
                        "width": max(16, target["width"] // 2),
                        "height": target["height"],
                    }
                    eff_mode = "left_half"
                elif sec in ("right_half", "right"):
                    target = {
                        "left": target["left"] + target["width"] // 2,
                        "top": target["top"],
                        "width": max(16, target["width"] // 2),
                        "height": target["height"],
                    }
                    eff_mode = "right_half"

            # Highlight captured region briefly if it's a sub-region or window
            if eff_mode in ("region", "active_window", "app_window", "window", "bottom_half", "top_half"):
                screen_privacy_history.highlight_rect(
                    target["left"], target["top"], target["width"], target["height"], duration_ms=260
                )

            raw = sct.grab(target)
            img = Image.frombytes("RGB", raw.size, raw.rgb)

        img.save(out_path, format="PNG")
        meta = self._register_screenshot(
            out_path=out_path,
            mode=eff_mode,
            app_name=app_name,
            window_title=window_title,
            width=img.width,
            height=img.height,
        )
        screen_privacy_history.record_action(
            action_type="screenshot",
            app_name=app_name,
            window_title=window_title,
            target=str(out_path),
            detail={"mode": eff_mode, "width": img.width, "height": img.height},
            verified=out_path.exists(),
        )
        result = {"ok": True, **meta}
        if include_thumbnail:
            result["thumbnail_data_url"] = _make_thumbnail_data_url(img)
        return result

    async def capture_full_page_browser(
        self,
        folder: Optional[str] = None,
        filename: Optional[str] = None,
    ) -> dict[str, Any]:
        """Capture a full-page browser screenshot via Playwright/CDP if connected, else active Chrome window."""
        from backend.computer.browser import browser_automation

        save_dir = _resolve_folder(folder) if folder else self.default_dir
        save_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_name = filename.strip() if filename else f"ultron_fullpage_{ts}.png"
        if not safe_name.lower().endswith(".png"):
            safe_name += ".png"
        out_path = _unique_path(save_dir / safe_name, overwrite=False)

        try:
            page = await browser_automation._ensure_page()
            if page is not None:
                title = await page.title()
                url = page.url
                excluded, reason = screen_privacy_history.is_window_excluded(title, "chrome.exe")
                if excluded:
                    return {"ok": False, "privacy_blocked": True, "error": reason}
                await page.screenshot(path=str(out_path), full_page=True)
                img = Image.open(out_path)
                meta = self._register_screenshot(
                    out_path=out_path,
                    mode="full_page",
                    app_name="chrome.exe",
                    window_title=title,
                    width=img.width,
                    height=img.height,
                    source_url=url,
                )
                return {
                    "ok": True,
                    **meta,
                    "thumbnail_data_url": _make_thumbnail_data_url(img),
                }
        except Exception:
            pass

        # Fallback to active Chrome window capture
        return self.capture(mode="app_window", target_app="chrome", folder=folder, filename=filename)

    def annotate(
        self,
        target: str = "latest",
        crop_rect: Optional[dict[str, int]] = None,
        highlight_rects: Optional[list[dict[str, int]]] = None,
        label: Optional[str] = None,
    ) -> dict[str, Any]:
        """Crop and/or draw highlight boxes & labels onto a screenshot, saving a new file."""
        src = self._resolve_screenshot_path(target)
        if not src or not src.exists():
            return {"ok": False, "error": f"Screenshot '{target}' not found."}

        img = Image.open(src).convert("RGB")
        if crop_rect:
            l = max(0, int(crop_rect.get("left", 0)))
            t = max(0, int(crop_rect.get("top", 0)))
            r = min(img.width, l + int(crop_rect.get("width", img.width)))
            b = min(img.height, t + int(crop_rect.get("height", img.height)))
            if r > l and b > t:
                img = img.crop((l, t, r, b))

        draw = ImageDraw.Draw(img)
        for hr in highlight_rects or []:
            x1 = int(hr.get("left", 0))
            y1 = int(hr.get("top", 0))
            x2 = x1 + int(hr.get("width", 100))
            y2 = y1 + int(hr.get("height", 40))
            draw.rectangle([x1, y1, x2, y2], outline=(0, 229, 255), width=4)
        if label:
            draw.rectangle([12, 12, min(img.width - 12, 24 + len(label) * 8), 40], fill=(7, 16, 32), outline=(0, 229, 255), width=2)
            draw.text((20, 20), label, fill=(224, 247, 255))

        out_path = _unique_path(src.with_name(f"{src.stem}_annotated.png"), overwrite=False)
        img.save(out_path, format="PNG")
        meta = self._register_screenshot(
            out_path=out_path,
            mode="annotated",
            app_name="",
            window_title=f"Annotated {src.name}",
            width=img.width,
            height=img.height,
            notes=label or "Annotated screenshot",
        )
        return {"ok": True, **meta, "thumbnail_data_url": _make_thumbnail_data_url(img)}

    # ---- Screenshot Management ----

    def _resolve_screenshot_path(self, target: str = "latest") -> Optional[Path]:
        t = (target or "latest").strip()
        if t.lower() in ("latest", "last", "recent"):
            rows = self.list_screenshots(limit=1)
            return Path(rows[0]["file_path"]) if rows else None
        p = Path(t).expanduser()
        if p.exists():
            return p
        # Try matching by id or filename in DB
        with self._lock, self._connect() as conn:
            if t.isdigit():
                row = conn.execute("SELECT file_path FROM screenshots WHERE id = ?", (int(t),)).fetchone()
                if row:
                    return Path(row["file_path"])
            row = conn.execute(
                "SELECT file_path FROM screenshots WHERE filename LIKE ? ORDER BY id DESC LIMIT 1",
                (f"%{t}%",),
            ).fetchone()
            if row:
                return Path(row["file_path"])
        return None

    def list_screenshots(
        self,
        limit: int = 10,
        query: str = "",
        date_filter: str = "",
        include_thumbnails: bool = False,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM screenshots WHERE 1=1"
        params: list[Any] = []
        if query:
            q = f"%{query.strip()}%"
            sql += " AND (filename LIKE ? OR app_name LIKE ? OR window_title LIKE ? OR notes LIKE ?)"
            params.extend([q, q, q, q])
        if date_filter:
            df = date_filter.strip().lower()
            now_utc = datetime.now(timezone.utc)
            if df == "today":
                prefix = now_utc.strftime("%Y-%m-%d")
            elif df == "yesterday":
                prefix = (now_utc - timedelta(days=1)).strftime("%Y-%m-%d")
            else:
                prefix = df
            sql += " AND created_at LIKE ?"
            params.append(f"{prefix}%")
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(int(limit), 100)))

        with self._lock, self._connect() as conn:
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]

        # Filter to existing files and optionally attach thumbnails
        valid: list[dict[str, Any]] = []
        for r in rows:
            p = Path(r["file_path"])
            r["exists"] = p.exists()
            if include_thumbnails and p.exists():
                try:
                    with Image.open(p) as im:
                        r["thumbnail_data_url"] = _make_thumbnail_data_url(im, max_width=240)
                except Exception:
                    pass
            valid.append(r)
        return valid

    def open_screenshot(self, target: str = "latest") -> dict[str, Any]:
        p = self._resolve_screenshot_path(target)
        if not p or not p.exists():
            return {"ok": False, "error": f"Screenshot '{target}' not found."}
        try:
            os.startfile(str(p))
            return {"ok": True, "opened": str(p)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def open_folder(self) -> dict[str, Any]:
        self.default_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(self.default_dir))
            return {"ok": True, "folder": str(self.default_dir)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def rename_screenshot(
        self,
        new_name: str,
        target: str = "latest",
        overwrite: bool = False,
    ) -> dict[str, Any]:
        src = self._resolve_screenshot_path(target)
        if not src or not src.exists():
            return {"ok": False, "error": f"Screenshot '{target}' not found."}
        clean = Path(new_name.strip()).name
        if not clean:
            return {"ok": False, "error": "Invalid new filename."}
        if not clean.lower().endswith(src.suffix.lower()):
            clean += src.suffix
        dest = src.with_name(clean)
        if dest.exists() and not overwrite:
            return {
                "ok": False,
                "requires_confirmation": True,
                "error": f"File '{dest.name}' already exists. Confirm overwrite or pick another name.",
            }
        src.rename(dest)
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE screenshots SET file_path = ?, filename = ? WHERE file_path = ?",
                (str(dest), dest.name, str(src)),
            )
        return {"ok": True, "old_path": str(src), "new_path": str(dest), "filename": dest.name}

    def move_screenshot(
        self,
        dest_folder: str,
        target: str = "latest",
        overwrite: bool = False,
    ) -> dict[str, Any]:
        src = self._resolve_screenshot_path(target)
        if not src or not src.exists():
            return {"ok": False, "error": f"Screenshot '{target}' not found."}
        folder = _resolve_folder(dest_folder)
        dest = folder / src.name
        if dest.exists() and not overwrite:
            return {
                "ok": False,
                "requires_confirmation": True,
                "error": f"'{dest}' already exists. Confirm overwrite before replacing.",
            }
        shutil.move(str(src), str(dest))
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE screenshots SET file_path = ? WHERE file_path = ?",
                (str(dest), str(src)),
            )
        return {"ok": True, "old_path": str(src), "new_path": str(dest), "folder": str(folder)}

    def compare_screenshots(
        self,
        first: Optional[str] = None,
        second: Optional[str] = None,
    ) -> dict[str, Any]:
        """Compare two screenshots (defaults to the latest two) and highlight visual differences."""
        if not first or not second:
            recent = self.list_screenshots(limit=2)
            if len(recent) < 2:
                return {"ok": False, "error": "Need at least two screenshots to compare."}
            p2 = Path(recent[0]["file_path"])
            p1 = Path(recent[1]["file_path"])
        else:
            p1 = self._resolve_screenshot_path(first)
            p2 = self._resolve_screenshot_path(second)

        if not p1 or not p2 or not p1.exists() or not p2.exists():
            return {"ok": False, "error": "One or both screenshot files could not be found."}

        im1 = Image.open(p1).convert("RGB")
        im2 = Image.open(p2).convert("RGB")
        if im1.size != im2.size:
            im2_resized = im2.resize(im1.size)
        else:
            im2_resized = im2

        a1 = np.asarray(im1, dtype=np.int16)
        a2 = np.asarray(im2_resized, dtype=np.int16)
        diff = np.abs(a1 - a2).mean(axis=2)
        changed_mask = diff > 14.0
        changed_pct = float(changed_mask.mean() * 100.0)

        diff_box = None
        diff_path = None
        thumb = None
        if changed_mask.any():
            ys, xs = np.where(changed_mask)
            x1, y1, x2, y2 = int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())
            diff_box = {"left": x1, "top": y1, "width": x2 - x1, "height": y2 - y1}
            annotated = im2_resized.copy()
            draw = ImageDraw.Draw(annotated)
            draw.rectangle([x1, y1, x2, y2], outline=(255, 77, 79), width=4)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            diff_out = _unique_path(self.default_dir / f"ultron_diff_{ts}.png")
            annotated.save(diff_out, format="PNG")
            diff_path = str(diff_out)
            thumb = _make_thumbnail_data_url(annotated)

        return {
            "ok": True,
            "first_path": str(p1),
            "second_path": str(p2),
            "changed_percent": round(changed_pct, 2),
            "significant_change": changed_pct >= 0.5,
            "changed_region": diff_box,
            "diff_image_path": diff_path,
            "thumbnail_data_url": thumb,
            "summary": (
                f"{round(changed_pct, 2)}% of pixels changed between {p1.name} and {p2.name}."
                if changed_pct >= 0.1
                else f"The two screenshots ({p1.name} and {p2.name}) are visually identical."
            ),
        }


screenshot_manager = ScreenshotManager()
