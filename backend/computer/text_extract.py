"""Intelligent Screen Text Extraction: DOM, Windows UI Automation, and Windows 11 WinRT OCR.
Supports structured extraction (emails, errors, code, tables), clipboard copy, and TXT/CSV/MD/JSON export.
"""
from __future__ import annotations

import csv
import io
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from backend.computer.control import windows_controller
from backend.computer.privacy_history import screen_privacy_history
from backend.computer.screen import screen_inspector
from backend.computer.screenshots import screenshot_manager
from backend.computer.universal_control import universal_controller
from backend.config import DATA_DIR
from backend.security.permissions import permission_manager

EXPORTS_DIR = DATA_DIR / "exports"
EXPORTS_DIR.mkdir(parents=True, exist_ok=True)

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_ERROR_LINE_RE = re.compile(
    r"(?i)(error|exception|traceback|failed|fatal|syntaxerror|typeerror|valueerror|errno|denied|cannot\s+find|undefined|nullpointer)"
)
_CODE_LINE_RE = re.compile(
    r"(^\s*(def |class |import |from |const |let |var |function |return |if |for |while |public |private |#include|\{|\}|</?\w+)|[;{}()=]{2,})"
)


def _extract_tables_from_text(raw: str) -> list[list[str]]:
    rows: list[list[str]] = []
    for line in raw.splitlines():
        s = line.strip()
        if not s:
            continue
        if "|" in s and s.count("|") >= 2:
            cols = [c.strip() for c in s.strip("|").split("|")]
            if not all(set(c) <= set("-: ") for c in cols):
                rows.append(cols)
        elif "\t" in s:
            rows.append([c.strip() for c in s.split("\t")])
        elif re.search(r"\s{3,}", s):
            cols = [c.strip() for c in re.split(r"\s{3,}", s) if c.strip()]
            if len(cols) >= 2:
                rows.append(cols)
    return rows


