"""JARVIS Multi-Task Orchestration, Sequential Execution & Task Memory Engine.

Central orchestration layer shared by voice, text, Dynamic Island, browser automation,
and desktop control.

Key guarantees:
1. Never silently ignores part of a multi-instruction request (2, 5, 10+ tasks).
2. Preserves chronological order and explicit/implicit dependencies.
3. Passes real upstream outputs into downstream tasks via shared workflow context.
4. Parallelises independent non-conflicting tasks where safe, while serialising UI/dependent chains.
5. Recovers from failures via retries + alternative fallback tools without restarting completed tasks.
6. Pauses only the specific task needing approval (e.g., Stop-Before-Send email, overwrite, delete)
   without blocking unrelated safe tasks.
7. Supports live mid-flight follow-up mutations ("Also ...", "Skip ...", "Move last task to beginning",
   "Stop everything", "Continue where you left off", "Do the same for the second document",
   "Now repeat that for Outlook") and persistent SQLite workflow history queries.
"""
from __future__ import annotations

import asyncio
import copy
import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from backend.agent.nlu import (
    ACTION_VERB_RE,
    ACTION_VERB_WORDS,
    detect_negation,
    normalize_verb_synonyms,
    split_alternative_or,
    strip_conversational_fillers,
)
from backend.computer.moodle import extract_week_number, parse_moodle_instruction
from backend.computer.sites import clean_site_target, is_known_website
from backend.config import settings
from backend.files.drop_queue import file_drop_queue
from backend.memory.store import memory_store
from backend.models.base import ChatMessage
from backend.models.router import model_router
from backend.tools.registry import tool_registry


VALID_TASK_STATUSES = {
    "pending",
    "in_progress",
    "waiting_for_information",
    "waiting_for_approval",
    "completed",
    "failed",
    "skipped",
}

# Tools that are safe to run concurrently when in independent branches (do not fight over mouse/window focus)
PARALLEL_SAFE_TOOLS = {
    "search_files",
    "search_document_contents",
    "read_pdf",
    "find_duplicates",
    "search_emails",
    "email_morning_briefing",
    "hardware_diagnostics",
    "benchmark_openvino",
    "summarise_content",
    "write_text_file",
    "download_file",
    "media_control",
    "media_search_play",
    "media_state",
    "spotify_add_favourite",
    "remember_fact",
    "recall_memory",
    "list_screenshots",
    "search_screen_history",
}

# Automatic alternative-method fallbacks when a primary tool fails
TOOL_FALLBACK_MAP: dict[str, tuple[str, Callable[[dict[str, Any]], dict[str, Any]]]] = {
    "webmail_search_emails": (
        "search_emails",
        lambda args: {"query": args.get("query", ""), "max_results": 8},
    ),
    "search_emails": (
        "webmail_search_emails",
        lambda args: {"provider": "gmail", "query": args.get("query", "")},
    ),
    "open_website": (
        "browser_navigate",
        lambda args: {"url": args.get("target", "")},
    ),
    "extract_screen_text": (
        "ocr_screen",
        lambda _args: {"monitor_index": 1},
    ),
    "click_ui_element": (
        "click_text_on_screen",
        lambda args: {"text": args.get("name", args.get("target", ""))},
    ),
    "universal_interact_element": (
        "click_text_on_screen",
        lambda args: {"text": args.get("target", "")},
    ),
    "open_file_in_app": (
        "launch_application",
        lambda args: {"query": args.get("file_path") or args.get("app_name", "")},
    ),
}

# Action verbs used to detect multi-instruction prompts (shared with NLU module)
_ACTION_VERB_RE = ACTION_VERB_RE


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_target_app(clause: str, tool_name: str, args: dict[str, Any]) -> str:
    low = clause.lower()
    for name, label in (
        ("antigravity", "Antigravity CLI"),
        ("agy", "Antigravity CLI"),
        ("gmail", "Gmail"),
        ("outlook", "Outlook"),
        ("google drive", "Google Drive"),
        ("google docs", "Google Docs"),
        ("google sheets", "Google Sheets"),
        ("google slides", "Google Slides"),
        ("google calendar", "Google Calendar"),
        ("calendar", "Google Calendar"),
        ("youtube music", "YouTube Music"),
        ("youtube", "YouTube"),
        ("spotify", "Spotify"),
        ("vs code", "VS Code"),
        ("vscode", "VS Code"),
        ("fusion 360", "Fusion 360"),
        ("word", "Microsoft Word"),
        ("excel", "Microsoft Excel"),
        ("acrobat", "Adobe Acrobat"),
        ("github", "GitHub"),
        ("moodle", "UCL Moodle"),
        ("chrome", "Google Chrome"),
    ):
        if name in low:
            return label
    if tool_name.startswith("browser_") or tool_name in ("open_website", "google_workspace"):
        return str(args.get("service") or args.get("target") or "Chrome").title()
    if tool_name.startswith("webmail_") or "email" in tool_name:
        return str(args.get("provider") or "Email").title()
    if tool_name.startswith("media_") or "spotify" in tool_name:
        return "Spotify / Media"
    if tool_name in ("search_files", "write_text_file", "move_file", "copy_file", "download_file", "read_pdf"):
        return "File System"
    if tool_name == "summarise_content":
        return "JARVIS AI"
    if tool_name == "launch_application":
        return str(args.get("query") or "Windows App")
    return "Windows Desktop"


