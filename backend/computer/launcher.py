"""Dynamic Windows Application Launcher with Start Menu, Store apps, Settings URIs, folders, URLs, and SQLite registry."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import webbrowser
from pathlib import Path
from typing import Any, Optional

from backend.config import settings
from backend.memory.store import memory_store


# Built-in Windows Settings URIs and common aliases
BUILTIN_ALIASES: dict[str, tuple[str, str]] = {
    "settings": ("ms-settings:", "settings"),
    "windows settings": ("ms-settings:", "settings"),
    "bluetooth settings": ("ms-settings:bluetooth", "settings"),
    "wifi settings": ("ms-settings:network-wifi", "settings"),
    "display settings": ("ms-settings:display", "settings"),
    "sound settings": ("ms-settings:sound", "settings"),
    "battery settings": ("ms-settings:powersleep", "settings"),
    "downloads": (str(Path.home() / "Downloads"), "folder"),
    "downloads folder": (str(Path.home() / "Downloads"), "folder"),
    "documents": (str(Path.home() / "Documents"), "folder"),
    "documents folder": (str(Path.home() / "Documents"), "folder"),
    "desktop": (str(Path.home() / "Desktop"), "folder"),
    "pictures": (str(Path.home() / "Pictures"), "folder"),
    "file explorer": ("explorer.exe", "executable"),
    "explorer": ("explorer.exe", "executable"),
    "notepad": ("notepad.exe", "executable"),
    "calculator": ("calc.exe", "executable"),
    "task manager": ("taskmgr.exe", "executable"),
    "terminal": ("wt.exe", "executable"),
    "powershell": ("powershell.exe", "executable"),
    "command prompt": ("cmd.exe", "executable"),
    "vs code": ("code", "executable"),
    "vscode": ("code", "executable"),
    "visual studio code": ("code", "executable"),
    "chrome": ("chrome", "executable"),
    "google chrome": ("chrome", "executable"),
    "edge": ("msedge", "executable"),
    "microsoft edge": ("msedge", "executable"),
    "spotify": ("spotify:", "uri"),
}


class AppLauncher:
    """Discovers Windows applications dynamically and launches them via natural-language names."""

    def __init__(self) -> None:
        self._indexed = False

    def refresh_registry(self) -> dict[str, Any]:
        """Scan Windows Start Menu shortcuts, common folders, and installed UWP/Store apps."""
        count = 0

        # 1. Built-in aliases
        for name, (target, app_type) in BUILTIN_ALIASES.items():
            memory_store.upsert_app(name.title(), target, app_type)
            count += 1

        # 2. Windows Start Menu (.lnk and .url)
        start_dirs = [
            Path(os.environ.get("ProgramData", r"C:\ProgramData"))
            / "Microsoft"
            / "Windows"
            / "Start Menu"
            / "Programs",
            Path(os.environ.get("APPDATA", ""))
            / "Microsoft"
            / "Windows"
            / "Start Menu"
            / "Programs",
        ]
        for sdir in start_dirs:
            if not sdir.exists():
                continue
            try:
                for p in sdir.rglob("*.lnk"):
                    app_name = p.stem.strip()
                    if app_name and not app_name.lower().startswith("uninstall"):
                        memory_store.upsert_app(app_name, str(p), "shortcut")
                        count += 1
            except Exception:
                continue

        # 3. Microsoft Store / Start Apps via PowerShell Get-StartApps
        try:
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress",
                ],
                capture_output=True,
                text=True,
                timeout=3.5,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                import json

                items = json.loads(proc.stdout)
                if isinstance(items, dict):
                    items = [items]
                for item in items:
                    name = str(item.get("Name") or "").strip()
                    app_id = str(item.get("AppID") or "").strip()
                    if name and app_id:
                        memory_store.upsert_app(name, f"shell:AppsFolder\\{app_id}", "store_app")
                        count += 1
        except Exception:
            pass

        # 4. Top-level project folders in workspace/home
        home = settings.resolved_workspace()
        if home.exists():
            try:
                for child in home.iterdir():
                    if child.is_dir() and not child.name.startswith("."):
                        memory_store.upsert_app(child.name, str(child), "folder")
                        count += 1
            except Exception:
                pass

        self._indexed = True
        return {"ok": True, "indexed_entries": count}

    def _ensure_indexed(self) -> None:
        if not self._indexed and len(memory_store.list_apps(limit=5)) == 0:
            self.refresh_registry()

    def _clean_query(self, raw: str) -> str:
        q = raw.strip()
        q = re.sub(r"^(open|launch|start|run)\s+", "", q, flags=re.IGNORECASE)
        q = re.sub(r"^(my|the)\s+", "", q, flags=re.IGNORECASE)
        q = re.sub(r"\s+(app|application|folder|project|program)$", "", q, flags=re.IGNORECASE)
        return q.strip(" .!?\"'")

    def launch(self, query: str) -> dict[str, Any]:
        """Launch an app, folder, file, Windows settings page, or URL from natural language."""
        self._ensure_indexed()
        cleaned = self._clean_query(query)
        low = cleaned.lower()

        # Direct URL
        if re.match(r"^https?://", low):
            webbrowser.open(cleaned)
            return {"ok": True, "launched": cleaned, "type": "url", "target": cleaned}

        # Direct existing file or folder path
        candidate_path = Path(cleaned).expanduser()
        if candidate_path.exists():
            os.startfile(str(candidate_path))
            return {
                "ok": True,
                "launched": candidate_path.name,
                "type": "folder" if candidate_path.is_dir() else "file",
                "target": str(candidate_path),
            }

        # Registry lookup (exact first, then fuzzy substring sorted by launch_count)
        matches = memory_store.list_apps(query=low, limit=25)
        best: Optional[dict[str, Any]] = None
        for m in matches:
            if m["normalized_name"] == low:
                best = m
                break
        if not best and matches:
            # Prefer shortest name match or highest launch count
            matches.sort(key=lambda x: (-x["launch_count"], abs(len(x["normalized_name"]) - len(low))))
            best = matches[0]

        if best:
            target = best["target"]
            app_type = best["app_type"]
            try:
                if app_type in ("shortcut", "folder", "file", "settings", "uri"):
                    os.startfile(target)
                elif app_type == "store_app":
                    subprocess.Popen(["explorer.exe", target])
                else:
                    # Executable on PATH or Windows registered app
                    exe_path = shutil.which(target)
                    if exe_path:
                        subprocess.Popen([exe_path])
                    else:
                        os.startfile(target)
                memory_store.record_app_launch(best["normalized_name"])
                return {
                    "ok": True,
                    "launched": best["name"],
                    "type": app_type,
                    "target": target,
                }
            except Exception as exc:
                return {"ok": False, "error": f"Failed to launch '{best['name']}' ({target}): {exc}"}

        # Fallback: check PATH directly
        exe = shutil.which(cleaned)
        if exe:
            subprocess.Popen([exe])
            memory_store.upsert_app(cleaned, exe, "executable")
            memory_store.record_app_launch(low)
            return {"ok": True, "launched": cleaned, "type": "executable", "target": exe}

        return {
            "ok": False,
            "error": f"Could not find application, folder, or target matching '{cleaned}'. Try refreshing the app registry.",
        }


app_launcher = AppLauncher()
