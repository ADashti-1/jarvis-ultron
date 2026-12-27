"""JARVIS Autonomous Task Planner & Orchestrator.

Capabilities:
- Fast deterministic routing for direct natural-language commands (works 100% offline with zero latency!)
  e.g. "Open Chrome", "Open my Downloads folder", "Find CAD files", "Take a screenshot", "Check hardware"
- LLM-driven multi-step JSON task planning (using local Ollama/OpenVINO or independent Gemini API when enabled)
- Step-by-step execution with progress broadcasts, retry logic, verification, and cancellation
- Memory recall injection and automatic conversation logging
"""
from __future__ import annotations

import asyncio
import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from backend.agent.nlu import (
    ACTION_VERB_RE,
    detect_negation,
    normalize_verb_synonyms,
    split_alternative_or,
    strip_conversational_fillers,
)
from backend.agent.orchestrator import orchestrator
from backend.computer.moodle import parse_moodle_instruction
from backend.computer.sites import clean_site_target, is_known_website
from backend.config import settings
from backend.files.drop_queue import file_drop_queue
from backend.memory.store import memory_store
from backend.models.base import ChatMessage
from backend.models.router import model_router
from backend.tools.registry import tool_registry


class JarvisAgent:
    """Orchestrates chat, deterministic commands, and multi-step autonomous tasks."""

    def __init__(self) -> None:
        self._active_tasks: dict[str, dict[str, Any]] = {}
        self._cancel_flags: dict[str, asyncio.Event] = {}
        self._on_state_change: Optional[Callable[[str, dict[str, Any]], Any]] = None
        self._on_task_update: Optional[Callable[[dict[str, Any]], Any]] = None

    def set_callbacks(
        self,
        on_state_change: Optional[Callable[[str, dict[str, Any]], Any]] = None,
        on_task_update: Optional[Callable[[dict[str, Any]], Any]] = None,
        on_workflow_update: Optional[Callable[[dict[str, Any]], Any]] = None,
    ) -> None:
        self._on_state_change = on_state_change
        self._on_task_update = on_task_update
        orchestrator.set_callbacks(
            on_state_change=on_state_change,
            on_workflow_update=on_workflow_update,
            on_task_update=on_task_update,
        )

    async def _emit_state(self, state: str, detail: Optional[dict[str, Any]] = None) -> None:
        if self._on_state_change:
            try:
                res = self._on_state_change(state, detail or {})
                if asyncio.iscoroutine(res):
                    await res
            except Exception:
                pass

    async def _emit_task(self, task: dict[str, Any]) -> None:
        memory_store.save_task(task)
        if self._on_task_update:
            try:
                res = self._on_task_update(task)
                if asyncio.iscoroutine(res):
                    await res
            except Exception:
                pass

    def cancel_task(self, task_id: str) -> bool:
        if orchestrator.cancel_workflow(task_id):
            return True
        ev = self._cancel_flags.get(task_id)
        if ev:
            ev.set()
            return True
        return False

    def list_active_tasks(self) -> list[dict[str, Any]]:
        return list(self._active_tasks.values())

    # ---- Fast Deterministic Local Intent Matcher (Works offline, <50ms) ----

    def _match_direct_intent(self, text: str) -> Optional[tuple[str, dict[str, Any]]]:
        # Never execute a negated command ("don't open Chrome", "not Spotify", "skip ...")
        is_neg, _ = detect_negation(text)
        if is_neg:
            return None

        # If the user gave an explicit alternative ("Open Chrome or Edge", "Check Gmail, otherwise Outlook"),
        # route through the orchestrator so the alternative is wired as an automatic fallback!
        _, alt_clause = split_alternative_or(strip_conversational_fillers(text))
        if alt_clause:
            return None

        t = normalize_verb_synonyms(text).strip(" .!?")
        if not t:
            return None
        low = t.lower()

        # 0a. Antigravity CLI PowerShell Session & Confirmation-Gated Prompting
        if re.search(r"\b(antigravity|agy)\b", low):
            # Send/tell/prompt Antigravity (always asks confirmation first!)
            m_agy_prompt = re.search(
                r"(?:(?:send|give|pass)\s+(?:a\s+)?prompt\s+(?:to\s+)?(?:antigravity|agy)(?:\s+cli)?\s*(?:to|:|saying)?|"
                r"(?:prompt|tell|ask)\s+(?:antigravity|agy)(?:\s+cli)?\s+(?:to|:|saying)?)\s*(.+)$",
                t,
                flags=re.IGNORECASE,
            )
            if m_agy_prompt and m_agy_prompt.group(1).strip():
                return (
                    "send_antigravity_prompt",
                    {"prompt": m_agy_prompt.group(1).strip(" \"'"), "require_confirmation": True},
                )
            if re.search(r"\b(start|open|launch|run|new)\b.*\b(antigravity|agy)\b", low):
                m_dir = re.search(r"\bin\s+(?:my\s+)?([A-Za-z]:\\[^\s]+|[^\s]+)\s+(?:folder|dir|directory|repo|project)", t, flags=re.IGNORECASE)
                return ("start_antigravity_cli", {"working_dir": m_dir.group(1).strip() if m_dir else ""})

        # 0b. UCL Moodle Module Navigator & Weekly Material Downloader
        if "moodle" in low:
            if re.search(r"\b(list|show)\s+(?:my\s+)?(?:ucl\s+)?moodle\s+(?:modules|courses)\b", low):
                return ("moodle_list_modules", {})
            parsed_m = parse_moodle_instruction(t)
            if not re.sub(r"\b(in|on|using|chrome|google\s+chrome|browser)\b", "", parsed_m["module_query"], flags=re.IGNORECASE).strip():
                parsed_m["module_query"] = ""
            if parsed_m["module_query"] or parsed_m["week"] is not None or parsed_m["download"]:
                if parsed_m["download"]:
                    return (
                        "moodle_download_materials",
                        {
                            "module_query": parsed_m["module_query"],
                            "week": parsed_m["week"],
                            "material_types": parsed_m["material_types"],
                        },
                    )
                if parsed_m["module_query"]:
                    return (
                        "moodle_open_module",
                        {
                            "module_query": parsed_m["module_query"],
                            "week": parsed_m["week"],
                            "material_types": parsed_m["material_types"],
                        },
                    )

        # 0. Multi-tab Chrome & Tab Management commands
        m_tabs = re.match(
            r"^open\s+(?:\w+\s+)?tabs?\s*(?::|with|for)?\s*(.+)$",
            t,
            flags=re.IGNORECASE,
        )
        if m_tabs:
            raw_list = m_tabs.group(1).strip(" .!?")
            parts = [p.strip(" .!?") for p in re.split(r",|\band\b", raw_list, flags=re.IGNORECASE) if p.strip(" .!?")]
            if len(parts) >= 2:
                return ("browser_open_tabs", {"targets": parts})

        if re.search(r"\b(list|show)\s+(?:my\s+)?(?:chrome|browser)\s+tabs\b", low):
            return ("browser_list_tabs", {})

        m_sw = re.match(r"^switch\s+(?:to\s+)?(?:the\s+)?(.+?)\s+tab$", t, flags=re.IGNORECASE)
        if m_sw:
            return ("browser_switch_tab", {"target": m_sw.group(1).strip()})

        m_close_tab = re.match(r"^close\s+(?:the\s+)?(.+?)\s+tab$", t, flags=re.IGNORECASE)
        if m_close_tab:
            tgt = m_close_tab.group(1).strip()
            return ("browser_close_tab", {"target": None if tgt.lower() in ("current", "active", "this") else tgt})

        m_pin = re.match(r"^(pin|unpin)\s+(?:the\s+)?(?:(.+?)\s+)?tab$", t, flags=re.IGNORECASE)
        if m_pin:
            is_pin = m_pin.group(1).lower() == "pin"
            tgt = (m_pin.group(2) or "").strip() or None
            if tgt and tgt.lower() in ("current", "active", "this"):
                tgt = None
            return ("browser_pin_tab", {"target": tgt, "pin": is_pin})

        m_search_tabs = re.match(r"^(?:search|find)\s+(?:my\s+)?(?:chrome\s+|browser\s+)?tabs?\s+(?:for\s+)?(.+)$", t, flags=re.IGNORECASE)
        if m_search_tabs:
            return ("browser_search_tabs", {"query": m_search_tabs.group(1).strip(" .!?")})

        if re.search(r"\b(organis|organiz)e\s+(?:my\s+)?(?:chrome\s+|browser\s+)?tabs\b|\bclose\s+duplicate\s+tabs\b", low):
            return ("browser_organise_tabs", {"deduplicate": True})

        m_goog = re.match(r"^(?:search\s+google\s+for|google)\s+(.+)$", t, flags=re.IGNORECASE)
        if m_goog:
            return ("browser_search_google", {"query": m_goog.group(1).strip(" .!?"), "new_tab": True})

        # 0b. Google Workspace natural-language actions (Drive, Docs, Sheets, Slides, Calendar, Meet, Photos, Contacts, Gmail, YouTube)
        m_ws_create = re.search(
            r"(?:open\s+google\s+(docs|sheets|slides|meet|calendar)\s+and\s+)?(?:create|start|make|open)\s+(?:a\s+)?new\s+(?:google\s+)?(doc|document|sheet|spreadsheet|slide|slides|presentation|meeting|meet|calendar\s+event)\b",
            low,
        )
        if m_ws_create:
            svc_word = m_ws_create.group(1) or m_ws_create.group(2)
            return ("google_workspace", {"service": svc_word, "action": "new"})

        m_ws_search = re.match(
            r"^(?:search|find)\s+(?:in\s+)?(?:my\s+)?(google\s+drive|drive|google\s+docs|google\s+sheets|google\s+slides|google\s+photos|photos|google\s+contacts|contacts|gmail|youtube)\s+for\s+(.+)$",
            t,
            flags=re.IGNORECASE,
        )
        if m_ws_search:
            q_clean = re.sub(r"^(?:my|the)\s+", "", m_ws_search.group(2).strip(" .!?"), flags=re.IGNORECASE)
            q_clean = re.sub(r"\s+files?$", "", q_clean, flags=re.IGNORECASE).strip()
            return ("google_workspace", {"service": m_ws_search.group(1), "action": "search", "query": q_clean})

        m_find_in_drive = re.match(
            r"^(?:find|search\s+for|locate)\s+(.+?)\s+in\s+(?:my\s+)?(google\s+drive|drive|google\s+docs|google\s+photos|gmail)[.!?]*$",
            t,
            flags=re.IGNORECASE,
        )
        if m_find_in_drive:
            q_clean = re.sub(r"^(?:my|the)\s+(?:latest\s+)?", "", m_find_in_drive.group(1).strip(" .!?"), flags=re.IGNORECASE)
            return ("google_workspace", {"service": m_find_in_drive.group(2), "action": "search", "query": q_clean})

        m_cal = re.match(
            r"^(?:open|show|check)\s+(?:my\s+)?(?:google\s+)?calendar\s+(?:for\s+)?(.+)$",
            t,
            flags=re.IGNORECASE,
        )
        if m_cal:
            return ("google_workspace", {"service": "calendar", "action": "open", "date_hint": m_cal.group(1).strip(" .!?")})

        if re.search(r"\b(?:open|resume)\s+(?:the\s+)?(?:spreadsheet|sheet)\s+(?:i\s+was\s+working\s+on|from\s+earlier)\b", low):
            return ("google_workspace", {"service": "sheets", "action": "recent"})
        if re.search(r"\b(?:open|resume)\s+(?:the\s+)?(?:doc|document)\s+(?:i\s+was\s+working\s+on|from\s+earlier)\b", low):
            return ("google_workspace", {"service": "docs", "action": "recent"})
        if re.search(r"\b(?:open|resume)\s+(?:the\s+)?(?:presentation|slides)\s+(?:i\s+was\s+working\s+on|from\s+earlier)\b", low):
            return ("google_workspace", {"service": "slides", "action": "recent"})

        m_find_email = re.match(
            r"^(?:find|search\s+for|show)\s+(?:the\s+)?(?:latest\s+)?emails?\s+(?:from|about)\s+(.+)$",
            t,
            flags=re.IGNORECASE,
        )
        if m_find_email and not any(w in low for w in ("reply", "draft", "write", "download", "attachment")):
            q_val = m_find_email.group(1).strip(" .!?")
            return ("google_workspace", {"service": "gmail", "action": "search", "query": q_val})

        # 1. Universal Website / Application Launcher (prioritises existing Chrome session for websites!)
        m = re.match(r"^(?:open|launch|start|go\s+to|visit|navigate\s+to)\s+(.+)$", t, flags=re.IGNORECASE)
        if m and not any(w in low for w in (" and ", " then ", "reply ", "write ", "draft ", "screenshot", "recording", "dropdown")):
            raw_target = m.group(1).strip(" .!?")
            raw_low = raw_target.lower()

            # Detect target_mode / tab_index qualifiers
            target_mode = "new_tab"
            tab_index: Optional[int] = None
            allow_duplicate = False

            ordinals = {
                "first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3,
                "fourth": 4, "4th": 4, "fifth": 5, "5th": 5, "sixth": 6, "6th": 6,
                "seventh": 7, "7th": 7, "eighth": 8, "8th": 8,
            }
            m_ord = re.search(r"\bin\s+(?:the\s+)?(\w+)\s+tab\b", raw_low)
            if m_ord and m_ord.group(1) in ordinals:
                target_mode = "tab_index"
                tab_index = ordinals[m_ord.group(1)]
            elif re.search(r"\bin\s+(?:the\s+|my\s+)?current\s+tab\b", raw_low):
                target_mode = "current_tab"
            elif re.search(r"\bin\s+(?:a\s+)?new\s+window\b", raw_low):
                target_mode = "new_window"
                allow_duplicate = True
            elif re.search(r"\bin\s+(?:a\s+)?new\s+tab\b", raw_low):
                target_mode = "new_tab"
                allow_duplicate = True

            explicit_browser_mention = bool(
                re.search(r"\b(?:in|on|using)\s+(?:my\s+)?(?:existing\s+|current\s+|open\s+)?(?:google\s+chrome|chrome|browser|new\s+tab|current\s+tab|the\s+\w+\s+tab)\b", raw_low)
            )
            cleaned_site = clean_site_target(raw_target)

            # Route to universal open_website if it's a known website, URL/domain, or explicitly asked to open in Chrome/browser/tab
            if (
                cleaned_site.lower() not in ("chrome", "google chrome", "edge", "microsoft edge")
                and (is_known_website(cleaned_site) or explicit_browser_mention or low.startswith(("go to ", "visit ", "navigate to ")))
            ):
                return (
                    "open_website",
                    {
                        "target": cleaned_site,
                        "target_mode": target_mode,
                        "tab_index": tab_index,
                        "allow_duplicate": allow_duplicate,
                    },
                )

            return ("launch_application", {"query": raw_target})

        # 2. Universal Screen Control, Screenshots, Text Extraction, Recording & Screen Intelligence
        # 2a. Screen Recording
        if re.match(r"^(?:stop|end|finish)\s+(?:screen\s+)?recording[.!?]*$", low):
            return ("stop_screen_recording", {})
        if re.match(r"^pause\s+(?:screen\s+)?recording[.!?]*$", low):
            return ("pause_screen_recording", {})
        if re.match(r"^resume\s+(?:screen\s+)?recording[.!?]*$", low):
            return ("resume_screen_recording", {})
        if re.search(r"\bopen\s+(?:my\s+)?(?:latest|last)\s+(?:screen\s+)?recording\b", low):
            return ("open_latest_recording", {})
        m_save_rec = re.search(r"\bsave\s+(?:the\s+|my\s+)?(?:latest\s+)?recording\s+(?:to|in|into)\s+(?:my\s+)?(.+?)(?:\s+folder)?[.!?]*$", t, flags=re.IGNORECASE)
        if m_save_rec:
            return ("save_recording_to_folder", {"dest_folder": m_save_rec.group(1).strip(), "target": "latest"})
        m_rec = re.match(
            r"^(?:start\s+)?record(?:ing)?\s+(?:my\s+)?(.+?)[.!?]*$",
            t,
            flags=re.IGNORECASE,
        )
        if m_rec and not re.search(r"\b(audio|voice|memo)\b", low):
            rec_target = m_rec.group(1).strip()
            rec_low = rec_target.lower()
            if rec_low in ("screen", "my screen", "the screen", "desktop", "selected monitor", "monitor", "the selected monitor"):
                return ("start_screen_recording", {"mode": "fullscreen", "monitor_index": 1})
            app_clean = re.sub(r"\b(only|window|app|application|this)\b", "", rec_target, flags=re.IGNORECASE).strip()
            if not app_clean:
                return ("start_screen_recording", {"mode": "window", "target_app": "active"})
            return ("start_screen_recording", {"mode": "window", "target_app": app_clean})

        # 2b. Screenshot Management & Advanced Capture
        if re.search(r"\b(what changed since my last screenshot|tell me what changed)\b", low):
            return ("analyze_screen", {"question": text.strip(), "compare_previous": True})
        if re.search(r"\bopen\s+(?:my\s+)?(?:latest|last)\s+screenshot\b", low):
            return ("open_screenshot", {"target": "latest"})
        if re.search(r"\bopen\s+(?:my\s+)?screenshots?\s+folder\b", low):
            return ("open_screenshot_folder", {})
        if re.search(r"\bcompare\s+(?:my\s+)?(?:last|latest)\s+(?:two|2)\s+screenshots\b", low):
            return ("compare_screenshots", {})
        m_list_ss = re.search(r"\b(?:show|list|find)\s+(?:my\s+)?(?:last\s+)?(\d+|five|ten|yesterday'?s|today'?s)?\s*screenshots?\b", low)
        if m_list_ss:
            tok = (m_list_ss.group(1) or "").strip()
            if "yesterday" in tok:
                return ("list_screenshots", {"limit": 10, "date_filter": "yesterday"})
            if "today" in tok:
                return ("list_screenshots", {"limit": 10, "date_filter": "today"})
            num_map = {"five": 5, "ten": 10}
            lim = int(tok) if tok.isdigit() else num_map.get(tok, 5)
            return ("list_screenshots", {"limit": lim})
        m_ren_ss = re.search(r"\brename\s+(?:my\s+)?(?:last|latest)\s+screenshot\s+(?:to|as)\s+(.+?)[.!?]*$", t, flags=re.IGNORECASE)
        if m_ren_ss:
            return ("rename_screenshot", {"new_name": m_ren_ss.group(1).strip(), "target": "latest"})
        m_mov_ss = re.search(r"\b(?:move|save)\s+(?:that|this|my\s+last|my\s+latest)\s+screenshot\s+(?:to|into|in)\s+(?:my\s+)?(.+?)(?:\s+folder)?[.!?]*$", t, flags=re.IGNORECASE)
        if m_mov_ss:
            return ("move_screenshot", {"dest_folder": m_mov_ss.group(1).strip(), "target": "latest"})
        if re.search(r"\b(take a screenshot|screenshot|capture\s+(?:the\s+)?(?:entire\s+screen|screen|bottom\s+half|top\s+half|selected\s+region|section|both\s+monitors|this\s+app))\b", low):
            folder_m = re.search(r"\b(?:to|into|in)\s+(?:my\s+)?([A-Za-z0-9 _\-\\:]+?)(?:\s+folder)?[.!?]*$", t, flags=re.IGNORECASE)
            dest_folder = folder_m.group(1).strip() if folder_m and not re.search(r"\b(chrome|screen|page|monitor|half)\b", folder_m.group(1).lower()) else None
            if re.search(r"\b(both monitors|all monitors|multi[- ]?monitor)\b", low):
                return ("take_advanced_screenshot", {"mode": "all_monitors", "folder": dest_folder})
            if re.search(r"\b(full[- ]?page|entire page|current chrome page|chrome page)\b", low):
                return ("screenshot_full_page", {"folder": dest_folder})
            if re.search(r"\bbottom\s+half\b", low):
                return ("take_advanced_screenshot", {"mode": "active_window", "section": "bottom_half", "folder": dest_folder})
            if re.search(r"\btop\s+half\b", low):
                return ("take_advanced_screenshot", {"mode": "active_window", "section": "top_half", "folder": dest_folder})
            if re.search(r"\b(just\s+this\s+app|this\s+application|this\s+window|active\s+window)\b", low):
                return ("take_advanced_screenshot", {"mode": "active_window", "folder": dest_folder})
            return ("take_advanced_screenshot", {"mode": "fullscreen", "monitor_index": 1, "folder": dest_folder})

        # 2c. Text Extraction & Screen Reading
        if re.search(r"\bfind\s+all\s+email\s+addresses\s+on\s+(?:this\s+)?(?:page|screen|window)\b", low):
            return ("extract_screen_text", {"mode": "emails", "copy_to_clipboard": True})
        if re.search(r"\b(?:read|extract)\s+(?:the\s+)?error\s+message\b", low):
            return ("extract_screen_text", {"mode": "errors", "copy_to_clipboard": False})
        if re.search(r"\bcopy\s+(?:the\s+)?table\b", low):
            return ("extract_screen_text", {"mode": "table", "copy_to_clipboard": True})
        if re.search(r"\bextract\s+(?:the\s+)?code\s+from\s+(?:the\s+)?(?:screen|page|window)\b", low):
            return ("extract_screen_text", {"mode": "code", "copy_to_clipboard": True})
        if re.search(r"\b(?:extract|copy)\s+(?:all\s+)?(?:the\s+)?text\s+from\s+(?:this\s+)?(?:page|window|screen|section)\b", low):
            copy_flag = low.startswith("copy") or "clipboard" in low
            mode = "page" if "page" in low else ("window" if "window" in low else "auto")
            return ("extract_screen_text", {"mode": mode, "copy_to_clipboard": copy_flag})

        # 2d. Screen Intelligence & Visual Understanding
        if re.search(r"\b(what am i looking at|what is on my screen|summarise what'?s displayed|summarize what'?s displayed|explain this error|read this chart|find the important information on this page|find the button i need to press|find the problem in this app)\b", low):
            return ("analyze_screen", {"question": t, "compare_previous": False})
        if re.search(r"\b(what changed since my last screenshot|tell me what changed)\b", low):
            return ("analyze_screen", {"question": text.strip(), "compare_previous": True})

        # 2e. Universal Window Control, Scroll, Zoom, Navigation & Undo
        if re.match(r"^undo(?:\s+(?:that|last\s+action))?[.!?]*$", low):
            return ("universal_undo", {})
        if re.match(r"^(?:go\s+)?back(?:\s+to\s+(?:the\s+)?previous\s+page)?[.!?]*$", low):
            return ("universal_navigate", {"direction": "back"})
        if re.match(r"^(?:go\s+forward|forward\s+page)[.!?]*$", low):
            return ("universal_navigate", {"direction": "forward"})
        if re.match(r"^(?:refresh|reload)(?:\s+(?:this\s+)?(?:window|page|tab))?[.!?]*$", low):
            return ("universal_navigate", {"direction": "refresh"})

        m_zoom = re.match(r"^zoom\s+(in|out|reset)(?:\s+(twice|three\s+times|\d+\s*times?))?[.!?]*$", low)
        if m_zoom:
            d = m_zoom.group(1)
            rep = (m_zoom.group(2) or "").strip()
            steps = 2 if "twice" in rep else (3 if "three" in rep else (int(re.search(r"\d+", rep).group(0)) if re.search(r"\d+", rep) else 1))
            return ("universal_zoom", {"direction": d, "steps": steps})

        m_scroll = re.match(r"^scroll\s+(down|up|left|right|to\s+the\s+bottom|to\s+the\s+top)(?:\s+(?:a\s+)?(little|small|medium|large|of\s+the\s+page))?[.!?]*$", low)
        if m_scroll:
            raw_d = m_scroll.group(1)
            if "bottom" in raw_d:
                return ("universal_scroll", {"direction": "down", "amount": "bottom"})
            if "top" in raw_d:
                return ("universal_scroll", {"direction": "up", "amount": "top"})
            amt = (m_scroll.group(2) or "medium").replace("of the page", "medium").strip() or "medium"
            return ("universal_scroll", {"direction": raw_d, "amount": amt})

        m_win_act = re.match(
            r"^(maximi[sz]e|minimi[sz]e|close|switch\s+to|focus)\s+(?:the\s+)?(.+?)[.!?]*$",
            t,
            flags=re.IGNORECASE,
        )
        if m_win_act and not re.search(r"\btab\b", low):
            verb = m_win_act.group(1).lower()
            target_win = m_win_act.group(2).strip()
            act_norm = (
                "maximize" if verb.startswith("maxim") else
                "minimize" if verb.startswith("minim") else
                "close" if verb == "close" else
                "switch"
            )
            return ("universal_manage_window", {"action": act_norm, "target": target_win})

        # 2f. Universal Element Click / Right-Click / Double-Click / Dropdown
        m_dd = re.match(r"^open\s+(?:the\s+)?(.+?)\s+dropdown\s+and\s+select\s+(.+?)[.!?]*$", t, flags=re.IGNORECASE)
        if m_dd:
            return ("universal_interact_element", {"target": m_dd.group(1).strip() + " dropdown", "action": "select_option", "value": m_dd.group(2).strip()})
        m_dd2 = re.match(r"^open\s+the\s+dropdown\s+and\s+select\s+(.+?)[.!?]*$", t, flags=re.IGNORECASE)
        if m_dd2:
            return ("universal_interact_element", {"target": "dropdown", "action": "select_option", "value": m_dd2.group(1).strip()})

        m_click = re.match(
            r"^(right[- ]?click|double[- ]?click|middle[- ]?click|hover(?:\s+over)?|click|press)\s+(?:on\s+)?(?:the\s+)?(.+?)[.!?]*$",
            t,
            flags=re.IGNORECASE,
        )
        if m_click:
            verb = m_click.group(1).lower()
            elem_raw = m_click.group(2).strip()
            act = (
                "right_click" if "right" in verb else
                "double_click" if "double" in verb else
                "middle_click" if "middle" in verb else
                "hover" if "hover" in verb else
                "click"
            )
            rel_to = None
            m_rel = re.search(r"\b(?:next\s+to|beside|near|below|above)\s+(?:the\s+)?(.+)$", elem_raw, flags=re.IGNORECASE)
            if m_rel:
                rel_to = m_rel.group(1).strip()
                elem_raw = elem_raw[: m_rel.start()].strip() or "button"
            return ("universal_interact_element", {"target": elem_raw, "action": act, "relative_to": rel_to})

        if re.search(r"\b(ocr screen|read my screen|read the screen)\b", low):
            return ("ocr_screen", {"monitor_index": 1})
        if re.search(r"\b(what window is open|active window|current window)\b", low):
            return ("get_active_window", {})
        if re.search(r"\b(list windows|open windows)\b", low):
            return ("list_windows", {})

        # 3. Hardware / NPU diagnostics
        if re.search(r"\b(benchmark npu|test npu|benchmark openvino)\b", low):
            return ("benchmark_openvino", {"requested_device": "NPU"})
        if re.search(r"\b(hardware status|system status|check npu|diagnostics|cpu usage|ram usage)\b", low):
            return ("hardware_diagnostics", {"force_refresh": False})

        # 4. File search
        m_find = re.match(r"^(?:find|search for|locate)\s+(?:files?\s+)?(?:named\s+)?(.+)$", t, flags=re.IGNORECASE)
        if m_find and "email" not in low:
            raw_q = m_find.group(1).strip(" .!?")
            ext = None
            ext_m = re.search(r"\b(pdf|py|stl|step|f3d|docx|xlsx|zip|png|jpg|m)\b", raw_q.lower())
            if ext_m:
                ext = ext_m.group(1)
            cleaned_q = re.sub(r"\b(my|the|latest|version of|files?|documents?|pdfs?)\b", "", raw_q, flags=re.IGNORECASE).strip()
            return ("search_files", {"query": cleaned_q, "extension": ext})

        # 5. Email check
        if re.search(r"\b(check my emails|check emails|latest emails|inbox)\b", low):
            return ("search_emails", {"query": "", "max_results": 8})

        # 6. Universal Media / Music voice commands (GSMTC + Spotify + YouTube Music)
        if re.match(r"^(skip(\s+this)?\s+(song|track)|next\s+(song|track))$", low):
            return ("media_control", {"action": "next"})
        if re.match(r"^(previous|prev|last)\s+(song|track)$", low):
            return ("media_control", {"action": "previous"})
        m_pause = re.match(r"^(pause|stop)\s+(music|spotify|youtube(?:\s+music)?|media|playback)$", low)
        if m_pause:
            target_app = m_pause.group(2)
            sid = "spotify" if "spotify" in target_app else ("chrome" if "youtube" in target_app else None)
            return ("media_control", {"action": "pause", "session_id": sid})
        if re.match(r"^(resume|play)\s+(music|spotify|media|playback)$", low):
            sid = "spotify" if "spotify" in low else None
            return ("media_control", {"action": "play", "session_id": sid})
        if re.search(r"add\s+(this\s+)?(song|track)\s+to\s+(my\s+)?favou?rites", low):
            return ("spotify_add_favourite", {})
        m_sp_search = re.match(r"^search\s+(spotify|youtube\s+music)\s+for\s+(.+)$", t, flags=re.IGNORECASE)
        if m_sp_search:
            svc = "youtube_music" if "youtube" in m_sp_search.group(1).lower() else "spotify"
            return ("media_search_play", {"query": m_sp_search.group(2).strip(), "service": svc, "item_type": "track"})
        m_play_pl = re.match(r"^play\s+(?:my\s+)?(.+?)\s+playlist$", t, flags=re.IGNORECASE)
        if m_play_pl:
            return ("media_search_play", {"query": m_play_pl.group(1).strip(), "service": "spotify", "item_type": "playlist"})
        if re.match(r"^switch\s+to\s+youtube\s+music$", low):
            return ("media_search_play", {"query": "top hits", "service": "youtube_music", "item_type": "track"})

        # 7. Queued Dynamic Island file quick-open ("Open this in VS Code" / "Open this PDF in Acrobat")
        m_open_this = re.match(r"^open\s+(?:this|these)(?:\s+\w+)?\s+in\s+(.+)$", t, flags=re.IGNORECASE)
        if m_open_this:
            queued = file_drop_queue.get_paths()
            if queued:
                return ("open_file_in_app", {"file_path": queued[0], "app_name": m_open_this.group(1).strip()})

        # 8. Morning / Email briefing
        if re.search(r"\b(morning|email)\s+briefing\b", low):
            return ("email_morning_briefing", {"hours": 24})

        # 9. Remember fact
        m_rem = re.match(r"^remember(?:\s+that)?\s+(.+)$", t, flags=re.IGNORECASE)
        if m_rem:
            fact = m_rem.group(1).strip()
            return ("remember_fact", {"category": "user_note", "title": fact[:60], "content": fact})

        return None

    # ---- Main Chat / Command Entrypoint ----

    async def handle_message(
        self,
        user_text: str,
        session_id: str = "default",
        force_provider: Optional[str] = None,
    ) -> dict[str, Any]:
        """Process a user message: direct tool execution, multi-step task, or conversational response."""
        memory_store.add_message(session_id=session_id, role="user", content=user_text)
        await self._emit_state("processing", {"query": user_text})

        try:
            # 0. Live workflow follow-ups, mutations, stop-all, resume, and task-history queries
            followup = await orchestrator.try_handle_followup(user_text, force_provider=force_provider)
            if followup and followup.get("handled"):
                reply_text = followup.get("reply") or "Updated workflow."
                wf = followup.get("workflow")
                saved = memory_store.add_message(
                    session_id=session_id,
                    role="assistant",
                    content=reply_text,
                    provider="orchestrator",
                    model="workflow-manager",
                    device="LOCAL",
                    metadata={"workflow_id": wf["id"]} if isinstance(wf, dict) else {},
                )
                await self._emit_state("idle", {})
                return {"message": saved, "workflow": wf}

            # 1. Multi-task detection BEFORE single-intent matching so NO part of a multi-task request is ever dropped!
            if orchestrator.is_multi_task_request(user_text):
                wf = await orchestrator.run_workflow(user_text, force_provider=force_provider)
                reply_text = wf.get("summary") or wf.get("error") or f"Workflow {wf['status']}."
                saved = memory_store.add_message(
                    session_id=session_id,
                    role="assistant",
                    content=reply_text,
                    provider=wf.get("provider", "orchestrator"),
                    model=wf.get("model", "multi-task-dag"),
                    device="LOCAL",
                    metadata={"workflow_id": wf["id"], "task_id": wf["id"], "task_status": wf["status"]},
                )
                await self._emit_state("idle", {})
                return {"message": saved, "workflow": wf, "task": orchestrator._to_legacy_task_view(wf)}

            # 2. Check direct deterministic local intent for single-step commands (fast, offline, reliable)
            direct = self._match_direct_intent(user_text)
            if direct:
                tool_name, tool_args = direct
                await self._emit_state("executing", {"tool": tool_name, "arguments": tool_args})
                tool_res = await tool_registry.execute(tool_name, tool_args)
                reply_text = self._format_direct_tool_reply(tool_name, tool_args, tool_res)
                saved = memory_store.add_message(
                    session_id=session_id,
                    role="assistant",
                    content=reply_text,
                    provider="local-tool",
                    model=tool_name,
                    device="LOCAL",
                    metadata={"tool": tool_name, "result": tool_res},
                )
                await self._emit_state("idle", {})
                return {"message": saved, "tool_result": tool_res}

            # 3. Check if this looks like a complex single-sentence autonomous task
            if self._looks_like_multistep_task(user_text):
                wf = await orchestrator.run_workflow(user_text, force_provider=force_provider)
                reply_text = wf.get("summary") or wf.get("error") or f"Workflow {wf['status']}."
                saved = memory_store.add_message(
                    session_id=session_id,
                    role="assistant",
                    content=reply_text,
                    provider=wf.get("provider", "orchestrator"),
                    model=wf.get("model", "multi-task-dag"),
                    device="LOCAL",
                    metadata={"workflow_id": wf["id"], "task_id": wf["id"], "task_status": wf["status"]},
                )
                await self._emit_state("idle", {})
                return {"message": saved, "workflow": wf, "task": orchestrator._to_legacy_task_view(wf)}

            # 3. Standard conversational response with memory recall
            recalled = memory_store.search_memories(user_text, top_k=4) if settings.memory_enabled else []
            history = memory_store.get_messages(session_id=session_id, limit=12)

            sys_prompt = (
                "You are JARVIS, a helpful, concise, local-first Windows 11 AI operating assistant "
                "running inside the ULTRON interface on a Samsung Galaxy Book5 Pro (Intel Core Ultra 7 258V, "
                "Intel Arc 140V GPU, Intel AI Boost NPU). "
                "Be accurate, direct, and never claim actions you did not perform."
            )
            if recalled:
                mem_lines = "\n".join(f"- [{m['category']}] {m['title']}: {m['content']}" for m in recalled)
                sys_prompt += f"\n\nRelevant persistent memories:\n{mem_lines}"
            queue_ctx = file_drop_queue.build_context_summary()
            if queue_ctx:
                sys_prompt += f"\n\n{queue_ctx}"

            messages = [ChatMessage(role="system", content=sys_prompt)]
            for h in history:
                messages.append(ChatMessage(role=h["role"], content=h["content"]))

            llm_resp = await model_router.chat(messages, force_provider=force_provider)
            saved = memory_store.add_message(
                session_id=session_id,
                role="assistant",
                content=llm_resp.content,
                provider=llm_resp.provider,
                model=llm_resp.model,
                device=llm_resp.device,
                latency_ms=llm_resp.latency_ms,
            )
            await self._emit_state("idle", {})
            return {"message": saved, "llm": llm_resp.to_dict()}

        except Exception as exc:
            await self._emit_state("error", {"error": str(exc)})
            saved = memory_store.add_message(
                session_id=session_id,
                role="assistant",
                content=f"Error processing request: {exc}",
                provider="system",
                model="error",
                device="LOCAL",
            )
            return {"message": saved, "error": str(exc)}

    def _looks_like_multistep_task(self, text: str) -> bool:
        cleaned = strip_conversational_fillers(text)
        low = cleaned.lower()
        connectors = (
            " and ",
            " then ",
            " or ",
            " otherwise ",
            " as well as ",
            " also ",
            " plus ",
            " along with ",
            " followed by ",
            ", ",
            " saying ",
            " in chrome",
            " in vs code",
            " in gmail",
            " in outlook",
        )
        has_action = bool(ACTION_VERB_RE.search(cleaned))
        has_connector = any(c in low for c in connectors)
        return has_action and has_connector and len(cleaned) > 18

    def _format_direct_tool_reply(self, tool_name: str, args: dict[str, Any], res: dict[str, Any]) -> str:
        if not res.get("ok", True):
            return f"Could not complete `{tool_name}`: {res.get('error', 'Unknown error')}"
        if tool_name == "launch_application":
            return f"Launched **{res.get('launched')}** ({res.get('type')})."
        if tool_name == "capture_screen":
            return f"Captured desktop screenshot ({res.get('width')}x{res.get('height')}) saved to `{res.get('saved_path')}`."
        if tool_name == "get_active_window":
            return f"Active window: **{res.get('name') or 'Unknown'}** (PID: {res.get('process_id')})."
        if tool_name == "list_windows":
            names = [w["name"] for w in res.get("result", res) if isinstance(w, dict)][:10] if isinstance(res, list) else []
            return "Open windows:\n" + "\n".join(f"- {n}" for n in names) if names else "Listed open windows."
        if tool_name == "search_files":
            items = res.get("results", [])[:10]
            if not items:
                return f"No files found matching '{args.get('query')}'."
            lines = "\n".join(f"- `{i['name']}` — `{i['path']}`" for i in items)
            return f"Found {res.get('count')} item(s):\n{lines}"
        if tool_name == "hardware_diagnostics":
            tel = res.get("telemetry", {})
            ov = res.get("openvino", {})
            devs = ", ".join(d["id"] for d in ov.get("devices", [])) or "None"
            return (
                f"**System Telemetry** — CPU: {tel.get('cpu', {}).get('percent')}% | "
                f"RAM: {tel.get('ram', {}).get('used_gb')}/{tel.get('ram', {}).get('total_gb')} GB | "
                f"OpenVINO Devices: {devs} | NPU Available: {ov.get('npu_available')}"
            )
        if tool_name == "benchmark_openvino":
            return (
                f"OpenVINO benchmark complete — Requested: **{res.get('requested_device')}**, "
                f"Actual execution device: **{res.get('actual_device')}**, "
                f"Avg latency: **{res.get('latency_ms')} ms** "
                f"(Fallback used: {res.get('fallback_used')})."
            )
        if tool_name == "open_website":
            if res.get("reused_existing_tab"):
                return f"Switched to your already-open **{res.get('label') or res.get('title')}** tab in Chrome."
            mode_note = f" (tab #{res['tab_index']})" if res.get("tab_index") else ""
            return f"Opened **{res.get('label') or args.get('target')}**{mode_note} in Chrome (`{res.get('url')}`)."
        if tool_name == "google_workspace":
            svc = (res.get("label") or res.get("service") or "Google Workspace")
            if res.get("reused_existing_tab"):
                return f"Switched to your existing **{svc}** tab in Chrome."
            extra = f" for **{res.get('query')}**" if res.get("query") else (f" ({res.get('date_hint')})" if res.get("date_hint") else "")
            return f"Opened **{svc}**{extra} in Chrome (`{res.get('url')}`)."
        if tool_name == "browser_pin_tab":
            return f"{str(res.get('action', 'Updated')).title()} Chrome tab **{res.get('title')}**."
        if tool_name == "browser_search_tabs":
            matches = res.get("matches", [])
            if not matches:
                return f"No open Chrome tabs match '{res.get('query')}'."
            lines = "\n".join(f"- [{m['index']}] {m.get('title') or m.get('url')}" for m in matches)
            return f"Found {len(matches)} matching Chrome tab(s):\n{lines}"
        if tool_name == "browser_organise_tabs":
            return (
                f"Organised Chrome tabs: found {res.get('duplicates_found', 0)} duplicate(s), "
                f"closed {res.get('duplicates_closed', 0)}."
            )
        if tool_name == "browser_open_tabs":
            tabs = res.get("tabs", [])
            lines = "\n".join(f"- **{t.get('title') or t.get('target')}** ({t.get('url')})" for t in tabs if t.get("ok"))
            return f"Opened {res.get('opened_count', 0)} Chrome tab(s):\n{lines}"
        if tool_name == "browser_list_tabs":
            tabs = res.get("tabs", [])
            if not tabs:
                return "No Chrome tabs are currently open."
            lines = "\n".join(
                f"- [{t['index']}] {'**(active)** ' if t.get('active') else ''}{t.get('title') or t.get('url')}"
                for t in tabs
            )
            return f"Open Chrome tabs ({len(tabs)}):\n{lines}"
        if tool_name == "browser_switch_tab":
            return f"Switched to Chrome tab **{res.get('title')}** ({res.get('url')})."
        if tool_name == "browser_search_google":
            return f"Searched Google for **{res.get('search_query')}** in Chrome."
        if tool_name == "ocr_screen":
            return f"Windows 11 OCR read {res.get('word_count', 0)} word(s) from the screen."
        if tool_name == "remember_fact":
            return f"Saved to persistent memory: **{res.get('title')}**."
        if tool_name == "start_antigravity_cli":
            return res.get("message") or f"Started Antigravity CLI in PowerShell (PID {res.get('pid')})."
        if tool_name == "send_antigravity_prompt":
            return res.get("message") or f"Sent prompt to Antigravity CLI."
        if tool_name == "moodle_list_modules":
            mods = res.get("modules", [])[:12]
            lines = "\n".join(f"- **{m['title']}**" for m in mods)
            return f"Found {res.get('count', len(mods))} UCL Moodle module(s):\n{lines}"
        if tool_name == "moodle_open_module":
            return (
                f"Opened **{res.get('module_name')}** on UCL Moodle "
                f"({res.get('section')}, {res.get('found_count', 0)} matching resource(s))."
            )
        if tool_name == "moodle_download_materials":
            files = res.get("downloaded_files", [])
            lines = "\n".join(f"- `{f['filename']}` ({f['size_bytes']} bytes)" for f in files[:15])
            return (
                f"Downloaded **{res.get('downloaded_count', len(files))}** file(s) from "
                f"**{res.get('module_name')}** ({res.get('section')}) into `{res.get('dest_dir')}`:\n{lines}"
            )
        return f"Executed `{tool_name}` successfully."

    # ---- Multi-Step Autonomous Task Planner & Executor ----

    async def run_autonomous_task(
        self, goal: str, force_provider: Optional[str] = None
    ) -> dict[str, Any]:
        task_id = str(uuid.uuid4())[:10]
        cancel_ev = asyncio.Event()
        self._cancel_flags[task_id] = cancel_ev

        task: dict[str, Any] = {
            "id": task_id,
            "goal": goal,
            "status": "planning",
            "plan": [],
            "steps": [],
            "result": "",
            "error": "",
            "provider": "",
            "model": "",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self._active_tasks[task_id] = task
        await self._emit_state("executing", {"task_id": task_id, "goal": goal})
        await self._emit_task(task)

        try:
            # Step 1: Generate structured plan using LLM (with deterministic fallback)
            tools_desc = json.dumps(tool_registry.list_tools(), indent=2)
            plan_prompt = (
                "You are the JARVIS Autonomous Computer-Use Task Planner. Convert the user's goal into a JSON array "
                "of sequential tool calls. Output ONLY valid JSON: "
                '{"steps": [{"description": "...", "tool": "tool_name", "arguments": {...}}]}.\n'
                "Priority Order:\n"
                "1. Official APIs (files, email API) when suitable.\n"
                "2. Universal existing-Chrome & Google Workspace tools (open_website, google_workspace, browser_open_tabs, browser_list_tabs, browser_switch_tab, browser_close_tab, browser_pin_tab, browser_search_tabs, browser_organise_tabs) and Deep Chrome DOM automation (browser_navigate, browser_search_google, browser_click, browser_fill, webmail_*).\n"
                "3. Windows UI Automation (click_ui_element, set_ui_text, select_menu_item, read_window_text, wait_for_window).\n"
                "4. Visual OCR fallback (ocr_screen, click_text_on_screen).\n"
                "5. Coordinate mouse/keyboard control only as last resort.\n"
                "CRITICAL SAFETY RULES:\n"
                "- For ANY outgoing email or reply, use webmail_prepare_reply or webmail_prepare_compose so JARVIS stops before sending and asks the user for approval.\n"
                "- NEVER plan a click on 'Send' or a Ctrl+Enter hotkey in email.\n"
                "- Use ONLY tools from the provided catalog (1 to 7 concise steps).\n"
                "- Never invent shell commands.\n"
                f"Available tools:\n{tools_desc}"
            )
            plan_resp = await model_router.chat(
                [
                    ChatMessage(role="system", content=plan_prompt),
                    ChatMessage(role="user", content=f"Goal: {goal}"),
                ],
                force_provider=force_provider,
                temperature=0.1,
                json_mode=True,
            )
            task["provider"] = plan_resp.provider
            task["model"] = plan_resp.model

            planned_steps = self._parse_plan_json(plan_resp.content)
            if not planned_steps:
                planned_steps = self._fallback_rule_plan(goal)

            task["plan"] = planned_steps
            task["status"] = "running"
            await self._emit_task(task)

            if not planned_steps:
                task["status"] = "failed"
                task["error"] = (
                    "Could not create an automated tool plan (no LLM active and goal did not match built-in rules). "
                    "Start Ollama or enable your independent Gemini API key for complex multi-step planning."
                )
                await self._emit_task(task)
                return task

            # Step 2: Execute each step with retry (1 retry) and cancellation support
            executed_outputs: list[dict[str, Any]] = []
            for idx, step in enumerate(planned_steps):
                if cancel_ev.is_set():
                    task["status"] = "cancelled"
                    task["error"] = "Task cancelled by user."
                    await self._emit_task(task)
                    return task

                step_record: dict[str, Any] = {
                    "index": idx + 1,
                    "description": step.get("description", step["tool"]),
                    "tool": step["tool"],
                    "arguments": step.get("arguments", {}),
                    "status": "running",
                    "output": None,
                }
                task["steps"].append(step_record)
                await self._emit_task(task)

                res: dict[str, Any] = {}
                for attempt in range(2):
                    res = await tool_registry.execute(step["tool"], step.get("arguments", {}))
                    if res.get("ok", True):
                        break
                    await asyncio.sleep(0.3)

                step_record["output"] = res
                step_record["status"] = "done" if res.get("ok", True) else "error"
                executed_outputs.append(step_record)
                await self._emit_task(task)

                # Stop-Before-Send / Approval Checkpoint: halt autonomous loop cleanly and notify user!
                if isinstance(res, dict) and res.get("awaiting_user_approval"):
                    task["status"] = "awaiting_approval"
                    task["result"] = res.get(
                        "message",
                        "Prepared action is ready and stopped before execution. Waiting for your approval.",
                    )
                    await self._emit_task(task)
                    return task

            # Step 3: Verify & summarise completion
            ok_count = sum(1 for s in executed_outputs if s["status"] == "done")
            summary_lines = [
                f"Autonomous task completed ({ok_count}/{len(executed_outputs)} steps succeeded):"
            ]
            for s in executed_outputs:
                summary_lines.append(f"- Step {s['index']} [{s['status']}]: {s['description']} (`{s['tool']}`)")
            task["status"] = "completed" if ok_count == len(executed_outputs) else "completed_with_errors"
            task["result"] = "\n".join(summary_lines)
            await self._emit_task(task)
            return task

        except Exception as exc:
            task["status"] = "failed"
            task["error"] = str(exc)
            await self._emit_task(task)
            return task
        finally:
            self._cancel_flags.pop(task_id, None)
            await self._emit_state("idle", {})

    def _parse_plan_json(self, text: str) -> list[dict[str, Any]]:
        if not text:
            return []
        try:
            # Strip markdown code fences if present
            cleaned = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
            data = json.loads(cleaned)
            steps = data.get("steps", []) if isinstance(data, dict) else data
            valid = []
            if isinstance(steps, list):
                for s in steps:
                    if isinstance(s, dict) and s.get("tool") and tool_registry.get(s["tool"]):
                        valid.append(
                            {
                                "description": s.get("description", s["tool"]),
                                "tool": s["tool"],
                                "arguments": s.get("arguments") if isinstance(s.get("arguments"), dict) else {},
                            }
                        )
            return valid
        except Exception:
            return []

    def _fallback_rule_plan(self, goal: str) -> list[dict[str, Any]]:
        """Deterministic fallback planner for common multi-step computer-use patterns when no LLM is running."""
        low = goal.lower()
        steps: list[dict[str, Any]] = []

        # Pattern 1: Email reply workflow (ALWAYS stops before sending!)
        if any(w in low for w in ("reply", "respond")) and any(w in low for w in ("email", "gmail", "outlook", "mail")):
            provider = "outlook" if "outlook" in low else "gmail"
            q_match = re.search(r"(?:from|about)\s+([a-z0-9\s\-_@.]+?)(?:,|and |write|reply|saying|$)", goal, flags=re.IGNORECASE)
            query = q_match.group(1).strip(" .!?") if q_match else ""
            body_match = re.search(r"saying\s+(.+?)(?:\s+and\s+leave|$)", goal, flags=re.IGNORECASE)
            reply_body = body_match.group(1).strip(" .\"'") if body_match else "Thank you for your email."
            steps.append(
                {
                    "description": f"Prepare {provider.title()} reply (stopping before send)",
                    "tool": "webmail_prepare_reply",
                    "arguments": {"provider": provider, "query": query, "reply_body": reply_body},
                }
            )
            return steps

        # Pattern 2: Open multiple tabs
        m_tabs = re.search(r"open\s+(?:\w+\s+)?tabs?\s*(?::|with|for)?\s*(.+)$", goal, flags=re.IGNORECASE)
        if m_tabs:
            parts = [p.strip(" .!?") for p in re.split(r",|\band\b", m_tabs.group(1), flags=re.IGNORECASE) if p.strip(" .!?")]
            if parts:
                steps.append(
                    {"description": f"Open {len(parts)} Chrome tabs", "tool": "browser_open_tabs", "arguments": {"targets": parts}}
                )
                return steps

        # Pattern 3: Chrome / Google search or URL navigation
        url_m = re.search(r"(https?://\S+|www\.\S+)", goal)
        if url_m:
            steps.append(
                {"description": f"Navigate to {url_m.group(1)}", "tool": "browser_navigate", "arguments": {"url": url_m.group(1)}}
            )
            steps.append({"description": "Extract page information", "tool": "browser_extract", "arguments": {}})
        elif "chrome" in low and ("github" in low or "moodle" in low or "gmail" in low or "drive" in low or "docs" in low):
            site = (
                "github" if "github" in low
                else "ucl moodle" if "moodle" in low
                else "google drive" if "drive" in low
                else "google docs" if "docs" in low
                else "gmail"
            )
            steps.append({"description": f"Open {site} in existing Chrome", "tool": "open_website", "arguments": {"target": site}})
        elif "chrome" in low and any(w in low for w in ("search", "find", "documentation", "paper")):
            cleaned = re.sub(r"\b(open chrome|and|find|search|for|in a new tab|the latest)\b", "", goal, flags=re.IGNORECASE).strip(" ,.")
            steps.append(
                {"description": f"Search Google for '{cleaned}'", "tool": "browser_search_google", "arguments": {"query": cleaned, "new_tab": True}}
            )

        if "screenshot" in low:
            steps.append({"description": "Capture desktop screenshot", "tool": "capture_screen", "arguments": {"save": True}})
        if "organise" in low or "organize" in low:
            steps.append(
                {
                    "description": "Preview folder organisation",
                    "tool": "organise_folder",
                    "arguments": {"folder_path": str(settings.resolved_downloads()), "dry_run": True},
                }
            )
        return steps


jarvis_agent = JarvisAgent()
