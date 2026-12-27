"""Intelligent File Drop Zone & Active File Queue for ULTRON Dynamic Island.

Manages files dragged from Windows Explorer / Desktop / Downloads or pasted via Ctrl+V
(files, images, or text snippets). Never auto-executes dropped files.
"""
from __future__ import annotations

import base64
import io
import mimetypes
import os
import shutil
import subprocess
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from PIL import Image

from backend.config import DATA_DIR
from backend.files.manager import EXTENSION_CATEGORIES, file_manager
from backend.security.permissions import permission_manager

DROPPED_DIR = DATA_DIR / "dropped"
DROPPED_DIR.mkdir(parents=True, exist_ok=True)

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}

# Safe known application launchers for "Open this in <app>"
APP_LAUNCH_MAP: dict[str, list[str]] = {
    "vscode": ["code", r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe"],
    "vs code": ["code", r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe"],
    "code": ["code", r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe"],
    "notepad": ["notepad.exe"],
    "acrobat": [
        r"C:\Program Files\Adobe\Acrobat DC\Acrobat\Acrobat.exe",
        r"C:\Program Files (x86)\Adobe\Acrobat Reader DC\Reader\AcroRd32.exe",
        r"C:\Program Files\Adobe\Acrobat Reader DC\Reader\AcroRd32.exe",
    ],
    "adobe": [
        r"C:\Program Files\Adobe\Acrobat DC\Acrobat\Acrobat.exe",
        r"C:\Program Files (x86)\Adobe\Acrobat Reader DC\Reader\AcroRd32.exe",
    ],
    "chrome": [r"C:\Program Files\Google\Chrome\Application\chrome.exe"],
    "edge": [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"],
    "explorer": ["explorer.exe"],
    "photoshop": [
        r"C:\Program Files\Adobe\Adobe Photoshop 2025\Photoshop.exe",
        r"C:\Program Files\Adobe\Adobe Photoshop 2024\Photoshop.exe",
    ],
    "fusion": [r"%LOCALAPPDATA%\Autodesk\webdeploy\production\6a0c9611291d45bb9226980209917c3d\FusionLauncher.exe"],
    "fusion 360": [r"%LOCALAPPDATA%\Autodesk\webdeploy\production\6a0c9611291d45bb9226980209917c3d\FusionLauncher.exe"],
}


@dataclass
class DropQueueItem:
    id: str = field(default_factory=lambda: f"file-{uuid.uuid4().hex[:8]}")
    name: str = ""
    path: str = ""
    is_dir: bool = False
    size_bytes: int = 0
    extension: str = ""
    category: str = "Other"
    mime_type: str = "application/octet-stream"
    thumbnail_b64: Optional[str] = None
    source: str = "drag"  # drag | paste | clipboard_image | clipboard_text
    added_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _make_thumbnail_b64(path: Path) -> Optional[str]:
    if path.suffix.lower() not in IMAGE_EXTENSIONS or not path.is_file():
        return None
    try:
        with Image.open(path) as img:
            img.thumbnail((96, 96))
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGBA")
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return None


def _dir_size_and_count(path: Path, max_files: int = 200) -> int:
    total = 0
    count = 0
    try:
        for root, _, files in os.walk(path):
            for f in files:
                count += 1
                if count > max_files:
                    return total
                try:
                    total += (Path(root) / f).stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


class FileDropQueue:
    """Maintains the Dynamic Island's active file queue and safe AI file actions."""

    def __init__(self) -> None:
        self._items: list[DropQueueItem] = []
        self._on_change: Optional[Callable[[list[dict[str, Any]]], Awaitable[None]]] = None

    def set_notifier(self, on_change: Callable[[list[dict[str, Any]]], Awaitable[None]]) -> None:
        self._on_change = on_change

    async def _emit(self) -> None:
        if self._on_change:
            try:
                await self._on_change(self.list_items())
            except Exception:
                pass

    def list_items(self) -> list[dict[str, Any]]:
        # Keep only items that still exist on disk
        self._items = [it for it in self._items if Path(it.path).exists()]
        return [it.to_dict() for it in self._items]

    def get_paths(self) -> list[str]:
        return [it["path"] for it in self.list_items()]

    async def add_paths(self, paths: list[str], source: str = "drag") -> dict[str, Any]:
        added: list[dict[str, Any]] = []
        skipped: list[dict[str, str]] = []
        existing_paths = {it.path.lower() for it in self._items}

        for raw in paths:
            if not raw or not isinstance(raw, str):
                continue
            p = Path(raw).expanduser()
            try:
                p = p.resolve()
            except Exception:
                skipped.append({"path": raw, "reason": "Invalid path"})
                continue

            if not p.exists():
                skipped.append({"path": str(p), "reason": "File or folder does not exist"})
                continue

            ok, reason = permission_manager.validate_path(p, write=False)
            if not ok:
                skipped.append({"path": str(p), "reason": reason})
                continue

            if str(p).lower() in existing_paths:
                continue

            is_dir = p.is_dir()
            ext = "" if is_dir else p.suffix.lower()
            category = "Folder" if is_dir else EXTENSION_CATEGORIES.get(ext, "Other")
            mime = "inode/directory" if is_dir else (mimetypes.guess_type(str(p))[0] or "application/octet-stream")
            size_bytes = _dir_size_and_count(p) if is_dir else p.stat().st_size
            thumb = None if is_dir else _make_thumbnail_b64(p)

            item = DropQueueItem(
                name=p.name,
                path=str(p),
                is_dir=is_dir,
                size_bytes=size_bytes,
                extension=ext,
                category=category,
                mime_type=mime,
                thumbnail_b64=thumb,
                source=source,
            )
            self._items.insert(0, item)
            existing_paths.add(str(p).lower())
            added.append(item.to_dict())

        if added:
            await self._emit()
        return {"ok": True, "added": added, "skipped": skipped, "items": self.list_items()}

    async def add_pasted_image(self, image_b64: str, filename: Optional[str] = None) -> dict[str, Any]:
        """Persist a pasted clipboard image to data/dropped/ and add to the queue."""
        raw_b64 = image_b64.split(",", 1)[-1]
        try:
            raw = base64.b64decode(raw_b64)
        except Exception as exc:
            return {"ok": False, "error": f"Invalid base64 image: {exc}"}

        name = Path(filename).name if filename else f"clipboard_{int(time.time())}.png"
        if not name.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            name += ".png"
        target = DROPPED_DIR / name
        target.write_bytes(raw)
        return await self.add_paths([str(target)], source="clipboard_image")

    async def add_pasted_text(self, text: str, filename: Optional[str] = None) -> dict[str, Any]:
        """Persist pasted clipboard text to data/dropped/ as a .txt file so it can be analysed or dragged out."""
        if not text.strip():
            return {"ok": False, "error": "Clipboard text is empty."}
        name = Path(filename).name if filename else f"snippet_{int(time.time())}.txt"
        if not name.lower().endswith((".txt", ".md")):
            name += ".txt"
        target = DROPPED_DIR / name
        target.write_text(text, encoding="utf-8")
        return await self.add_paths([str(target)], source="clipboard_text")

    async def remove_item(self, item_id: str) -> dict[str, Any]:
        before = len(self._items)
        self._items = [it for it in self._items if it.id != item_id]
        if len(self._items) != before:
            await self._emit()
        return {"ok": True, "items": self.list_items()}

    async def reorder_items(self, ordered_ids: list[str]) -> dict[str, Any]:
        by_id = {it.id: it for it in self._items}
        reordered = [by_id[i] for i in ordered_ids if i in by_id]
        remaining = [it for it in self._items if it.id not in set(ordered_ids)]
        self._items = reordered + remaining
        await self._emit()
        return {"ok": True, "items": self.list_items()}

    async def clear(self) -> dict[str, Any]:
        self._items.clear()
        await self._emit()
        return {"ok": True, "items": []}

    def open_file_in_app(self, file_path: str, app_name: Optional[str] = None) -> dict[str, Any]:
        """Open a file or folder in a specified Windows application (or default OS handler)."""
        p = Path(file_path).expanduser().resolve()
        if not p.exists():
            return {"ok": False, "error": f"Path not found: {p}"}
        ok, reason = permission_manager.validate_path(p, write=False)
        if not ok:
            return {"ok": False, "error": reason}

        if not app_name or app_name.strip().lower() in ("default", "system"):
            os.startfile(str(p))  # type: ignore[attr-defined]
            return {"ok": True, "path": str(p), "app": "default"}

        key = app_name.strip().lower()
        candidates = APP_LAUNCH_MAP.get(key, [app_name.strip()])
        for cand in candidates:
            expanded = os.path.expandvars(cand)
            exe = shutil.which(expanded) if not os.path.isabs(expanded) else (expanded if Path(expanded).exists() else None)
            if exe:
                subprocess.Popen([exe, str(p)], close_fds=True)
                return {"ok": True, "path": str(p), "app": app_name, "executable": exe}

        # Fallback: default Windows association if specific app not found
        return {
            "ok": False,
            "error": f"Could not locate application '{app_name}'. Try opening with default Windows handler or check installation.",
        }

    def compare_files(self, paths: Optional[list[str]] = None) -> dict[str, Any]:
        """Extract text from 2+ queued (or specified) files for side-by-side AI comparison."""
        target_paths = paths or self.get_paths()[:4]
        if len(target_paths) < 2:
            return {"ok": False, "error": "Provide or queue at least 2 files to compare."}

        docs: list[dict[str, Any]] = []
        for raw in target_paths[:4]:
            p = Path(raw).expanduser().resolve()
            if not p.exists() or not p.is_file():
                docs.append({"name": Path(raw).name, "path": raw, "error": "file not found"})
                continue
            if p.suffix.lower() == ".pdf":
                res = file_manager.read_pdf(str(p), max_chars=5000)
                if res.get("ok"):
                    docs.append(
                        {
                            "name": p.name,
                            "path": str(p),
                            "text": permission_manager.wrap_untrusted_content(f"file:{p.name}", res.get("text", "")),
                        }
                    )
                else:
                    docs.append({"name": p.name, "path": str(p), "error": res.get("error", "unreadable pdf")})
            else:
                try:
                    txt = p.read_text(encoding="utf-8", errors="ignore")[:5000]
                    docs.append(
                        {
                            "name": p.name,
                            "path": str(p),
                            "text": permission_manager.wrap_untrusted_content(f"file:{p.name}", txt),
                        }
                    )
                except Exception as exc:
                    docs.append({"name": p.name, "path": str(p), "error": str(exc)})

        return {"ok": True, "count": len(docs), "documents": docs}

    def build_context_summary(self) -> str:
        items = self.list_items()
        if not items:
            return ""
        lines = ["ACTIVE DYNAMIC ISLAND FILE QUEUE (user dropped/pasted these files):"]
        for idx, it in enumerate(items[:10], 1):
            kind = "folder" if it["is_dir"] else it["category"]
            lines.append(f"  {idx}. {it['name']} ({kind}, {it['size_bytes']} bytes) -> {it['path']}")
        return "\n".join(lines)


file_drop_queue = FileDropQueue()
