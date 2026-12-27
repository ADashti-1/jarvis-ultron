"""Real Windows screen capture and Windows UI Automation screen understanding."""
from __future__ import annotations

import base64
import io
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import mss
from PIL import Image

from backend.config import DATA_DIR
from backend.security.permissions import permission_manager

try:
    import uiautomation as auto
    UIA_AVAILABLE = True
except Exception:
    auto = None  # type: ignore
    UIA_AVAILABLE = False


SCREENSHOTS_DIR = DATA_DIR / "screenshots"
SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)


class ScreenInspector:
    """Captures real Windows screenshots and inspects live UI Automation element trees."""

    def capture_screenshot(
        self,
        monitor_index: int = 1,
        region: Optional[dict[str, int]] = None,
        save: bool = True,
        include_base64: bool = False,
        max_width: int = 1280,
    ) -> dict[str, Any]:
        with mss.mss() as sct:
            if region:
                target = {
                    "left": int(region["left"]),
                    "top": int(region["top"]),
                    "width": int(region["width"]),
                    "height": int(region["height"]),
                }
            else:
                idx = min(max(monitor_index, 0), len(sct.monitors) - 1)
                target = sct.monitors[idx]

            raw = sct.grab(target)
            img = Image.frombytes("RGB", raw.size, raw.rgb)

        orig_w, orig_h = img.size
        saved_path: Optional[str] = None
        if save:
            ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            out_file = SCREENSHOTS_DIR / f"screen_{ts}.png"
            img.save(out_file, format="PNG")
            saved_path = str(out_file)

        b64_data: Optional[str] = None
        if include_base64:
            preview = img.copy()
            if preview.width > max_width:
                ratio = max_width / float(preview.width)
                preview = preview.resize((max_width, int(preview.height * ratio)))
            buf = io.BytesIO()
            preview.save(buf, format="JPEG", quality=80)
            b64_data = base64.b64encode(buf.getvalue()).decode("ascii")

        return {
            "width": orig_w,
            "height": orig_h,
            "saved_path": saved_path,
            "image_base64_jpeg": b64_data,
        }

    def get_active_window(self) -> dict[str, Any]:
        if not UIA_AVAILABLE or auto is None:
            return {"available": False, "error": "uiautomation package not available"}
        try:
            with auto.UIAutomationInitializerInThread():
                win = auto.GetForegroundControl()
                if not win:
                    return {"available": True, "name": "", "class_name": "", "process_id": None}
                rect = win.BoundingRectangle
                return {
                    "available": True,
                    "name": win.Name or "",
                    "class_name": win.ClassName or "",
                    "control_type": win.ControlTypeName or "",
                    "process_id": win.ProcessId,
                    "rect": {
                        "left": rect.left,
                        "top": rect.top,
                        "right": rect.right,
                        "bottom": rect.bottom,
                    }
                    if rect
                    else None,
                }
        except Exception as exc:
            return {"available": True, "error": str(exc)}

    def list_windows(self, limit: int = 30) -> list[dict[str, Any]]:
        if not UIA_AVAILABLE or auto is None:
            return []
        windows: list[dict[str, Any]] = []
        try:
            with auto.UIAutomationInitializerInThread():
                root = auto.GetRootControl()
                for child in root.GetChildren():
                    name = (child.Name or "").strip()
                    if not name:
                        continue
                    rect = child.BoundingRectangle
                    windows.append(
                        {
                            "name": name,
                            "class_name": child.ClassName or "",
                            "process_id": child.ProcessId,
                            "rect": {
                                "left": rect.left,
                                "top": rect.top,
                                "width": rect.width(),
                                "height": rect.height(),
                            }
                            if rect
                            else None,
                        }
                    )
                    if len(windows) >= limit:
                        break
        except Exception:
            pass
        return windows

    def inspect_active_ui_elements(self, max_depth: int = 3, max_elements: int = 60) -> dict[str, Any]:
        """Inspect accessible UI controls (buttons, edits, menus, text) in the foreground window."""
        if not UIA_AVAILABLE or auto is None:
            return {"available": False, "elements": []}

        elements: list[dict[str, Any]] = []
        window_name = ""
        try:
            with auto.UIAutomationInitializerInThread():
                win = auto.GetForegroundControl()
                if not win:
                    return {"available": True, "window": "", "elements": []}
                window_name = win.Name or ""

                def walk(ctrl: Any, depth: int) -> None:
                    if depth > max_depth or len(elements) >= max_elements:
                        return
                    try:
                        children = ctrl.GetChildren()
                    except Exception:
                        return
                    for ch in children:
                        if len(elements) >= max_elements:
                            break
                        ctype = ch.ControlTypeName or ""
                        cname = (ch.Name or "").strip()
                        if cname or ctype in ("ButtonControl", "EditControl", "MenuItemControl", "TabItemControl"):
                            rect = ch.BoundingRectangle
                            elements.append(
                                {
                                    "name": cname,
                                    "control_type": ctype,
                                    "automation_id": ch.AutomationId or "",
                                    "is_enabled": bool(ch.IsEnabled),
                                    "center": {
                                        "x": int((rect.left + rect.right) / 2),
                                        "y": int((rect.top + rect.bottom) / 2),
                                    }
                                    if rect and rect.width() > 0 and rect.height() > 0
                                    else None,
                                }
                            )
                        walk(ch, depth + 1)

                walk(win, 0)
        except Exception as exc:
            return {"available": True, "window": window_name, "error": str(exc), "elements": elements}

        return {"available": True, "window": window_name, "elements": elements}

    def ocr_image(self, image_path: str) -> dict[str, Any]:
        """Run native Windows 11 WinRT OCR (Windows.Media.Ocr) on an image file and return text + word boxes."""
        img_file = Path(image_path).expanduser().resolve()
        if not img_file.exists():
            return {"ok": False, "error": f"Image not found: {img_file}"}

        ps_script = r"""
$ErrorActionPreference = 'Stop'
$ImgPath = $env:ULTRON_OCR_IMG
if (-not $ImgPath) { throw 'ULTRON_OCR_IMG not set' }
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await($WinRtTask, $ResultType) {
    $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

$fs = [System.IO.File]::OpenRead($ImgPath)
try {
    $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($fs)
    $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
    $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
} finally {
    $fs.Dispose()
}

$words = @()
foreach ($line in $result.Lines) {
    foreach ($w in $line.Words) {
        $r = $w.BoundingRect
        $words += @{
            text = $w.Text
            x = [int]$r.X
            y = [int]$r.Y
            width = [int]$r.Width
            height = [int]$r.Height
            center_x = [int]($r.X + $r.Width / 2)
            center_y = [int]($r.Y + $r.Height / 2)
        }
    }
}
$out = @{
    ok = $true
    engine = 'Windows.Media.Ocr'
    text = $result.Text
    word_count = $words.Count
    words = $words
}
$out | ConvertTo-Json -Depth 4 -Compress
"""
        try:
            import os as _os
            env = _os.environ.copy()
            env["ULTRON_OCR_IMG"] = str(img_file)
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
                capture_output=True,
                text=True,
                timeout=18,
                env=env,
            )
            if proc.returncode != 0:
                return {"ok": False, "error": (proc.stderr or proc.stdout or "OCR failed").strip()}
            raw = proc.stdout.strip()
            data = json.loads(raw) if raw else {}
            if not isinstance(data, dict) or not data.get("ok"):
                return {"ok": False, "error": "Unexpected OCR output"}
            return data
        except Exception as exc:
            return {"ok": False, "error": f"Windows 11 OCR error: {exc}"}

    def ocr_screen(self, monitor_index: int = 1, max_chars: int = 4000) -> dict[str, Any]:
        """Capture the real desktop screen and run native Windows 11 OCR on it."""
        cap = self.capture_screenshot(monitor_index=monitor_index, save=True, include_base64=False)
        saved = cap.get("saved_path")
        if not saved:
            return {"ok": False, "error": "Failed to capture screenshot for OCR."}
        ocr = self.ocr_image(saved)
        if not ocr.get("ok"):
            return ocr
        text = str(ocr.get("text") or "")[:max_chars]
        return {
            "ok": True,
            "engine": ocr.get("engine", "Windows.Media.Ocr"),
            "screenshot_path": saved,
            "width": cap.get("width"),
            "height": cap.get("height"),
            "word_count": ocr.get("word_count", 0),
            "text": permission_manager.wrap_untrusted_content("windows_screen_ocr", text),
            "words": ocr.get("words", [])[:250],
        }

    def find_text_on_screen(self, query: str, monitor_index: int = 1) -> dict[str, Any]:
        """Locate visible text on screen using Windows 11 OCR and return clickable pixel coordinates."""
        q = query.strip().lower()
        if not q:
            return {"ok": False, "error": "Empty query."}
        ocr = self.ocr_screen(monitor_index=monitor_index)
        if not ocr.get("ok"):
            return ocr
        words = ocr.get("words", [])
        tokens = q.split()
        matches: list[dict[str, Any]] = []

        if len(tokens) == 1:
            for w in words:
                if tokens[0] in str(w.get("text", "")).lower():
                    matches.append(w)
        else:
            for i in range(len(words) - len(tokens) + 1):
                window_words = words[i : i + len(tokens)]
                joined = " ".join(str(w.get("text", "")).lower() for w in window_words)
                if q in joined:
                    x1 = min(w["x"] for w in window_words)
                    y1 = min(w["y"] for w in window_words)
                    x2 = max(w["x"] + w["width"] for w in window_words)
                    y2 = max(w["y"] + w["height"] for w in window_words)
                    matches.append(
                        {
                            "text": " ".join(str(w.get("text", "")) for w in window_words),
                            "x": x1,
                            "y": y1,
                            "width": x2 - x1,
                            "height": y2 - y1,
                            "center_x": int((x1 + x2) / 2),
                            "center_y": int((y1 + y2) / 2),
                        }
                    )
        return {
            "ok": len(matches) > 0,
            "query": query,
            "count": len(matches),
            "matches": matches[:10],
        }


screen_inspector = ScreenInspector()
