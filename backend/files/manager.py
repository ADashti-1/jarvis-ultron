"""Controlled local filesystem engine for JARVIS.

Supports:
- File & folder search (by name/glob/extension)
- URL downloads into configured downloads directory
- Move, rename, copy, create folder (with confirmation before overwrite or delete)
- ZIP archive extraction
- Folder organisation by extension/category
- PDF text extraction & document content search
- Duplicate file detection via SHA-256 hashing
"""
from __future__ import annotations

import hashlib
import os
import shutil
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional
from urllib.parse import unquote, urlparse

import httpx
from pypdf import PdfReader

from backend.config import settings
from backend.security.permissions import PermissionCategory, permission_manager


EXTENSION_CATEGORIES: dict[str, str] = {
    ".pdf": "Documents",
    ".doc": "Documents",
    ".docx": "Documents",
    ".txt": "Documents",
    ".md": "Documents",
    ".xlsx": "Spreadsheets",
    ".csv": "Spreadsheets",
    ".pptx": "Presentations",
    ".png": "Images",
    ".jpg": "Images",
    ".jpeg": "Images",
    ".webp": "Images",
    ".svg": "Images",
    ".mp4": "Videos",
    ".mov": "Videos",
    ".mp3": "Audio",
    ".wav": "Audio",
    ".zip": "Archives",
    ".7z": "Archives",
    ".tar": "Archives",
    ".gz": "Archives",
    ".py": "Code",
    ".ts": "Code",
    ".js": "Code",
    ".m": "Code",
    ".c": "Code",
    ".cpp": "Code",
    ".step": "CAD",
    ".stp": "CAD",
    ".stl": "CAD",
    ".f3d": "CAD",
    ".obj": "CAD",
}