class MultiTaskOrchestrator:
    """Central multi-task planning, dependency execution, and workflow memory engine."""

    def __init__(self) -> None:
        self._workflows: dict[str, dict[str, Any]] = {}
        self._cancel_flags: dict[str, asyncio.Event] = {}
        self._running_tasks: dict[str, asyncio.Task[Any]] = {}
        self._active_workflow_id: Optional[str] = None
        self._on_state_change: Optional[Callable[[str, dict[str, Any]], Any]] = None
        self._on_workflow_update: Optional[Callable[[dict[str, Any]], Any]] = None
        self._on_task_update: Optional[Callable[[dict[str, Any]], Any]] = None

    def set_callbacks(
        self,
        on_state_change: Optional[Callable[[str, dict[str, Any]], Any]] = None,
        on_workflow_update: Optional[Callable[[dict[str, Any]], Any]] = None,
        on_task_update: Optional[Callable[[dict[str, Any]], Any]] = None,
    ) -> None:
        self._on_state_change = on_state_change
        self._on_workflow_update = on_workflow_update
        self._on_task_update = on_task_update

    async def _emit_state(self, state: str, detail: Optional[dict[str, Any]] = None) -> None:
        if self._on_state_change:
            try:
                res = self._on_state_change(state, detail or {})
                if asyncio.iscoroutine(res):
                    await res
            except Exception:
                pass

    async def _emit_workflow(self, wf: dict[str, Any]) -> None:
        wf["updated_at"] = _utc_now()
        self._refresh_workflow_views(wf)
        memory_store.save_workflow(wf)
        memory_store.save_task(self._to_legacy_task_view(wf))
        if self._on_workflow_update:
            try:
                res = self._on_workflow_update(wf)
                if asyncio.iscoroutine(res):
                    await res
            except Exception:
                pass
        if self._on_task_update:
            try:
                res = self._on_task_update(self._to_legacy_task_view(wf))
                if asyncio.iscoroutine(res):
                    await res
            except Exception:
                pass

    @staticmethod
    def _refresh_workflow_views(wf: dict[str, Any]) -> None:
        tasks = wf.get("tasks", [])
        total = len(tasks)
        completed = sum(1 for t in tasks if t["status"] == "completed")
        failed = sum(1 for t in tasks if t["status"] == "failed")
        skipped = sum(1 for t in tasks if t["status"] == "skipped")
        waiting_approval = sum(1 for t in tasks if t["status"] == "waiting_for_approval")
        in_progress = [t for t in tasks if t["status"] == "in_progress"]
        current = in_progress[0] if in_progress else next(
            (t for t in tasks if t["status"] in ("waiting_for_approval", "pending")), None
        )
        wf["progress"] = {
            "total": total,
            "completed": completed,
            "failed": failed,
            "skipped": skipped,
            "waiting_for_approval": waiting_approval,
            "in_progress": len(in_progress),
            "pending": sum(1 for t in tasks if t["status"] == "pending"),
            "current_index": current["order"] if current else total,
            "current_description": current["description"] if current else "",
            "percent": round((completed + skipped) / max(1, total) * 100),
        }

    @staticmethod
    def _to_legacy_task_view(wf: dict[str, Any]) -> dict[str, Any]:
        """Provide backward-compatible TaskItem structure with enriched workflow fields."""
        tasks = wf.get("tasks", [])
        return {
            "id": wf["id"],
            "goal": wf["goal"],
            "status": wf["status"],
            "plan": [
                {
                    "id": t["id"],
                    "order": t["order"],
                    "description": t["description"],
                    "tool": t["tool"],
                    "arguments": t.get("arguments", {}),
                    "dependencies": t.get("dependencies", []),
                    "target_app": t.get("target_app", ""),
                    "status": t["status"],
                }
                for t in tasks
            ],
            "steps": [
                {
                    "index": t["order"],
                    "id": t["id"],
                    "description": t["description"],
                    "tool": t["tool"],
                    "status": "done" if t["status"] == "completed" else ("error" if t["status"] == "failed" else t["status"]),
                    "raw_status": t["status"],
                    "target_app": t.get("target_app", ""),
                    "summary": t.get("summary", ""),
                    "error": t.get("error", ""),
                    "skip_reason": t.get("skip_reason", ""),
                    "output": t.get("result"),
                }
                for t in tasks
                if t["status"] != "pending"
            ],
            "tasks": tasks,
            "progress": wf.get("progress", {}),
            "files_created": wf.get("files_created", []),
            "result": wf.get("summary", ""),
            "error": wf.get("error", ""),
            "provider": wf.get("provider", ""),
            "model": wf.get("model", ""),
            "created_at": wf.get("created_at", _utc_now()),
        }

    # ---- Workflow Inspection & Access ----

    def get_active_workflow(self) -> Optional[dict[str, Any]]:
        if self._active_workflow_id and self._active_workflow_id in self._workflows:
            wf = self._workflows[self._active_workflow_id]
            if wf["status"] in ("planning", "in_progress", "waiting_for_approval"):
                return wf
        return None

    def get_workflow(self, workflow_id: str) -> Optional[dict[str, Any]]:
        if workflow_id in self._workflows:
            return self._workflows[workflow_id]
        return memory_store.get_workflow(workflow_id)

    def list_workflows(self, limit: int = 25) -> list[dict[str, Any]]:
        persisted = memory_store.list_workflows(limit=limit)
        by_id = {w["id"]: w for w in persisted}
        for wid, w in self._workflows.items():
            by_id[wid] = w
        items = list(by_id.values())
        items.sort(key=lambda w: w.get("updated_at", ""), reverse=True)
        return items[:limit]

    def cancel_workflow(self, workflow_id: str) -> bool:
        ev = self._cancel_flags.get(workflow_id)
        if ev:
            ev.set()
            wf = self._workflows.get(workflow_id)
            if wf:
                wf["status"] = "cancelled"
                for t in wf["tasks"]:
                    if t["status"] in ("pending", "in_progress", "waiting_for_approval"):
                        t["status"] = "skipped"
                        t["skip_reason"] = "Cancelled by user."
                memory_store.save_workflow(wf)
            return True
        return False

    def stop_all_workflows(self) -> int:
        count = 0
        for wid in list(self._cancel_flags.keys()):
            if self.cancel_workflow(wid):
                count += 1
        return count

    # ---- Multi-Task Detection ----

    def is_multi_task_request(self, text: str) -> bool:
        """Return True when the user's message contains 2+ tasks, alternatives ('or'/'otherwise'),
        or multi-clause instructions (including 'as well as', 'also', 'and', 'not'/'don't', 'maybe', etc.)."""
        t = strip_conversational_fillers(text)
        if not t or len(t) < 10:
            return False
        low = t.lower()

        # Single atomic commands that contain 'and' as part of their own syntax
        if re.match(r"^open\s+(?:\w+\s+)?tabs?\s*(?::|with|for)?\s+[^.!?]+$", t, flags=re.IGNORECASE):
            if not re.search(
                r"\b(then|also|as\s+well\s+as|after\s+that|next|and\s+(?:check|find|download|play|summari[sz]e|save|reply|draft))\b",
                low,
            ):
                return False
        if re.match(r"^open\s+(?:the\s+)?.+?\s+dropdown\s+and\s+select\s+.+$", t, flags=re.IGNORECASE):
            return False

        # Alternative/fallback instruction ("Open Chrome or Edge", "Check Gmail, otherwise Outlook")
        _, alt_clause = split_alternative_or(t)
        if alt_clause and ACTION_VERB_RE.search(t):
            return True

        clauses = self._split_into_clauses(t)
        if len(clauses) >= 2:
            return True

        # Check explicit multi-step / additive / negation connectors with multiple action verbs
        if re.search(
            r"\b(then|also|after\s+that|afterwards|next|finally|meanwhile|plus|as\s+well\s+as|"
            r"along\s+with|together\s+with|in\s+addition|followed\s+by|but\s+don'?t|but\s+not|except|without)\b",
            low,
        ):
            verbs = _ACTION_VERB_RE.findall(t)
            if len(verbs) >= 2:
                return True

        return False

    # ---- Natural-Language Follow-Up & History Handler ----

    async def try_handle_followup(
        self,
        user_text: str,
        force_provider: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Handle live workflow control, follow-up mutations, and task-history queries.

        Returns None if the message is not a follow-up/control/history command.
        """
        t = strip_conversational_fillers(user_text)
        low = t.lower().strip(" .!?")

        # 1. Stop everything
        if re.match(
            r"^(stop\s+everything|cancel\s+(?:everything|all(?:\s+tasks)?)|abort\s+all|halt\s+all|never\s*mind\s+everything|forget\s+everything)$",
            low,
        ):
            stopped = self.stop_all_workflows()
            await self._emit_state("idle", {})
            return {
                "handled": True,
                "reply": (
                    f"Stopped all active workflows ({stopped} cancelled)."
                    if stopped
                    else "No active workflows were running. All clear."
                ),
            }

        # 2. Task history queries
        if re.search(r"\b(what\s+did\s+you\s+complete|what\s+have\s+you\s+completed|show\s+(?:me\s+)?completed\s+tasks)\b", low):
            wf = self.get_active_workflow() or memory_store.get_latest_workflow()
            if not wf:
                return {"handled": True, "reply": "No workflow history recorded yet."}
            done = [x for x in wf.get("tasks", []) if x["status"] == "completed"]
            if not done:
                return {"handled": True, "reply": f"No tasks were completed in the latest workflow (`{wf['goal'][:80]}`)."}
            lines = [f"Completed in workflow **{wf['id']}** ({len(done)}/{len(wf['tasks'])}):"]
            for x in done:
                lines.append(f"- Task {x['order']}: {x['description']}" + (f" — {x['summary']}" if x.get("summary") else ""))
            return {"handled": True, "reply": "\n".join(lines), "workflow": wf}

        if re.search(r"\b(show\s+(?:me\s+)?failed\s+tasks|what\s+failed|which\s+tasks\s+failed)\b", low):
            wfs = self.list_workflows(limit=5)
            failed_lines: list[str] = []
            for wf in wfs:
                for x in wf.get("tasks", []):
                    if x["status"] == "failed":
                        failed_lines.append(
                            f"- [{wf['id']}] Task {x['order']} ({x['description']}): {x.get('error') or 'Unknown error'}"
                        )
            if not failed_lines:
                return {"handled": True, "reply": "No failed tasks found in recent workflows."}
            return {"handled": True, "reply": "Recent failed tasks:\n" + "\n".join(failed_lines[:12])}

        if re.search(r"\bopen\s+(?:the\s+)?(?:document|file|summary|report)\s+(?:you\s+)?(?:created|saved|made|generated)\s*(?:earlier|before|last)?\b", low):
            for wf in self.list_workflows(limit=10):
                files = wf.get("files_created") or wf.get("context", {}).get("files_created") or []
                if files:
                    path = files[-1]
                    res = await tool_registry.execute("launch_application", {"query": path})
                    return {
                        "handled": True,
                        "reply": (
                            f"Opened `{path}` created in workflow `{wf['id']}`."
                            if res.get("ok", True)
                            else f"Found `{path}` from workflow `{wf['id']}`, but could not open it: {res.get('error')}"
                        ),
                        "workflow": wf,
                    }
            return {"handled": True, "reply": "I couldn't find any documents created in your recent workflows."}

        # 3. Continue / Resume previous workflow
        if re.match(
            r"^(continue(?:\s+where\s+you\s+left\s+off|\s+(?:the\s+)?previous\s+workflow)?|"
            r"resume(?:\s+(?:workflow|tasks?))?|keep\s+going|carry\s+on|pick\s+up\s+where\s+you\s+left\s+off)$",
            low,
        ):
            latest = self.get_active_workflow() or memory_store.get_latest_workflow()
            if not latest:
                return {"handled": True, "reply": "There is no previous workflow to resume."}
            wf = await self.resume_workflow(latest["id"])
            return {"handled": True, "reply": wf.get("summary") or f"Resumed workflow `{wf['id']}`.", "workflow": wf}

        # 4. Live mutation: Skip / negate a task ("Skip the Spotify part", "Don't do Spotify", "Forget the calendar", "Not Spotify")
        m_skip = re.match(
            r"^(?:skip|drop|remove|omit|ignore|forget(?:\s+about)?|never\s*mind|leave\s+out|"
            r"don'?t\s+(?:do|run|open|check|play)|do\s+not\s+(?:do|run|open|check|play)|no\s+need\s+(?:to\s+do|for)|not)\s+"
            r"(?:the\s+)?(.+?)(?:\s+(?:part|step|task))?$",
            t,
            flags=re.IGNORECASE,
        )
        if m_skip:
            target_wf = self.get_active_workflow() or memory_store.get_latest_workflow()
            if target_wf:
                query = m_skip.group(1).strip(" .!?")
                res = await self.mutate_workflow(target_wf["id"], action="skip", target=query)
                if res.get("ok"):
                    return {"handled": True, "reply": res["message"], "workflow": res["workflow"]}

        # 5. Live mutation: Move task order ("Move the last task to the beginning", "Do X first")
        if re.search(r"\bmove\s+(?:the\s+)?last\s+task\s+to\s+(?:the\s+)?(?:beginning|front|start|top)\b", low):
            target_wf = self.get_active_workflow() or memory_store.get_latest_workflow()
            if target_wf:
                res = await self.mutate_workflow(target_wf["id"], action="move_last_to_front")
                if res.get("ok"):
                    return {"handled": True, "reply": res["message"], "workflow": res["workflow"]}

        m_first = re.match(r"^(?:do|move|put)\s+(?:the\s+)?(.+?)\s+(?:task\s+)?(?:first|to\s+the\s+beginning|at\s+the\s+start)$", t, flags=re.IGNORECASE)
        if m_first:
            target_wf = self.get_active_workflow() or memory_store.get_latest_workflow()
            if target_wf:
                res = await self.mutate_workflow(target_wf["id"], action="move_to_front", target=m_first.group(1).strip())
                if res.get("ok"):
                    return {"handled": True, "reply": res["message"], "workflow": res["workflow"]}

        # 6. Live mutation: Add task while running or append to latest workflow
        # Supports "Also ...", "As well as ...", "After that ...", "Oh and ...", "By the way ...", "Plus ...", "In addition ..."
        m_add = re.match(
            r"^(?:also|as\s+well\s+as|after\s+that|afterwards|and\s+also|then\s+also|oh\s+and|by\s+the\s+way|"
            r"in\s+addition|on\s+top\s+of\s+that|along\s+with\s+that|plus|and\s+then)\s*,?\s+(.+)$",
            t,
            flags=re.IGNORECASE,
        )
        if m_add:
            active = self.get_active_workflow()
            new_instr = m_add.group(1).strip()
            if active:
                res = await self.mutate_workflow(active["id"], action="add", instruction=new_instr, force_provider=force_provider)
                return {"handled": True, "reply": res["message"], "workflow": res.get("workflow")}
            latest = memory_store.get_latest_workflow()
            if latest:
                res = await self.mutate_workflow(latest["id"], action="add_and_run", instruction=new_instr, force_provider=force_provider)
                return {"handled": True, "reply": res.get("workflow", {}).get("summary") or res["message"], "workflow": res.get("workflow")}

        # 7. Contextual repeat ("Do the same thing for the other file", "Likewise for Outlook", "Repeat that for Outlook")
        m_repeat_for = re.match(
            r"^(?:now\s+)?(?:do\s+the\s+same(?:\s+thing)?|same\s+thing|repeat(?:\s+(?:that|it|the\s+last\s+task))?|likewise|ditto|again)\s+(?:for|with|on)\s+(?:the\s+)?(.+)$",
            t,
            flags=re.IGNORECASE,
        )
        if m_repeat_for:
            latest = self.get_active_workflow() or memory_store.get_latest_workflow()
            if latest:
                target_ref = m_repeat_for.group(1).strip(" .!?")
                wf = await self._repeat_workflow_for(latest, target_ref, force_provider=force_provider)
                return {"handled": True, "reply": wf.get("summary") or f"Repeated workflow for {target_ref}.", "workflow": wf}

        return None

    async def _repeat_workflow_for(
        self,
        source_wf: dict[str, Any],
        target_ref: str,
        force_provider: Optional[str] = None,
    ) -> dict[str, Any]:
        """Clone relevant tasks from a previous workflow substituting a new file or app target."""
        low_ref = target_ref.lower()
        ctx = copy.deepcopy(source_wf.get("context", {}))
        new_tasks: list[dict[str, Any]] = []

        # Case A: "second document" / "other file" -> pick index 1 from context['last_files']
        if any(k in low_ref for k in ("second", "other", "next")) and any(
            k in low_ref for k in ("file", "document", "doc", "report", "pdf")
        ):
            files = ctx.get("last_files") or []
            chosen = files[1] if len(files) >= 2 else (files[0] if files else "")
            if chosen:
                ctx["last_file"] = chosen
            idx = 1
            for src in source_wf.get("tasks", []):
                if src["tool"] == "search_files":
                    continue
                cloned = copy.deepcopy(src)
                cloned["id"] = f"t{idx}"
                cloned["order"] = idx
                cloned["dependencies"] = [f"t{idx - 1}"] if idx > 1 else []
                cloned["status"] = "pending"
                cloned["result"] = None
                cloned["summary"] = ""
                cloned["error"] = ""
                cloned["skip_reason"] = ""
                cloned["attempts"] = 0
                cloned["verified"] = False
                if chosen:
                    for key in ("file_path", "path"):
                        if key in cloned.get("arguments", {}):
                            cloned["arguments"][key] = chosen
                cloned["description"] = f"{src['description']} ({Path(chosen).name if chosen else target_ref})"
                new_tasks.append(cloned)
                idx += 1
        else:
            # Case B: Target substitution (e.g. "Outlook" replacing "Gmail", or another site/app)
            idx = 1
            for src in source_wf.get("tasks", []):
                cloned = copy.deepcopy(src)
                cloned["id"] = f"t{idx}"
                cloned["order"] = idx
                cloned["dependencies"] = [f"t{idx - 1}"] if idx > 1 and src.get("dependencies") else []
                cloned["status"] = "pending"
                cloned["result"] = None
                cloned["summary"] = ""
                cloned["error"] = ""
                cloned["skip_reason"] = ""
                cloned["attempts"] = 0
                cloned["verified"] = False
                args = cloned.get("arguments", {})
                if "outlook" in low_ref:
                    if args.get("provider") == "gmail":
                        args["provider"] = "outlook"
                    if str(args.get("target", "")).lower() == "gmail":
                        args["target"] = "outlook"
                    if str(args.get("service", "")).lower() == "gmail":
                        cloned["tool"] = "open_website"
                        args = {"target": "outlook", "target_mode": "new_tab"}
                        cloned["arguments"] = args
                    cloned["target_app"] = "Outlook"
                    cloned["description"] = re.sub(r"gmail", "Outlook", src["description"], flags=re.IGNORECASE)
                else:
                    if "target" in args:
                        args["target"] = target_ref
                    cloned["target_app"] = target_ref.title()
                    cloned["description"] = f"{src['description']} → {target_ref}"
                new_tasks.append(cloned)
                idx += 1

        if not new_tasks:
            return await self.run_workflow(f"Repeat previous workflow for {target_ref}", force_provider=force_provider)

        wf_id = str(uuid.uuid4())[:10]
        wf: dict[str, Any] = {
            "id": wf_id,
            "goal": f"Repeat for {target_ref} (from workflow {source_wf['id']})",
            "status": "in_progress",
            "tasks": new_tasks,
            "context": ctx,
            "files_created": [],
            "summary": "",
            "error": "",
            "provider": "orchestrator",
            "model": "contextual-repeat",
            "created_at": _utc_now(),
            "updated_at": _utc_now(),
        }
        return await self._execute_workflow_object(wf)

    # ---- Live Workflow Mutation API ----

    async def mutate_workflow(
        self,
        workflow_id: str,
        action: str,
        target: str = "",
        instruction: str = "",
        force_provider: Optional[str] = None,
    ) -> dict[str, Any]:
        wf = self._workflows.get(workflow_id) or memory_store.get_workflow(workflow_id)
        if not wf:
            return {"ok": False, "error": f"Workflow '{workflow_id}' not found."}
        self._workflows[workflow_id] = wf

        if action == "skip":
            q = target.lower().strip()
            matched = []
            for t in wf["tasks"]:
                if t["status"] not in ("pending", "waiting_for_approval", "waiting_for_information"):
                    continue
                if (
                    q == t["id"].lower()
                    or (q.isdigit() and int(q) == t["order"])
                    or q in t["description"].lower()
                    or q in t.get("target_app", "").lower()
                    or q in t.get("instruction", "").lower()
                ):
                    t["status"] = "skipped"
                    t["skip_reason"] = "Skipped by user request."
                    matched.append(t["description"])
            if not matched:
                return {"ok": False, "error": f"No pending task matched '{target}'."}
            await self._emit_workflow(wf)
            return {"ok": True, "message": f"Skipped: {', '.join(matched)}.", "workflow": wf}

        if action in ("move_last_to_front", "move_to_front"):
            pending = [t for t in wf["tasks"] if t["status"] == "pending"]
            if len(pending) < 2:
                return {"ok": False, "error": "Not enough pending tasks to reorder."}
            if action == "move_last_to_front":
                chosen = pending[-1]
            else:
                q = target.lower().strip()
                chosen = next(
                    (
                        t
                        for t in pending
                        if q in t["description"].lower() or q in t.get("target_app", "").lower() or q == t["id"].lower()
                    ),
                    None,
                )
                if not chosen:
                    return {"ok": False, "error": f"No pending task matched '{target}'."}
            # Reorder pending tasks while keeping completed/in_progress tasks in place
            non_pending = [t for t in wf["tasks"] if t["status"] != "pending"]
            reordered_pending = [chosen] + [t for t in pending if t["id"] != chosen["id"]]
            # Clear dependency on tasks that now come after it so it isn't deadlocked
            later_ids = {t["id"] for t in reordered_pending[1:]}
            chosen["dependencies"] = [d for d in chosen.get("dependencies", []) if d not in later_ids]
            wf["tasks"] = non_pending + reordered_pending
            for idx, t in enumerate(wf["tasks"], start=1):
                t["order"] = idx
            await self._emit_workflow(wf)
            return {"ok": True, "message": f"Moved '{chosen['description']}' to the front of pending tasks.", "workflow": wf}

        if action in ("add", "add_and_run"):
            if not instruction.strip():
                return {"ok": False, "error": "No instruction provided to add."}
            added_subtasks = await self.decompose_request(
                instruction,
                force_provider=force_provider,
                id_offset=len(wf["tasks"]),
            )
            if not added_subtasks:
                return {"ok": False, "error": f"Could not plan task for '{instruction}'."}
            for st in added_subtasks:
                st["order"] = len(wf["tasks"]) + 1
                wf["tasks"].append(st)
            await self._emit_workflow(wf)
            if action == "add_and_run" and wf["status"] not in ("in_progress", "planning"):
                wf = await self.resume_workflow(wf["id"])
            return {
                "ok": True,
                "message": f"Added {len(added_subtasks)} task(s) to workflow `{wf['id']}`: "
                + ", ".join(s["description"] for s in added_subtasks),
                "workflow": wf,
            }

        if action == "retry_failed":
            retried = 0
            for t in wf["tasks"]:
                if t["status"] in ("failed", "skipped"):
                    t["status"] = "pending"
                    t["error"] = ""
                    t["skip_reason"] = ""
                    t["attempts"] = 0
                    retried += 1
            if retried == 0:
                return {"ok": False, "error": "No failed or skipped tasks to retry."}
            wf = await self.resume_workflow(wf["id"])
            return {"ok": True, "message": f"Retried {retried} task(s).", "workflow": wf}

        if action == "resume":
            wf = await self.resume_workflow(wf["id"])
            return {"ok": True, "message": f"Resumed workflow `{wf['id']}`.", "workflow": wf}

        return {"ok": False, "error": f"Unknown mutation action '{action}'."}

    # ---- Multi-Task Decomposition (Deterministic Clause Parser + LLM Hybrid) ----

    def _split_into_clauses(self, text: str) -> list[dict[str, Any]]:
        """Split a natural-language multi-task request into ordered clauses with branch metadata."""
        # Protect quoted strings while splitting
        quotes: list[str] = []

        def _hide_quote(m: re.Match[str]) -> str:
            quotes.append(m.group(0))
            return f"__QUOTE_{len(quotes) - 1}__"

        masked = re.sub(r'"[^"]*"|\'[^\']*\'', _hide_quote, text.strip())

        # Split sentences first (on '.', ';', '\n')
        raw_sentences = [s.strip() for s in re.split(r"(?:[.;]\s+|\n+)", masked) if s.strip(" .!?")]

        clauses: list[dict[str, Any]] = []
        branch_idx = 0

        for sent in raw_sentences:
            s = strip_conversational_fillers(sent.strip(" .!?"))
            independent = False
            m_ind = re.match(
                r"^(?:also|and\s+also|plus|as\s+well\s+as|along\s+with|together\s+with|in\s+addition|"
                r"on\s+top\s+of\s+that|oh\s+and|by\s+the\s+way|meanwhile|separately)\b[,:\s]*(.+)$",
                s,
                flags=re.IGNORECASE,
            )
            if m_ind:
                independent = True
                branch_idx += 1
                s = m_ind.group(1).strip()
            else:
                m_seq = re.match(
                    r"^(?:then|after\s+that|next|finally|once\s+(?:that'?s\s+)?done|afterwards|followed\s+by)\b[,:\s]*(.+)$",
                    s,
                    flags=re.IGNORECASE,
                )
                if m_seq:
                    s = m_seq.group(1).strip()

            sub_parts = self._split_sentence_clauses(s)
            for idx_in_sent, part in enumerate(sub_parts):
                restored = part
                for qi, qv in enumerate(quotes):
                    restored = restored.replace(f"__QUOTE_{qi}__", qv)
                restored = restored.strip(" ,.!?")
                if not restored:
                    continue
                sub_ind = independent and idx_in_sent == 0
                m_sub_ind = re.match(
                    r"^(?:also|plus|as\s+well\s+as|along\s+with|meanwhile|in\s+addition)\b[,:\s]*(.+)$",
                    restored,
                    flags=re.IGNORECASE,
                )
                if m_sub_ind:
                    sub_ind = True
                    branch_idx += 1
                    restored = m_sub_ind.group(1).strip()
                clauses.append(
                    {
                        "text": restored,
                        "branch": branch_idx,
                        "independent_branch_start": sub_ind,
                    }
                )

        return clauses

    @staticmethod
    def _split_sentence_clauses(sentence: str) -> list[str]:
        """Split a single sentence into action clauses supporting 'and', 'then', 'as well as',
        'also', 'plus', 'along with', 'followed by', 'but don't'/'but not', hedges ('maybe'), and synonyms."""
        # 1. Split on explicit sequential/additive/negation-boundary connectors
        seq_chunks = re.split(
            r",?\s+(?:and\s+then|then|after\s+that|afterwards|next|followed\s+by|as\s+well\s+as|along\s+with|plus\s+(?:also\s+)?)\s+",
            sentence,
            flags=re.IGNORECASE,
        )
        # 2. Also split on ", but don't / but not / except / without" so negations become their own clause
        expanded: list[str] = []
        for ch in seq_chunks:
            parts = re.split(
                r",?\s+(?=(?:but\s+(?:don'?t|do\s+not|not|never)|except(?:\s+for)?|without)\b)",
                ch,
                flags=re.IGNORECASE,
            )
            expanded.extend(parts)

        # 3. Split on ", " or " and " when followed by optional hedges ("maybe", "also", "just") + any action verb/synonym
        verb_lookahead = (
            r"(?:,\s*(?:and\s+)?|\s+and\s+)"
            r"(?=(?:(?:also|maybe|perhaps|possibly|just|please|quickly|try\s+to|go\s+ahead\s+and)\s+)*"
            rf"(?:{ACTION_VERB_WORDS})\b)"
        )
        out: list[str] = []
        for chunk in expanded:
            tokens = re.split(verb_lookahead, chunk, flags=re.IGNORECASE)
            for tok in tokens:
                tok = tok.strip(" ,")
                if tok:
                    out.append(tok)
        return out

    def _clause_to_subtask(
        self,
        clause_text: str,
        order: int,
        dependencies: list[str],
        branch: int,
        prev_app: str = "",
        _allow_alt: bool = True,
    ) -> dict[str, Any]:
        """Convert a single atomic natural-language clause into a structured SubTask.

        Supports conversational hedges ('maybe', 'could you', 'please'), verb synonyms
        ('pull up', 'look for', 'sum up', 'put on'), negations ('don't', 'not', 'without'),
        and alternatives ('or', 'otherwise', 'if not').
        """
        raw_t = clause_text.strip(" .!?")

        # 0a. Negation handling: NEVER execute a negated clause ("don't open Spotify", "not Outlook", "but don't send it")
        is_neg, neg_inner = detect_negation(raw_t)
        if is_neg:
            return {
                "id": f"t{order}",
                "order": order,
                "description": f"Excluded: {neg_inner or raw_t}",
                "instruction": raw_t,
                "tool": "remember_fact",
                "arguments": {},
                "fallback_tool": "",
                "fallback_arguments": {},
                "dependencies": [],
                "target_app": _normalize_target_app(neg_inner or raw_t, "", {}),
                "branch": branch,
                "parallel_safe": False,
                "required_inputs": [],
                "expected_outcome": "Skipped per user negation",
                "requires_approval": False,
                "status": "skipped",
                "result": None,
                "summary": "",
                "error": "",
                "skip_reason": f"Excluded by user negation ('{raw_t}').",
                "attempts": 0,
                "verified": True,
                "artifacts": [],
                "started_at": None,
                "completed_at": None,
            }

        # 0b. Alternative/fallback handling ("Open Chrome or Edge", "Check Gmail, otherwise Outlook")
        alt_clause: Optional[str] = None
        if _allow_alt:
            primary_clause, alt_clause = split_alternative_or(strip_conversational_fillers(raw_t))
            if alt_clause:
                raw_t = primary_clause

        t = normalize_verb_synonyms(raw_t)
        low = t.lower()

        tool_name = ""
        args: dict[str, Any] = {}
        fallback_tool = ""
        fallback_args: dict[str, Any] = {}
        requires_approval = False
        expected_outcome = f"Complete: {t}"

        # Wire explicit 'or' / 'otherwise' alternative into explicit_fb_* (takes priority over defaults)
        explicit_fb_tool = ""
        explicit_fb_args: dict[str, Any] = {}
        if alt_clause:
            alt_task = self._clause_to_subtask(
                alt_clause,
                order=order,
                dependencies=[],
                branch=branch,
                prev_app=prev_app,
                _allow_alt=False,
            )
            if alt_task.get("status") != "skipped" and alt_task.get("tool"):
                explicit_fb_tool = alt_task["tool"]
                explicit_fb_args = alt_task.get("arguments", {})

        # 0. Antigravity CLI PowerShell session & confirmation-gated prompting
        if re.search(r"\b(antigravity|agy)\b", low) or (
            prev_app == "Antigravity CLI" and re.search(r"\b(prompt|send|tell|ask)\b", low)
        ):
            m_prompt = re.search(
                r"(?:(?:send|give|pass)\s+(?:a\s+)?prompt\s+(?:to\s+)?(?:antigravity|agy|it)?(?:\s+cli)?\s*(?:to|:|saying)?|"
                r"(?:prompt|tell|ask)\s+(?:antigravity|agy|it)(?:\s+cli)?\s+(?:to|:|saying)?)\s*(.+)$",
                t,
                flags=re.IGNORECASE,
            )
            if m_prompt and m_prompt.group(1).strip():
                tool_name = "send_antigravity_prompt"
                args = {"prompt": m_prompt.group(1).strip(" \"'"), "require_confirmation": True}
                requires_approval = True
                expected_outcome = "Asked confirmation and sent prompt to Antigravity CLI in PowerShell"
            else:
                m_dir = re.search(
                    r"\bin\s+(?:my\s+)?([A-Za-z]:\\[^\s]+|[^\s]+)\s+(?:folder|dir|directory|repo|project)",
                    t,
                    flags=re.IGNORECASE,
                )
                tool_name = "start_antigravity_cli"
                args = {"working_dir": m_dir.group(1).strip() if m_dir else ""}
                expected_outcome = "Started interactive Antigravity CLI session in PowerShell"

        # 0b. UCL Moodle Module Navigator & Weekly Material Downloader
        elif "moodle" in low or (
            prev_app == "UCL Moodle"
            and re.search(r"\b(download|labs?|lectures?|slides?|seminars?|tutorials?|week\s*\d+)\b", low)
        ):
            parsed_m = parse_moodle_instruction(t)
            mod_q = parsed_m["module_query"] or ("{{last_moodle_module}}" if prev_app == "UCL Moodle" else "")
            if parsed_m["download"] or (prev_app == "UCL Moodle" and "download" in low):
                tool_name = "moodle_download_materials"
                args = {
                    "module_query": mod_q,
                    "week": parsed_m["week"],
                    "material_types": parsed_m["material_types"],
                }
                expected_outcome = f"Downloaded {', '.join(parsed_m['material_types'])} from Moodle"
            elif mod_q:
                tool_name = "moodle_open_module"
                args = {
                    "module_query": mod_q,
                    "week": parsed_m["week"],
                    "material_types": parsed_m["material_types"],
                }
                expected_outcome = f"Opened {mod_q} on UCL Moodle"
            else:
                tool_name = "open_website"
                args = {"target": "ucl moodle", "target_mode": "new_tab"}
                expected_outcome = "Opened UCL Moodle in Chrome"

        # 1. Gmail / Outlook / Email reply & drafting (ALWAYS Stop-Before-Send!)
        elif any(w in low for w in ("reply", "respond", "draft", "prepare a reply", "write a reply", "write an email")):
            provider = "outlook" if "outlook" in low or prev_app == "Outlook" else "gmail"
            m_say = re.search(r"(?:saying|that\s+says?)\s+(.+)$", t, flags=re.IGNORECASE)
            body = m_say.group(1).strip(" .\"'") if m_say else "Thank you for your email. Based on the details reviewed, I will follow up shortly."
            m_q = re.search(r"(?:from|about|to)\s+([a-z0-9\s\-_@.]+?)(?:\s+saying|\s+based|$)", t, flags=re.IGNORECASE)
            query = m_q.group(1).strip(" .!?") if m_q else ""
            tool_name = "webmail_prepare_reply"
            args = {"provider": provider, "query": query, "reply_body": body}
            requires_approval = True
            expected_outcome = f"Prepared {provider.title()} reply in composer and stopped before sending"

        # 2. Check / read / search emails
        elif re.search(r"\b(check|find|search|read|identify)\b.*\b(emails?|inbox|messages?|gmail|outlook)\b", low) or (
            prev_app in ("Gmail", "Outlook") and re.search(r"\b(check|read|find|latest|important)\b", low)
        ):
            provider = "outlook" if "outlook" in low or prev_app == "Outlook" else "gmail"
            m_from = re.search(r"(?:from|about)\s+(.+?)$", t, flags=re.IGNORECASE)
            query = m_from.group(1).strip(" .!?") if m_from else ""
            if "read" in low and ("its contents" in low or "content" in low or "it" in low):
                tool_name = "webmail_open_email"
                args = {"provider": provider, "query": query or "{{last_email_query}}"}
                fallback_tool = "search_emails"
                fallback_args = {"query": query, "max_results": 5}
                expected_outcome = "Opened and read email content"
            else:
                tool_name = "search_emails"
                args = {"query": query, "max_results": 8}
                fallback_tool = "webmail_search_emails"
                fallback_args = {"provider": provider, "query": query}
                expected_outcome = f"Retrieved matching emails ({query or 'latest'})"

        # 3. Spotify / YouTube Music / Media playback
        elif re.search(r"\bplay\b.*\bplaylist\b", low):
            m_pl = re.search(r"play\s+(?:my\s+)?(.+?)\s+playlist", t, flags=re.IGNORECASE)
            q = m_pl.group(1).strip() if m_pl else "workout"
            svc = "youtube_music" if "youtube" in low else "spotify"
            tool_name = "media_search_play"
            args = {"query": q, "service": svc, "item_type": "playlist"}
            expected_outcome = f"Started '{q}' playlist on {svc.replace('_', ' ').title()}"
        elif re.search(r"\b(play\s+music|play\s+spotify|resume\s+music|play\s+a\s+song)\b", low):
            tool_name = "media_control"
            args = {"action": "play", "session_id": "spotify" if "spotify" in low else None}
            fallback_tool = "launch_application"
            fallback_args = {"query": "Spotify"}
            expected_outcome = "Started music playback"
        elif re.search(r"\b(pause|stop)\s+(music|spotify|playback)\b", low):
            tool_name = "media_control"
            args = {"action": "pause"}
            expected_outcome = "Paused media playback"
        elif re.search(r"\b(skip|next)\s+(?:this\s+)?(song|track)\b", low):
            tool_name = "media_control"
            args = {"action": "next"}
            expected_outcome = "Skipped to next track"

        # 4. Create & save summary document
        elif re.search(r"\b(create|make|write)\s+(?:a\s+)?summary(?:\s+document)?\b", low) or re.search(
            r"\bsave\s+(?:it|the\s+summary|the\s+document)\s+(?:in|into|to)\b", low
        ):
            m_folder = re.search(r"(?:in|into|to)\s+(?:my\s+)?(.+?)(?:\s+folder)?$", t, flags=re.IGNORECASE)
            folder = m_folder.group(1).strip() if m_folder else ""
            if folder.lower() in ("project", "my project", "the project"):
                folder = "{{project_folder}}"
            tool_name = "write_text_file"
            args = {
                "filename": "jarvis_summary.md",
                "content": "{{last_summary}}",
                "folder": folder,
                "overwrite": False,
            }
            expected_outcome = "Saved summary document to disk"

        # 5. Summarise content / document / previous result
        elif re.search(r"\b(summari[sz]e|extract\s+(?:the\s+)?key\s+(?:figures|points|info|information))\b", low):
            focus = "key figures and main findings" if "figure" in low else ""
            tool_name = "summarise_content"
            args = {"file_path": "{{last_file}}", "text": "{{last_text}}", "focus": focus}
            expected_outcome = "Generated concise summary from upstream content"

        # 6. Open file in specific app ("open it in Word", "open it in VS Code", "open it")
        elif re.match(r"^open\s+(?:it|that\s+file|the\s+(?:file|document|report))(?:\s+in\s+(.+))?$", low):
            m_app = re.search(r"\bin\s+(.+)$", t, flags=re.IGNORECASE)
            app_name = m_app.group(1).strip() if m_app else ""
            if app_name:
                tool_name = "open_file_in_app"
                args = {"file_path": "{{last_file}}", "app_name": app_name}
                fallback_tool = "launch_application"
                fallback_args = {"query": "{{last_file}}"}
                expected_outcome = f"Opened file in {app_name}"
            else:
                tool_name = "launch_application"
                args = {"query": "{{last_file}}"}
                expected_outcome = "Opened file in default application"

        # 7. Download file / document / attachment
        elif re.search(r"\bdownload\b", low):
            if "attachment" in low:
                tool_name = "download_email_attachments"
                args = {"message_id": "{{last_email_id}}"}
                expected_outcome = "Downloaded email attachments"
            elif re.search(r"https?://\S+", t):
                url = re.search(r"https?://\S+", t).group(0)
                tool_name = "download_file"
                args = {"url": url}
                expected_outcome = f"Downloaded file from {url}"
            else:
                tool_name = "browser_download"
                args = {"selector_or_text": re.sub(r"^download\s+(?:the\s+)?", "", t, flags=re.IGNORECASE).strip()}
                fallback_tool = "search_files"
                fallback_args = {"query": re.sub(r"\b(download|the|latest|document|file)\b", "", t, flags=re.IGNORECASE).strip()}
                expected_outcome = "Downloaded requested document"

        # 8. Google Calendar check ("check the relevant date", "open Google Calendar")
        elif "calendar" in low or (prev_app == "Google Calendar" and "date" in low):
            date_m = re.search(r"(?:for|on)\s+(.+)$", t, flags=re.IGNORECASE)
            tool_name = "google_workspace"
            args = {"service": "calendar", "action": "open", "date_hint": date_m.group(1).strip() if date_m else ""}
            expected_outcome = "Opened Google Calendar to check schedule"

        # 9. Google Workspace / Drive search ("find my robotics project" after "open Google Drive")
        elif (
            "google drive" in low
            or (prev_app == "Google Drive" and re.search(r"\b(find|search|locate)\b", low))
        ):
            m_q = re.search(r"(?:find|search(?:\s+for)?|locate)\s+(?:my\s+|the\s+)?(.+)$", t, flags=re.IGNORECASE)
            if m_q and "open" not in low:
                tool_name = "google_workspace"
                args = {"service": "drive", "action": "search", "query": m_q.group(1).strip()}
                fallback_tool = "search_files"
                fallback_args = {"query": m_q.group(1).strip()}
                expected_outcome = f"Searched Google Drive for '{m_q.group(1).strip()}'"
            else:
                tool_name = "google_workspace"
                args = {"service": "drive", "action": "open"}
                expected_outcome = "Opened Google Drive in Chrome"

        # 10. Screenshot
        elif re.search(r"\b(screenshot|capture\s+(?:the\s+)?screen)\b", low):
            tool_name = "take_advanced_screenshot"
            args = {"mode": "fullscreen", "monitor_index": 1}
            expected_outcome = "Captured screenshot"

        # 11. Inspect VS Code / Python project / errors
        elif re.search(r"\b(inspect|check)\b.*\b(python\s+project|project|code|errors?)\b", low) or re.search(
            r"\btell\s+me\s+if\s+there\s+are\s+any\s+errors\b", low
        ):
            tool_name = "analyze_screen"
            args = {"question": t, "target_app": prev_app or "VS Code"}
            fallback_tool = "extract_screen_text"
            fallback_args = {"mode": "errors"}
            expected_outcome = "Inspected active project window for errors"

        # 12. Find / search local files ("find my latest Manta Vision report")
        elif re.match(r"^(?:find|search(?:\s+for)?|locate)\s+(.+)$", t, flags=re.IGNORECASE):
            raw_q = re.sub(r"^(?:find|search(?:\s+for)?|locate)\s+", "", t, flags=re.IGNORECASE).strip()
            cleaned = re.sub(r"\b(my|the|latest|recent|version\s+of|files?|documents?|reports?)\b", "", raw_q, flags=re.IGNORECASE).strip()
            tool_name = "search_files"
            args = {"query": cleaned or raw_q, "max_results": 10}
            expected_outcome = f"Located local files matching '{cleaned or raw_q}'"

        # 13. Open website or application ("Open Chrome", "go to Gmail", "open Spotify", "open VS Code")
        elif re.match(r"^(?:open|launch|start|go\s+to|visit|navigate\s+to)\s+(.+)$", t, flags=re.IGNORECASE):
            raw_target = re.sub(r"^(?:open|launch|start|go\s+to|visit|navigate\s+to)\s+", "", t, flags=re.IGNORECASE).strip()
            cleaned_site = clean_site_target(raw_target)
            if cleaned_site.lower() not in ("chrome", "google chrome", "edge", "microsoft edge") and (
                is_known_website(cleaned_site) or low.startswith(("go to ", "visit ", "navigate to "))
            ):
                tool_name = "open_website"
                args = {"target": cleaned_site, "target_mode": "new_tab"}
                fallback_tool = "browser_navigate"
                fallback_args = {"url": cleaned_site}
                expected_outcome = f"Opened {cleaned_site} in existing Chrome session"
            else:
                tool_name = "launch_application"
                args = {"query": raw_target}
                expected_outcome = f"Launched {raw_target}"

        # 14. Click / scroll / zoom / window management
        elif re.match(r"^(?:click|press|right[- ]?click|double[- ]?click)\s+(.+)$", t, flags=re.IGNORECASE):
            target = re.sub(r"^(?:click|press|right[- ]?click|double[- ]?click)\s+(?:on\s+)?(?:the\s+)?", "", t, flags=re.IGNORECASE).strip()
            tool_name = "universal_interact_element"
            args = {"target": target, "action": "click"}
            fallback_tool = "click_text_on_screen"
            fallback_args = {"text": target}
            expected_outcome = f"Clicked '{target}'"
        elif re.match(r"^scroll\s+(down|up|left|right)", low):
            d = re.match(r"^scroll\s+(down|up|left|right)", low).group(1)
            tool_name = "universal_scroll"
            args = {"direction": d, "amount": "medium"}
            expected_outcome = f"Scrolled {d}"
        elif re.match(r"^(?:extract|read|copy)\b.*\btext\b", low):
            tool_name = "extract_screen_text"
            args = {"mode": "auto", "copy_to_clipboard": "copy" in low}
            fallback_tool = "ocr_screen"
            fallback_args = {"monitor_index": 1}
            expected_outcome = "Extracted visible text"

        # 15. General fallback -> screen analysis or memory recall
        else:
            tool_name = "summarise_content" if dependencies else "analyze_screen"
            args = (
                {"text": "{{last_text}}", "focus": t}
                if dependencies
                else {"question": t}
            )
            expected_outcome = f"Processed: {t}"

        if explicit_fb_tool:
            fallback_tool = explicit_fb_tool
            fallback_args = explicit_fb_args

        target_app = _normalize_target_app(t, tool_name, args)
        return {
            "id": f"t{order}",
            "order": order,
            "description": t[0].upper() + t[1:] if t else tool_name,
            "instruction": t,
            "tool": tool_name,
            "arguments": args,
            "fallback_tool": fallback_tool,
            "fallback_arguments": fallback_args,
            "dependencies": list(dependencies),
            "target_app": target_app,
            "branch": branch,
            "parallel_safe": tool_name in PARALLEL_SAFE_TOOLS and not dependencies,
            "required_inputs": [f"result of {d}" for d in dependencies],
            "expected_outcome": expected_outcome,
            "requires_approval": requires_approval,
            "status": "pending",
            "result": None,
            "summary": "",
            "error": "",
            "skip_reason": "",
            "attempts": 0,
            "verified": False,
            "artifacts": [],
            "started_at": None,
            "completed_at": None,
        }

    def _deterministic_decompose(self, goal: str, id_offset: int = 0) -> list[dict[str, Any]]:
        """Build a complete, ordered, dependency-aware task list with zero LLM required."""
        clauses = self._split_into_clauses(goal)
        if not clauses:
            clauses = [{"text": goal.strip(), "branch": 0, "independent_branch_start": False}]

        subtasks: list[dict[str, Any]] = []
        last_task_in_branch: dict[int, str] = {}
        last_app_in_branch: dict[int, str] = {}

        for idx, cl in enumerate(clauses, start=1):
            order = id_offset + idx
            br = cl["branch"]
            deps: list[str] = []
            if not cl["independent_branch_start"] and br in last_task_in_branch:
                deps = [last_task_in_branch[br]]
            elif not cl["independent_branch_start"] and subtasks and br == 0:
                deps = [subtasks[-1]["id"]]

            st = self._clause_to_subtask(
                cl["text"],
                order=order,
                dependencies=deps,
                branch=br,
                prev_app=last_app_in_branch.get(br, ""),
            )
            subtasks.append(st)
            last_task_in_branch[br] = st["id"]
            last_app_in_branch[br] = st["target_app"]

        return subtasks

    async def decompose_request(
        self,
        goal: str,
        force_provider: Optional[str] = None,
        id_offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Decompose a complex user request into a complete DAG of SubTasks.

        Combines LLM structured planning (when available) with deterministic clause
        decomposition and coverage verification so NO requested task is ever dropped.
        """
        det_tasks = self._deterministic_decompose(goal, id_offset=id_offset)

        # Attempt LLM structured DAG planning when an AI provider is available
        llm_tasks: list[dict[str, Any]] = []
        try:
            tools_compact = [
                {"name": t["name"], "description": t["description"][:110], "parameters": list((t.get("parameters") or {}).keys())}
                for t in tool_registry.list_tools()
            ]
            sys_prompt = (
                "You are the JARVIS Multi-Task Workflow Orchestrator. Decompose the user's request into a complete, "
                "chronological JSON task plan. Output ONLY valid JSON:\n"
                '{"tasks": [{"id": "t1", "order": 1, "description": "...", "tool": "tool_name", "arguments": {}, '
                '"dependencies": [], "target_app": "Chrome", "expected_outcome": "...", "parallel_safe": false, '
                '"fallback_tool": "", "fallback_arguments": {}, "requires_approval": false}]}\n'
                "STRICT RULES:\n"
                "1. IDENTIFY EVERY SINGLE TASK in the user's message. NEVER omit or merge away any requested task.\n"
                "2. Preserve exact chronological order for sequential tasks ('then', 'after that', dependent chains).\n"
                "3. Set 'dependencies' accurately (e.g. ['t1']). Leave 'dependencies': [] for independent tasks ('Also ...').\n"
                "4. Use template variables like '{{last_file}}', '{{last_text}}', '{{last_summary}}', '{{t1.path}}' when a task uses upstream output.\n"
                "5. For ANY outgoing email/reply, ALWAYS use 'webmail_prepare_reply' or 'webmail_prepare_compose' with requires_approval=true (NEVER send automatically).\n"
                "6. Use ONLY tool names from the provided list.\n"
                f"Tools:\n{json.dumps(tools_compact)}"
            )
            resp = await model_router.chat(
                [
                    ChatMessage(role="system", content=sys_prompt),
                    ChatMessage(role="user", content=f"User request: {goal}"),
                ],
                force_provider=force_provider,
                temperature=0.1,
                json_mode=True,
            )
            llm_tasks = self._parse_llm_workflow_json(resp.content, id_offset=id_offset)
        except Exception:
            llm_tasks = []

        if not llm_tasks:
            return det_tasks

        # Coverage check: if deterministic decomposer found more distinct branches/clauses than LLM
        # (e.g., LLM forgot a trailing "Also open Spotify..."), append any uncovered deterministic tasks.
        if len(det_tasks) > len(llm_tasks):
            llm_text_blob = " ".join(
                f"{t['description']} {t['tool']} {t.get('target_app', '')} {json.dumps(t.get('arguments', {}))}"
                for t in llm_tasks
            ).lower()
            for dt in det_tasks:
                app_kw = dt.get("target_app", "").lower()
                tool_kw = dt["tool"].lower()
                # Check if this deterministic task's core intent is already covered by LLM plan
                key_words = [
                    w for w in re.findall(r"[a-z0-9]+", dt["instruction"].lower())
                    if len(w) >= 4 and w not in ("open", "then", "also", "find", "check", "latest", "this", "that")
                ]
                covered = (
                    (app_kw and app_kw not in ("windows desktop", "file system", "jarvis ai") and app_kw in llm_text_blob)
                    or (tool_kw in llm_text_blob and any(kw in llm_text_blob for kw in key_words[:2]))
                )
                if not covered:
                    cloned = copy.deepcopy(dt)
                    cloned["order"] = id_offset + len(llm_tasks) + 1
                    cloned["id"] = f"t{cloned['order']}"
                    cloned["dependencies"] = []
                    llm_tasks.append(cloned)

        return llm_tasks

    def _parse_llm_workflow_json(self, raw_text: str, id_offset: int = 0) -> list[dict[str, Any]]:
        if not raw_text:
            return []
        try:
            cleaned = re.sub(r"^```(?:json)?|```$", "", raw_text.strip(), flags=re.MULTILINE).strip()
            data = json.loads(cleaned)
            items = data.get("tasks", data.get("steps", [])) if isinstance(data, dict) else data
            if not isinstance(items, list):
                return []
            valid: list[dict[str, Any]] = []
            id_remap: dict[str, str] = {}
            for idx, item in enumerate(items, start=1):
                if not isinstance(item, dict):
                    continue
                tname = str(item.get("tool") or "").strip()
                if not tname or not tool_registry.get(tname):
                    continue
                new_id = f"t{id_offset + idx}"
                old_id = str(item.get("id") or new_id)
                id_remap[old_id] = new_id
                args = item.get("arguments") if isinstance(item.get("arguments"), dict) else {}
                fb_tool = str(item.get("fallback_tool") or "").strip()
                if fb_tool and not tool_registry.get(fb_tool):
                    fb_tool = ""
                fb_args = item.get("fallback_arguments") if isinstance(item.get("fallback_arguments"), dict) else {}
                raw_deps = item.get("dependencies") if isinstance(item.get("dependencies"), list) else []
                deps = [id_remap.get(str(d), str(d)) for d in raw_deps if str(d) in id_remap]
                desc = str(item.get("description") or tname)
                valid.append(
                    {
                        "id": new_id,
                        "order": id_offset + idx,
                        "description": desc,
                        "instruction": str(item.get("instruction") or desc),
                        "tool": tname,
                        "arguments": args,
                        "fallback_tool": fb_tool,
                        "fallback_arguments": fb_args,
                        "dependencies": deps,
                        "target_app": str(item.get("target_app") or _normalize_target_app(desc, tname, args)),
                        "branch": 0 if deps else idx,
                        "parallel_safe": bool(item.get("parallel_safe")) and tname in PARALLEL_SAFE_TOOLS and not deps,
                        "required_inputs": item.get("required_inputs") if isinstance(item.get("required_inputs"), list) else [],
                        "expected_outcome": str(item.get("expected_outcome") or f"Complete: {desc}"),
                        "requires_approval": bool(item.get("requires_approval")) or tname in (
                            "webmail_prepare_reply",
                            "webmail_prepare_compose",
                            "delete_file",
                        ),
                        "status": "pending",
                        "result": None,
                        "summary": "",
                        "error": "",
                        "skip_reason": "",
                        "attempts": 0,
                        "verified": False,
                        "artifacts": [],
                        "started_at": None,
                        "completed_at": None,
                    }
                )
            return valid
        except Exception:
            return []

    # ---- Workflow Execution Engine ----

    async def run_workflow(
        self,
        goal: str,
        force_provider: Optional[str] = None,
    ) -> dict[str, Any]:
        """Create and execute a full multi-task workflow from natural language."""
        wf_id = str(uuid.uuid4())[:10]
        wf: dict[str, Any] = {
            "id": wf_id,
            "goal": goal,
            "status": "planning",
            "tasks": [],
            "context": {
                "last_file": "",
                "last_files": [],
                "last_url": "",
                "last_app": "",
                "last_email": None,
                "last_email_id": "",
                "last_email_query": "",
                "last_text": "",
                "last_summary": "",
                "project_folder": "",
                "files_created": [],
                "results_by_task": {},
            },
            "files_created": [],
            "summary": "",
            "error": "",
            "provider": "orchestrator",
            "model": "multi-task-dag",
            "created_at": _utc_now(),
            "updated_at": _utc_now(),
        }
        # Seed queued Dynamic Island files into context if present
        queued = file_drop_queue.get_paths()
        if queued:
            wf["context"]["last_files"] = list(queued)
            wf["context"]["last_file"] = queued[0]

        self._workflows[wf_id] = wf
        self._active_workflow_id = wf_id
        await self._emit_state("executing", {"task_id": wf_id, "goal": goal})
        await self._emit_workflow(wf)

        subtasks = await self.decompose_request(goal, force_provider=force_provider)
        wf["tasks"] = subtasks
        if not subtasks:
            wf["status"] = "failed"
            wf["error"] = "Could not decompose request into executable tasks."
            await self._emit_workflow(wf)
            await self._emit_state("idle", {})
            return wf

        wf["status"] = "in_progress"
        await self._emit_workflow(wf)
        return await self._execute_workflow_object(wf)

    async def resume_workflow(self, workflow_id: str) -> dict[str, Any]:
        """Resume a paused, interrupted, or partially completed workflow without re-running completed tasks."""
        wf = self._workflows.get(workflow_id) or memory_store.get_workflow(workflow_id)
        if not wf:
            return {"id": workflow_id, "status": "failed", "error": "Workflow not found."}
        wf["status"] = "in_progress"
        for t in wf.get("tasks", []):
            if t["status"] in ("in_progress", "waiting_for_approval"):
                t["status"] = "pending"
        self._workflows[workflow_id] = wf
        self._active_workflow_id = workflow_id
        await self._emit_state("executing", {"task_id": workflow_id, "goal": wf["goal"]})
        await self._emit_workflow(wf)
        return await self._execute_workflow_object(wf)

    async def _execute_workflow_object(self, wf: dict[str, Any]) -> dict[str, Any]:
        wf_id = wf["id"]
        cancel_ev = asyncio.Event()
        self._cancel_flags[wf_id] = cancel_ev
        self._workflows[wf_id] = wf
        self._active_workflow_id = wf_id

        try:
            while True:
                if cancel_ev.is_set():
                    wf["status"] = "cancelled"
                    for t in wf["tasks"]:
                        if t["status"] in ("pending", "in_progress"):
                            t["status"] = "skipped"
                            t["skip_reason"] = "Workflow cancelled by user."
                    wf["summary"] = self._build_workflow_report(wf)
                    await self._emit_workflow(wf)
                    return wf

                task_by_id = {t["id"]: t for t in wf["tasks"]}
                pending_tasks = sorted(
                    [t for t in wf["tasks"] if t["status"] == "pending"],
                    key=lambda x: x["order"],
                )
                if not pending_tasks:
                    break

                # Cascade skip for tasks whose dependencies failed or were skipped
                progressed = False
                for t in list(pending_tasks):
                    bad_deps = [
                        d for d in t.get("dependencies", [])
                        if d in task_by_id and task_by_id[d]["status"] in ("failed", "skipped")
                    ]
                    if bad_deps:
                        dep_names = ", ".join(
                            f"{d} ({task_by_id[d]['status']})" for d in bad_deps
                        )
                        t["status"] = "skipped"
                        t["skip_reason"] = f"Prerequisite task(s) did not complete: {dep_names}."
                        progressed = True

                if progressed:
                    await self._emit_workflow(wf)
                    continue

                # Find tasks whose dependencies are all completed
                ready: list[dict[str, Any]] = []
                for t in pending_tasks:
                    deps = t.get("dependencies", [])
                    if all(
                        d not in task_by_id or task_by_id[d]["status"] == "completed"
                        for d in deps
                    ):
                        ready.append(t)

                if not ready:
                    # Remaining pending tasks are blocked on waiting_for_approval / waiting_for_information
                    break

                # Decide sequential vs parallel batch:
                # Only parallelise ready tasks that are explicitly parallel_safe and independent
                parallel_batch = [t for t in ready if t.get("parallel_safe") and not t.get("dependencies")]
                if len(parallel_batch) >= 2 and ready[0] in parallel_batch:
                    batch = parallel_batch[:3]
                    await asyncio.gather(*(self._run_single_subtask(wf, st, cancel_ev) for st in batch))
                else:
                    # Strictly chronological single-task execution
                    await self._run_single_subtask(wf, ready[0], cancel_ev)

            # Final status classification
            statuses = [t["status"] for t in wf["tasks"]]
            if cancel_ev.is_set():
                wf["status"] = "cancelled"
            elif "waiting_for_approval" in statuses:
                wf["status"] = "waiting_for_approval"
            elif "failed" in statuses:
                wf["status"] = "completed_with_errors" if "completed" in statuses else "failed"
            else:
                wf["status"] = "completed"

            wf["summary"] = self._build_workflow_report(wf)
            await self._emit_workflow(wf)
            return wf

        except Exception as exc:
            wf["status"] = "failed"
            wf["error"] = str(exc)
            wf["summary"] = self._build_workflow_report(wf)
            await self._emit_workflow(wf)
            return wf
        finally:
            self._cancel_flags.pop(wf_id, None)
            if self._active_workflow_id == wf_id and wf["status"] not in ("in_progress", "waiting_for_approval"):
                self._active_workflow_id = None
            await self._emit_state("idle", {})

    async def _run_single_subtask(
        self,
        wf: dict[str, Any],
        st: dict[str, Any],
        cancel_ev: asyncio.Event,
    ) -> None:
        if cancel_ev.is_set():
            return

        st["status"] = "in_progress"
        st["started_at"] = _utc_now()
        await self._emit_state(
            "executing",
            {
                "task_id": wf["id"],
                "goal": f"Task {st['order']}/{len(wf['tasks'])} — {st['description']}",
                "tool": st["tool"],
            },
        )
        await self._emit_workflow(wf)

        resolved_args = self._resolve_arguments(st, wf["context"])
        st["resolved_arguments"] = resolved_args

        res, used_tool, attempts = await self._execute_with_recovery(st, resolved_args, cancel_ev)
        st["attempts"] = attempts
        st["result"] = res
        st["completed_at"] = _utc_now()

        # Check Stop-Before-Send / Approval Checkpoint (pauses ONLY this subtask, never unrelated tasks!)
        if isinstance(res, dict) and res.get("awaiting_user_approval"):
            st["status"] = "waiting_for_approval"
            st["summary"] = res.get("message") or res.get("error") or "Waiting for your approval."
            self._update_context(wf, st, res)
            await self._emit_workflow(wf)
            return

        verified, summary_note, err_note = self._verify_task_result(used_tool, res)
        st["verified"] = verified
        if verified:
            st["status"] = "completed"
            st["summary"] = summary_note
            st["error"] = ""
            self._update_context(wf, st, res)
        else:
            st["status"] = "failed"
            st["error"] = err_note or "Verification failed."
            st["summary"] = ""

        await self._emit_workflow(wf)

    async def _execute_with_recovery(
        self,
        st: dict[str, Any],
        resolved_args: dict[str, Any],
        cancel_ev: asyncio.Event,
    ) -> tuple[dict[str, Any], str, int]:
        """Execute primary tool with 1 retry, then automatic fallback tool if primary fails."""
        tool_name = st["tool"]
        attempts = 0
        last_res: dict[str, Any] = {}

        # Primary tool: up to 2 attempts
        for _ in range(2):
            if cancel_ev.is_set():
                return {"ok": False, "error": "Cancelled by user."}, tool_name, attempts
            attempts += 1
            last_res = await tool_registry.execute(tool_name, resolved_args)
            if isinstance(last_res, dict) and (last_res.get("ok", True) or last_res.get("awaiting_user_approval")):
                return last_res, tool_name, attempts
            await asyncio.sleep(0.25)

        # Fallback strategy 1: explicit fallback_tool on subtask
        fb_tool = st.get("fallback_tool") or ""
        fb_args = st.get("fallback_arguments") or {}
        if fb_tool and tool_registry.get(fb_tool):
            attempts += 1
            fb_res = await tool_registry.execute(fb_tool, fb_args)
            if isinstance(fb_res, dict) and (fb_res.get("ok", True) or fb_res.get("awaiting_user_approval")):
                fb_res["_recovered_via"] = fb_tool
                return fb_res, fb_tool, attempts

        # Fallback strategy 2: built-in alternative method map
        if tool_name in TOOL_FALLBACK_MAP:
            alt_name, arg_mapper = TOOL_FALLBACK_MAP[tool_name]
            if tool_registry.get(alt_name):
                attempts += 1
                alt_args = arg_mapper(resolved_args)
                alt_res = await tool_registry.execute(alt_name, alt_args)
                if isinstance(alt_res, dict) and (alt_res.get("ok", True) or alt_res.get("awaiting_user_approval")):
                    alt_res["_recovered_via"] = alt_name
                    return alt_res, alt_name, attempts

        return last_res, tool_name, attempts

    # ---- Context Injection & Reference Resolution ----

    def _resolve_arguments(self, st: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
        """Substitute {{...}} context templates and inject upstream outputs into tool arguments."""
        raw_args = copy.deepcopy(st.get("arguments", {}))
        resolved: dict[str, Any] = {}

        def _sub_value(val: Any) -> Any:
            if not isinstance(val, str):
                return val
            out = val
            # Replace {{last_*}} placeholders
            replacements = {
                "{{last_file}}": str(ctx.get("last_file") or ""),
                "{{last_text}}": str(ctx.get("last_text") or ""),
                "{{last_summary}}": str(ctx.get("last_summary") or ctx.get("last_text") or ""),
                "{{last_url}}": str(ctx.get("last_url") or ""),
                "{{last_app}}": str(ctx.get("last_app") or ""),
                "{{last_email_id}}": str(ctx.get("last_email_id") or ""),
                "{{last_email_query}}": str(ctx.get("last_email_query") or ""),
                "{{project_folder}}": str(ctx.get("project_folder") or ""),
                "{{last_moodle_module}}": str(ctx.get("last_moodle_module") or ""),
            }
            for k, v in replacements.items():
                if k in out:
                    out = out.replace(k, v)

            # Replace {{tN.field}} references
            def _ref_match(m: re.Match[str]) -> str:
                tid, field = m.group(1), m.group(2)
                prev = ctx.get("results_by_task", {}).get(tid)
                if isinstance(prev, dict) and field in prev:
                    return str(prev[field])
                return ""

            out = re.sub(r"\{\{(t\d+)\.([a-zA-Z0-9_]+)\}\}", _ref_match, out)
            return out

        for k, v in raw_args.items():
            if isinstance(v, list):
                resolved[k] = [_sub_value(item) for item in v]
            else:
                resolved[k] = _sub_value(v)

        # Smart auto-fill for dependent tasks when arguments are still empty
        tname = st["tool"]
        if tname == "summarise_content":
            if not resolved.get("text") and not resolved.get("file_path"):
                if ctx.get("last_file"):
                    resolved["file_path"] = ctx["last_file"]
                elif ctx.get("last_text"):
                    resolved["text"] = ctx["last_text"]
        elif tname == "write_text_file":
            if not resolved.get("content"):
                resolved["content"] = ctx.get("last_summary") or ctx.get("last_text") or f"Summary for task: {st['description']}"
            if resolved.get("filename") == "jarvis_summary.md" and ctx.get("last_file"):
                stem = Path(ctx["last_file"]).stem
                resolved["filename"] = f"{stem}_summary.md"
        elif tname == "open_file_in_app" and not resolved.get("file_path") and ctx.get("last_file"):
            resolved["file_path"] = ctx["last_file"]

        return resolved

    def _update_context(self, wf: dict[str, Any], st: dict[str, Any], res: Any) -> None:
        """Record real tool outputs into shared workflow context for downstream steps."""
        ctx = wf["context"]
        ctx["results_by_task"][st["id"]] = res
        if st.get("target_app"):
            ctx["last_app"] = st["target_app"]

        if not isinstance(res, dict):
            return

        # Files discovered or created (from search_files or any tool returning file results)
        if isinstance(res.get("results"), list):
            paths = [r["path"] for r in res["results"] if isinstance(r, dict) and r.get("path") and not r.get("is_dir")]
            dirs = [r["path"] for r in res["results"] if isinstance(r, dict) and r.get("path") and r.get("is_dir")]
            if paths:
                ctx["last_files"] = paths
                ctx["last_file"] = paths[0]
                ctx["project_folder"] = str(Path(paths[0]).parent)
            elif dirs:
                ctx["project_folder"] = dirs[0]

        for path_key in ("saved_path", "path", "file_path", "output_path"):
            p = res.get(path_key)
            if isinstance(p, str) and p:
                ctx["last_file"] = p
                if st["tool"] in ("write_text_file", "download_file", "take_advanced_screenshot", "screenshot_full_page"):
                    if p not in ctx["files_created"]:
                        ctx["files_created"].append(p)
                    if p not in wf["files_created"]:
                        wf["files_created"].append(p)
                    if p not in st["artifacts"]:
                        st["artifacts"].append(p)

        # Moodle module context for chained steps ("Open Moodle for Robotics and download week 4 labs")
        if isinstance(res.get("module_name"), str) and res["module_name"]:
            ctx["last_moodle_module"] = res["module_name"]
        if isinstance(res.get("downloaded_files"), list):
            for df in res["downloaded_files"]:
                dp = df.get("path") if isinstance(df, dict) else None
                if isinstance(dp, str) and dp:
                    if dp not in ctx["files_created"]:
                        ctx["files_created"].append(dp)
                    if dp not in wf["files_created"]:
                        wf["files_created"].append(dp)
                    if dp not in st["artifacts"]:
                        st["artifacts"].append(dp)

        # URLs
        if isinstance(res.get("url"), str) and res["url"]:
            ctx["last_url"] = res["url"]

        # Text & summaries
        if isinstance(res.get("summary"), str) and res["summary"]:
            ctx["last_summary"] = res["summary"]
            ctx["last_text"] = res["summary"]
        elif isinstance(res.get("text"), str) and res["text"]:
            ctx["last_text"] = res["text"][:16000]
        elif isinstance(res.get("answer"), str) and res["answer"]:
            ctx["last_text"] = res["answer"][:16000]
        elif isinstance(res.get("messages"), list) and res["messages"]:
            ctx["last_email"] = res["messages"][0]
            ctx["last_email_id"] = str(res["messages"][0].get("id") or "")
            snippets = [
                f"From: {m.get('from', '')} | Subject: {m.get('subject', '')} | {m.get('snippet', '')}"
                for m in res["messages"][:5]
                if isinstance(m, dict)
            ]
            ctx["last_text"] = "\n".join(snippets)

    # ---- Result Verification ----

    @staticmethod
    def _verify_task_result(tool_name: str, res: Any) -> tuple[bool, str, str]:
        """Verify actual tool output before claiming success."""
        if not isinstance(res, dict):
            return True, "Completed.", ""
        if res.get("ok") is False:
            return False, "", str(res.get("error") or f"Tool `{tool_name}` returned failure.")

        recovered = f" (recovered via `{res['_recovered_via']}`)" if res.get("_recovered_via") else ""

        if tool_name == "write_text_file":
            p = res.get("path") or res.get("saved_path") or ""
            if not p or not Path(p).exists():
                return False, "", f"Verification failed: file was not created at '{p}'."
            return True, f"Created `{Path(p).name}` ({res.get('bytes_written', 0)} bytes){recovered}.", ""

        if tool_name == "search_files":
            cnt = int(res.get("count", len(res.get("results", []))))
            if cnt == 0:
                return False, "", "No matching files found."
            first = res["results"][0].get("name", "") if res.get("results") else ""
            return True, f"Found {cnt} file(s); top match `{first}`{recovered}.", ""

        if tool_name == "summarise_content":
            summ = str(res.get("summary") or "").strip()
            if not summ:
                return False, "", "Summary output was empty."
            return True, f"Summary generated ({len(summ)} chars via {res.get('provider', 'local')}){recovered}.", ""

        if tool_name in ("open_website", "google_workspace"):
            label = res.get("label") or res.get("title") or res.get("service") or res.get("url") or "website"
            return True, f"Opened {label}{recovered}.", ""

        if tool_name == "launch_application":
            return True, f"Launched {res.get('launched') or 'application'}{recovered}.", ""

        if tool_name in ("media_search_play", "media_control"):
            return True, f"Media action completed ({res.get('action') or res.get('query') or 'ok'}){recovered}.", ""

        if tool_name in ("search_emails", "webmail_search_emails"):
            cnt = len(res.get("messages", res.get("results", [])))
            return True, f"Checked emails ({cnt} message(s) returned){recovered}.", ""

        return True, f"Verified `{tool_name}` completed{recovered}.", ""

    # ---- Final Structured Report ----

    @staticmethod
    def _build_workflow_report(wf: dict[str, Any]) -> str:
        tasks = wf.get("tasks", [])
        done = [t for t in tasks if t["status"] == "completed"]
        failed = [t for t in tasks if t["status"] == "failed"]
        waiting = [t for t in tasks if t["status"] == "waiting_for_approval"]
        skipped = [t for t in tasks if t["status"] == "skipped"]
        pending = [t for t in tasks if t["status"] == "pending"]

        lines: list[str] = [
            f"**Workflow Report** (`{wf['id']}`) — {len(done)}/{len(tasks)} completed"
            + (f", {len(waiting)} awaiting approval" if waiting else "")
            + (f", {len(failed)} failed" if failed else "")
            + (f", {len(skipped)} skipped" if skipped else "")
            + ":"
        ]
        if done:
            lines.append("\n**Completed:**")
            for t in done:
                note = f" — {t['summary']}" if t.get("summary") else ""
                lines.append(f"- Task {t['order']}: {t['description']}{note}")
        if waiting:
            lines.append("\n**Awaiting Your Approval:**")
            for t in waiting:
                lines.append(f"- Task {t['order']}: {t['description']} — {t.get('summary') or 'Stopped before irreversible action.'}")
        if failed:
            lines.append("\n**Failed:**")
            for t in failed:
                lines.append(f"- Task {t['order']}: {t['description']} — {t.get('error') or 'Unknown error'}")
        if skipped:
            lines.append("\n**Skipped:**")
            for t in skipped:
                lines.append(f"- Task {t['order']}: {t['description']} — {t.get('skip_reason') or 'Skipped.'}")
        if wf.get("files_created"):
            lines.append("\n**Files Created / Modified:**")
            for fp in wf["files_created"]:
                lines.append(f"- `{fp}`")
        if wf.get("context", {}).get("last_summary"):
            lines.append("\n**Key Result / Summary:**")
            lines.append(wf["context"]["last_summary"][:900])
        if pending:
            lines.append(f"\n**Remaining:** {len(pending)} task(s) paused — say *'Continue where you left off'* to resume.")

        return "\n".join(lines)


orchestrator = MultiTaskOrchestrator()