class ScreenTextExtractor:
    """Extracts text and structured data from any Windows app, browser page, or screen region."""

    async def extract(
        self,
        mode: str = "auto",
        target_app: Optional[str] = None,
        region: Optional[dict[str, int]] = None,
        section: Optional[str] = None,
        copy_to_clipboard: bool = False,
        export_format: Optional[str] = None,
        export_name: Optional[str] = None,
    ) -> dict[str, Any]:
        win = universal_controller.resolve_window(target_app)
        app_name = win.get("process_name", "") if win else ""
        win_title = win.get("title", "") if win else ""

        excluded, reason = screen_privacy_history.is_window_excluded(win_title, app_name)
        if excluded:
            return {"ok": False, "privacy_blocked": True, "error": reason}

        eff_mode = (mode or "auto").strip().lower()
        raw_text = ""
        source_used = "ocr"

        # 1. Try Playwright/CDP DOM text if Chrome is active and no explicit region/ocr requested
        if eff_mode in ("auto", "page", "emails", "table", "code", "errors") and not region and not section:
            if "chrome" in app_name.lower() or "chrome" in win_title.lower():
                try:
                    from backend.computer.browser import browser_automation

                    page = await browser_automation._ensure_page()
                    if page is not None:
                        dom_text = await page.inner_text("body")
                        if dom_text and dom_text.strip():
                            raw_text = dom_text.strip()
                            source_used = "browser_dom"
                except Exception:
                    pass

        # 2. Try UI Automation accessibility text for native Windows windows
        if not raw_text and eff_mode in ("auto", "window", "errors", "code") and not region and not section:
            uia_res = windows_controller.read_window_text(window_title=win_title or None, max_elements=120)
            uia_elems = uia_res.get("elements") or []
            lines = [str(e.get("name") or "").strip() for e in uia_elems if str(e.get("name") or "").strip()]
            if len(lines) >= 3:
                raw_text = "\n".join(lines)
                source_used = "windows_uia"

        # 3. Native Windows 11 WinRT OCR fallback (or primary for region/section/images)
        if not raw_text or eff_mode == "ocr" or region or section:
            cap_mode = "region" if region else ("active_window" if win else "fullscreen")
            cap = screenshot_manager.capture(
                mode=cap_mode,
                target_app=target_app,
                region=region,
                section=section,
                include_thumbnail=False,
            )
            if not cap.get("ok") or not cap.get("file_path"):
                return {"ok": False, "error": cap.get("error") or "Failed to capture screen for OCR."}
            ocr = screen_inspector.ocr_image(cap["file_path"])
            if not ocr.get("ok"):
                return {"ok": False, "error": ocr.get("error") or "Windows 11 OCR failed."}
            raw_text = str(ocr.get("text") or "").strip()
            source_used = "windows_winrt_ocr"

        # Privacy redaction
        safe_text = screen_privacy_history.redact_sensitive_text(raw_text)

        # Structured filtering depending on mode
        extracted_output: Any = safe_text
        structured_items: list[Any] = []
        if eff_mode == "emails":
            emails = sorted(set(_EMAIL_RE.findall(safe_text)))
            structured_items = emails
            extracted_output = "\n".join(emails) if emails else "No email addresses found on screen."
        elif eff_mode == "errors":
            err_lines = [ln.strip() for ln in safe_text.splitlines() if _ERROR_LINE_RE.search(ln)]
            structured_items = err_lines[:40]
            extracted_output = "\n".join(structured_items) if structured_items else safe_text[:1200]
        elif eff_mode == "code":
            code_lines = [ln for ln in safe_text.splitlines() if _CODE_LINE_RE.search(ln) or ln.startswith("    ") or ln.startswith("\t")]
            structured_items = code_lines
            extracted_output = "\n".join(code_lines) if code_lines else safe_text
        elif eff_mode == "table":
            table_rows = _extract_tables_from_text(safe_text)
            structured_items = table_rows
            if table_rows:
                buf = io.StringIO()
                writer = csv.writer(buf)
                writer.writerows(table_rows)
                extracted_output = buf.getvalue().strip()
            else:
                extracted_output = safe_text

        clipboard_ok = False
        if copy_to_clipboard and isinstance(extracted_output, str) and extracted_output:
            cb = windows_controller.clipboard_paste(extracted_output, press_ctrl_v=False)
            clipboard_ok = bool(cb.get("ok"))

        exported_file: Optional[str] = None
        if export_format:
            fmt = export_format.strip().lower().lstrip(".")
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            stem = Path(export_name).stem if export_name else f"ultron_extract_{eff_mode}_{ts}"
            out_file = EXPORTS_DIR / f"{stem}.{fmt}"
            if fmt == "json":
                out_file.write_text(
                    json.dumps(
                        {
                            "mode": eff_mode,
                            "source": source_used,
                            "window": win_title,
                            "text": extracted_output,
                            "structured": structured_items,
                        },
                        indent=2,
                    ),
                    encoding="utf-8",
                )
            elif fmt == "csv" and structured_items and isinstance(structured_items[0], list):
                with out_file.open("w", newline="", encoding="utf-8") as fh:
                    csv.writer(fh).writerows(structured_items)
            elif fmt in ("md", "markdown"):
                out_file = EXPORTS_DIR / f"{stem}.md"
                out_file.write_text(f"# Extracted from {win_title or 'Screen'}\n\n{extracted_output}\n", encoding="utf-8")
            else:
                out_file = EXPORTS_DIR / f"{stem}.txt"
                out_file.write_text(str(extracted_output), encoding="utf-8")
            exported_file = str(out_file)

        screen_privacy_history.record_action(
            action_type="text_extract",
            app_name=app_name,
            window_title=win_title,
            target=eff_mode,
            detail={"source": source_used, "chars": len(str(extracted_output)), "copied": clipboard_ok, "exported": exported_file},
            verified=bool(extracted_output),
        )

        return {
            "ok": True,
            "mode": eff_mode,
            "source": source_used,
            "window": win_title,
            "app_name": app_name,
            "char_count": len(str(extracted_output)),
            "preview": str(extracted_output)[:800],
            "text": permission_manager.wrap_untrusted_content(f"screen_extract:{source_used}", str(extracted_output)[:6000]),
            "structured": structured_items[:100],
            "copied_to_clipboard": clipboard_ok,
            "exported_path": exported_file,
        }


screen_text_extractor = ScreenTextExtractor()