class FileManager:
    """Safe, permission-checked filesystem tools."""

    def _resolve(self, path: Optional[str], default_root: Optional[Path] = None) -> Path:
        if not path:
            return (default_root or settings.resolved_workspace()).resolve()
        p = Path(path).expanduser()
        if not p.is_absolute():
            p = (default_root or settings.resolved_workspace()) / p
        return p.resolve()

    def search_files(
        self,
        query: str,
        root_dir: Optional[str] = None,
        extension: Optional[str] = None,
        max_results: int = 40,
        max_depth: int = 4,
    ) -> dict[str, Any]:
        root = self._resolve(root_dir)
        if not root.exists():
            return {"ok": False, "error": f"Directory does not exist: {root}"}

        q_low = query.lower().strip()
        ext_low = extension.lower().strip() if extension else None
        if ext_low and not ext_low.startswith("."):
            ext_low = "." + ext_low

        results: list[dict[str, Any]] = []
        skip_dirs = {".git", "node_modules", ".venv", "__pycache__", "AppData", "$Recycle.Bin"}

        for current_root, dirs, files in os.walk(root):
            cur_path = Path(current_root)
            try:
                depth = len(cur_path.relative_to(root).parts)
            except ValueError:
                depth = 0
            if depth >= max_depth:
                dirs[:] = []
            else:
                dirs[:] = [d for d in dirs if d not in skip_dirs and not d.startswith(".")]

            # Match folders
            for d in dirs:
                if not ext_low and (not q_low or q_low in d.lower()):
                    fp = cur_path / d
                    results.append(
                        {
                            "name": d,
                            "path": str(fp),
                            "type": "folder",
                            "size_bytes": 0,
                            "modified": fp.stat().st_mtime if fp.exists() else 0,
                        }
                    )
                    if len(results) >= max_results:
                        break

            # Match files
            for f in files:
                if ext_low and not f.lower().endswith(ext_low):
                    continue
                if q_low and q_low not in f.lower():
                    continue
                fp = cur_path / f
                try:
                    st = fp.stat()
                    results.append(
                        {
                            "name": f,
                            "path": str(fp),
                            "type": "file",
                            "size_bytes": st.st_size,
                            "modified": st.st_mtime,
                        }
                    )
                except OSError:
                    continue
                if len(results) >= max_results:
                    break
            if len(results) >= max_results:
                break

        results.sort(key=lambda x: x["modified"], reverse=True)
        return {"ok": True, "root": str(root), "count": len(results), "results": results}

    async def download_file(
        self, url: str, dest_dir: Optional[str] = None, filename: Optional[str] = None
    ) -> dict[str, Any]:
        target_dir = self._resolve(dest_dir, default_root=settings.resolved_downloads())
        ok, msg = permission_manager.validate_path(target_dir, write=True)
        if not ok:
            return {"ok": False, "error": msg}
        target_dir.mkdir(parents=True, exist_ok=True)

        if not filename:
            parsed = urlparse(url)
            guessed = Path(unquote(parsed.path)).name
            filename = guessed if guessed and "." in guessed else "downloaded_file"

        dest = target_dir / Path(filename).name
        if dest.exists() and settings.require_confirmation_for_destructive:
            approved = await permission_manager.request_confirmation(
                action="overwrite_file",
                category=PermissionCategory.FILE_MODIFY,
                summary=f"Overwrite existing file '{dest.name}' during download?",
                details={"url": url, "destination": str(dest)},
            )
            if not approved:
                return {"ok": False, "error": "Download cancelled: user declined overwrite."}

        async with httpx.AsyncClient(follow_redirects=True, timeout=60.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            dest.write_bytes(resp.content)

        return {
            "ok": True,
            "url": url,
            "saved_path": str(dest),
            "size_bytes": dest.stat().st_size,
        }

    def create_folder(self, path: str) -> dict[str, Any]:
        target = self._resolve(path)
        ok, msg = permission_manager.validate_path(target, write=True)
        if not ok:
            return {"ok": False, "error": msg}
        target.mkdir(parents=True, exist_ok=True)
        return {"ok": True, "path": str(target)}

    async def move_file(self, src: str, dst: str) -> dict[str, Any]:
        s = self._resolve(src)
        d = self._resolve(dst)
        if not s.exists():
            return {"ok": False, "error": f"Source not found: {s}"}
        ok, msg = permission_manager.validate_path(d, write=True)
        if not ok:
            return {"ok": False, "error": msg}
        if d.is_dir():
            d = d / s.name
        if d.exists() and settings.require_confirmation_for_destructive:
            approved = await permission_manager.request_confirmation(
                action="overwrite_file",
                category=PermissionCategory.FILE_MODIFY,
                summary=f"Overwrite '{d}' while moving '{s.name}'?",
                details={"source": str(s), "destination": str(d)},
            )
            if not approved:
                return {"ok": False, "error": "Move cancelled: overwrite not approved."}
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(s), str(d))
        return {"ok": True, "source": str(s), "destination": str(d)}

    async def copy_file(self, src: str, dst: str) -> dict[str, Any]:
        s = self._resolve(src)
        d = self._resolve(dst)
        if not s.exists():
            return {"ok": False, "error": f"Source not found: {s}"}
        ok, msg = permission_manager.validate_path(d, write=True)
        if not ok:
            return {"ok": False, "error": msg}
        if d.is_dir():
            d = d / s.name
        if d.exists() and settings.require_confirmation_for_destructive:
            approved = await permission_manager.request_confirmation(
                action="overwrite_file",
                category=PermissionCategory.FILE_MODIFY,
                summary=f"Overwrite '{d}' while copying '{s.name}'?",
                details={"source": str(s), "destination": str(d)},
            )
            if not approved:
                return {"ok": False, "error": "Copy cancelled: overwrite not approved."}
        d.parent.mkdir(parents=True, exist_ok=True)
        if s.is_dir():
            shutil.copytree(s, d, dirs_exist_ok=True)
        else:
            shutil.copy2(s, d)
        return {"ok": True, "source": str(s), "destination": str(d)}

    async def delete_file(self, path: str) -> dict[str, Any]:
        target = self._resolve(path)
        if not target.exists():
            return {"ok": False, "error": f"Path does not exist: {target}"}
        ok, msg = permission_manager.validate_path(target, write=True)
        if not ok:
            return {"ok": False, "error": msg}
        approved = await permission_manager.request_confirmation(
            action="delete_file",
            category=PermissionCategory.FILE_MODIFY,
            summary=f"Permanently delete '{target.name}'?",
            details={"path": str(target), "is_dir": target.is_dir()},
        )
        if not approved:
            return {"ok": False, "error": "Deletion cancelled by user."}
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        return {"ok": True, "deleted": str(target)}

    def extract_zip(self, zip_path: str, dest_dir: Optional[str] = None) -> dict[str, Any]:
        zp = self._resolve(zip_path)
        if not zp.exists() or not zipfile.is_zipfile(zp):
            return {"ok": False, "error": f"Invalid ZIP archive: {zp}"}
        out_dir = self._resolve(dest_dir) if dest_dir else zp.parent / zp.stem
        ok, msg = permission_manager.validate_path(out_dir, write=True)
        if not ok:
            return {"ok": False, "error": msg}
        out_dir.mkdir(parents=True, exist_ok=True)
        # Zip-slip safe extraction
        extracted: list[str] = []
        with zipfile.ZipFile(zp, "r") as zf:
            for member in zf.infolist():
                dest_member = (out_dir / member.filename).resolve()
                try:
                    dest_member.relative_to(out_dir.resolve())
                except ValueError:
                    return {"ok": False, "error": f"Blocked unsafe zip path traversal: {member.filename}"}
                zf.extract(member, out_dir)
                extracted.append(member.filename)
        return {"ok": True, "destination": str(out_dir), "extracted_count": len(extracted), "files": extracted[:50]}

    def organise_folder(self, folder_path: str, dry_run: bool = False) -> dict[str, Any]:
        folder = self._resolve(folder_path)
        if not folder.exists() or not folder.is_dir():
            return {"ok": False, "error": f"Folder not found: {folder}"}
        ok, msg = permission_manager.validate_path(folder, write=True)
        if not ok:
            return {"ok": False, "error": msg}

        plan: list[dict[str, str]] = []
        for item in folder.iterdir():
            if not item.is_file():
                continue
            cat = EXTENSION_CATEGORIES.get(item.suffix.lower(), "Other")
            target_dir = folder / cat
            dest = target_dir / item.name
            if not dest.exists():
                plan.append({"file": item.name, "category": cat, "destination": str(dest)})
                if not dry_run:
                    target_dir.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(item), str(dest))
        return {"ok": True, "folder": str(folder), "dry_run": dry_run, "moved_count": len(plan), "moves": plan[:100]}

    def read_pdf(self, pdf_path: str, max_pages: int = 15, max_chars: int = 12000) -> dict[str, Any]:
        p = self._resolve(pdf_path)
        if not p.exists():
            return {"ok": False, "error": f"PDF not found: {p}"}
        reader = PdfReader(str(p))
        pages_text: list[str] = []
        total_chars = 0
        for idx, page in enumerate(reader.pages[:max_pages]):
            txt = page.extract_text() or ""
            pages_text.append(f"--- Page {idx + 1} ---\n{txt}")
            total_chars += len(txt)
            if total_chars >= max_chars:
                break
        combined = "\n".join(pages_text)[:max_chars]
        return {
            "ok": True,
            "path": str(p),
            "page_count": len(reader.pages),
            "content": permission_manager.wrap_untrusted_content(str(p), combined),
        }

    def search_document_contents(
        self, query: str, root_dir: Optional[str] = None, max_matches: int = 20
    ) -> dict[str, Any]:
        root = self._resolve(root_dir)
        if not root.exists():
            return {"ok": False, "error": f"Directory does not exist: {root}"}
        q_low = query.lower()
        matches: list[dict[str, Any]] = []
        text_exts = {".txt", ".md", ".py", ".json", ".csv", ".m", ".c", ".cpp", ".pdf"}

        for cur_root, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in {".git", "node_modules", ".venv", "__pycache__"}]
            for fname in files:
                fp = Path(cur_root) / fname
                if fp.suffix.lower() not in text_exts:
                    continue
                try:
                    if fp.suffix.lower() == ".pdf":
                        reader = PdfReader(str(fp))
                        content = "\n".join((pg.extract_text() or "") for pg in reader.pages[:10])
                    else:
                        if fp.stat().st_size > 2 * 1024 * 1024:
                            continue
                        content = fp.read_text(encoding="utf-8", errors="ignore")
                    idx = content.lower().find(q_low)
                    if idx != -1:
                        snippet = content[max(0, idx - 80) : idx + 160].replace("\n", " ")
                        matches.append({"path": str(fp), "snippet": snippet})
                        if len(matches) >= max_matches:
                            return {"ok": True, "query": query, "matches": matches}
                except Exception:
                    continue
        return {"ok": True, "query": query, "matches": matches}

    def find_duplicates(self, folder_path: str, max_files: int = 1000) -> dict[str, Any]:
        folder = self._resolve(folder_path)
        if not folder.exists() or not folder.is_dir():
            return {"ok": False, "error": f"Folder not found: {folder}"}

        by_size: dict[int, list[Path]] = defaultdict(list)
        scanned = 0
        for p in folder.rglob("*"):
            if p.is_file():
                try:
                    by_size[p.stat().st_size].append(p)
                    scanned += 1
                    if scanned >= max_files:
                        break
                except OSError:
                    continue

        by_hash: dict[str, list[str]] = defaultdict(list)
        for size, paths in by_size.items():
            if len(paths) < 2 or size == 0:
                continue
            for p in paths:
                try:
                    h = hashlib.sha256()
                    with p.open("rb") as f:
                        for chunk in iter(lambda: f.read(65536), b""):
                            h.update(chunk)
                    by_hash[h.hexdigest()].append(str(p))
                except OSError:
                    continue

        groups = [
            {"sha256": digest, "files": flist}
            for digest, flist in by_hash.items()
            if len(flist) > 1
        ]
        return {"ok": True, "folder": str(folder), "scanned_files": scanned, "duplicate_groups": groups}


file_manager = FileManager()
