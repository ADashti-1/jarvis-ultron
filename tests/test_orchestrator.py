"""Comprehensive tests for JARVIS Multi-Task Orchestration, Sequential Execution & Task Memory."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from backend.agent.orchestrator import MultiTaskOrchestrator
from backend.memory.store import MemoryStore, memory_store
from backend.security.permissions import PermissionCategory
from backend.tools.builtin_tools import register_builtin_tools
from backend.tools.registry import ToolSpec, tool_registry


@pytest.fixture(autouse=True)
def _ensure_tools():
    register_builtin_tools()


def test_multi_task_detection_vs_single_task():
    orch = MultiTaskOrchestrator()
    # Single-task commands must NOT be misclassified as multi-task
    assert orch.is_multi_task_request("Open Chrome") is False
    assert orch.is_multi_task_request("Skip this song") is False
    assert orch.is_multi_task_request("Open three tabs: GitHub, UCL Moodle and Gmail") is False

    # Multi-task commands MUST be detected
    assert orch.is_multi_task_request(
        "Open Chrome, go to Gmail and check my latest emails. "
        "Then open Google Drive, find my robotics project, download the latest document, open it in Word and summarise it. "
        "Also open Spotify and play my workout playlist."
    ) is True
    assert orch.is_multi_task_request(
        "Find my latest Manta Vision report, open it, extract the key figures, create a summary document and save it in my project folder."
    ) is True
    assert orch.is_multi_task_request(
        "Open my Gmail and check important emails. Also open VS Code, inspect my Python project and tell me if there are any errors. Then open Spotify and play music."
    ) is True


def test_deterministic_decomposition_captures_every_task_and_branch():
    orch = MultiTaskOrchestrator()
    goal = (
        "Open Chrome, go to Gmail and check my latest emails. "
        "Then open Google Drive, find my robotics project, download the latest document, open it in Word and summarise it. "
        "Also open Spotify and play my workout playlist."
    )
    tasks = orch._deterministic_decompose(goal)
    # Must capture all 10 distinct tasks, never stopping after the first!
    assert len(tasks) >= 9
    tools = [t["tool"] for t in tasks]
    assert "launch_application" in tools
    assert "open_website" in tools
    assert "google_workspace" in tools
    assert "summarise_content" in tools
    assert "media_search_play" in tools

    # Chronological order preserved
    assert [t["order"] for t in tasks] == list(range(1, len(tasks) + 1))

    # The "Also open Spotify..." branch must be independent (no dependency on Gmail/Drive branch!)
    spotify_open = next(t for t in tasks if "spotify" in t["description"].lower())
    assert spotify_open["dependencies"] == []


def test_sequential_context_propagation_and_file_creation(tmp_path: Path):
    """End-to-end test: find file -> summarise -> save summary document in project folder."""
    report = tmp_path / "manta_vision_report_2026.txt"
    report.write_text(
        "Manta Vision Optical Link Report.\n"
        "Achieved 12.5 Mbps underwater throughput at 18.4 meters range with 450nm blue LED.\n"
        "Bit error rate measured at 1.2e-5 with 82% power efficiency.",
        encoding="utf-8",
    )

    # Register isolated test tools for deterministic verification
    executed_order: list[str] = []

    def fake_find(query: str = "", **_kw: Any) -> dict[str, Any]:
        executed_order.append("find")
        return {
            "ok": True,
            "count": 1,
            "results": [{"name": report.name, "path": str(report), "is_dir": False}],
        }

    tool_registry.register(
        ToolSpec(
            name="test_find_report",
            description="Test finder",
            category=PermissionCategory.READ_ONLY,
            parameters={"query": "str"},
            handler=fake_find,
        )
    )

    orch = MultiTaskOrchestrator()
    wf: dict[str, Any] = {
        "id": "wf_ctx_01",
        "goal": "Find report, summarise key figures, save summary",
        "status": "in_progress",
        "tasks": [
            {
                "id": "t1",
                "order": 1,
                "description": "Find Manta Vision report",
                "instruction": "Find Manta Vision report",
                "tool": "test_find_report",
                "arguments": {"query": "manta_vision"},
                "fallback_tool": "",
                "fallback_arguments": {},
                "dependencies": [],
                "target_app": "File System",
                "branch": 0,
                "parallel_safe": False,
                "required_inputs": [],
                "expected_outcome": "Found report",
                "requires_approval": False,
                "status": "pending",
                "result": None,
                "summary": "",
                "error": "",
                "skip_reason": "",
                "attempts": 0,
                "verified": False,
                "artifacts": [],
            },
            {
                "id": "t2",
                "order": 2,
                "description": "Extract key figures and summarise",
                "instruction": "Extract key figures",
                "tool": "summarise_content",
                "arguments": {"file_path": "{{last_file}}", "focus": "key figures"},
                "fallback_tool": "",
                "fallback_arguments": {},
                "dependencies": ["t1"],
                "target_app": "JARVIS AI",
                "branch": 0,
                "parallel_safe": False,
                "required_inputs": ["t1"],
                "expected_outcome": "Summary generated",
                "requires_approval": False,
                "status": "pending",
                "result": None,
                "summary": "",
                "error": "",
                "skip_reason": "",
                "attempts": 0,
                "verified": False,
                "artifacts": [],
            },
            {
                "id": "t3",
                "order": 3,
                "description": "Create and save summary document",
                "instruction": "Save summary document",
                "tool": "write_text_file",
                "arguments": {
                    "filename": "manta_summary.md",
                    "content": "{{last_summary}}",
                    "folder": str(tmp_path),
                    "overwrite": True,
                },
                "fallback_tool": "",
                "fallback_arguments": {},
                "dependencies": ["t2"],
                "target_app": "File System",
                "branch": 0,
                "parallel_safe": False,
                "required_inputs": ["t2"],
                "expected_outcome": "Summary saved",
                "requires_approval": False,
                "status": "pending",
                "result": None,
                "summary": "",
                "error": "",
                "skip_reason": "",
                "attempts": 0,
                "verified": False,
                "artifacts": [],
            },
        ],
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
        "provider": "test",
        "model": "test",
        "created_at": "2026-12-14T00:00:00Z",
        "updated_at": "2026-12-14T00:00:00Z",
    }

    # Override search_files-style context capture by seeding via results key
    res = asyncio.run(orch._execute_workflow_object(wf))
    assert res["status"] == "completed"
    assert all(t["status"] == "completed" and t["verified"] for t in res["tasks"])

    saved_file = tmp_path / "manta_summary.md"
    assert saved_file.exists()
    content = saved_file.read_text(encoding="utf-8")
    assert "12.5" in content or "Manta" in content
    assert str(saved_file) in res["files_created"]


def test_failure_recovery_fallback_and_independent_branch_continuation():
    """Verify: (1) fallback tool recovers failed primary, (2) unrecoverable failure skips only dependents while unrelated tasks still finish."""
    calls: list[str] = []

    def always_fail(**_kw: Any) -> dict[str, Any]:
        calls.append("fail_primary")
        return {"ok": False, "error": "Primary method unavailable"}

    def recover_alt(**_kw: Any) -> dict[str, Any]:
        calls.append("recover_alt")
        return {"ok": True, "summary": "Recovered via alternative method"}

    def unrelated_ok(**_kw: Any) -> dict[str, Any]:
        calls.append("unrelated_ok")
        return {"ok": True, "summary": "Independent task completed"}

    tool_registry.register(ToolSpec(name="test_fail_primary", description="fail", category=PermissionCategory.READ_ONLY, parameters={}, handler=always_fail))
    tool_registry.register(ToolSpec(name="test_recover_alt", description="alt", category=PermissionCategory.READ_ONLY, parameters={}, handler=recover_alt))
    tool_registry.register(ToolSpec(name="test_unrelated_ok", description="ok", category=PermissionCategory.READ_ONLY, parameters={}, handler=unrelated_ok))

    orch = MultiTaskOrchestrator()
    wf: dict[str, Any] = {
        "id": "wf_rec_01",
        "goal": "Test recovery and isolation",
        "status": "in_progress",
        "tasks": [
            {
                "id": "t1", "order": 1, "description": "Recoverable task", "instruction": "t1",
                "tool": "test_fail_primary", "arguments": {},
                "fallback_tool": "test_recover_alt", "fallback_arguments": {},
                "dependencies": [], "target_app": "Test", "branch": 0, "parallel_safe": False,
                "required_inputs": [], "expected_outcome": "ok", "requires_approval": False,
                "status": "pending", "result": None, "summary": "", "error": "", "skip_reason": "",
                "attempts": 0, "verified": False, "artifacts": [],
            },
            {
                "id": "t2", "order": 2, "description": "Hard-failing task", "instruction": "t2",
                "tool": "test_fail_primary", "arguments": {},
                "fallback_tool": "", "fallback_arguments": {},
                "dependencies": [], "target_app": "Test", "branch": 1, "parallel_safe": False,
                "required_inputs": [], "expected_outcome": "ok", "requires_approval": False,
                "status": "pending", "result": None, "summary": "", "error": "", "skip_reason": "",
                "attempts": 0, "verified": False, "artifacts": [],
            },
            {
                "id": "t3", "order": 3, "description": "Dependent on hard-failing task", "instruction": "t3",
                "tool": "test_unrelated_ok", "arguments": {},
                "fallback_tool": "", "fallback_arguments": {},
                "dependencies": ["t2"], "target_app": "Test", "branch": 1, "parallel_safe": False,
                "required_inputs": ["t2"], "expected_outcome": "ok", "requires_approval": False,
                "status": "pending", "result": None, "summary": "", "error": "", "skip_reason": "",
                "attempts": 0, "verified": False, "artifacts": [],
            },
            {
                "id": "t4", "order": 4, "description": "Unrelated independent task", "instruction": "t4",
                "tool": "test_unrelated_ok", "arguments": {},
                "fallback_tool": "", "fallback_arguments": {},
                "dependencies": [], "target_app": "Spotify", "branch": 2, "parallel_safe": False,
                "required_inputs": [], "expected_outcome": "ok", "requires_approval": False,
                "status": "pending", "result": None, "summary": "", "error": "", "skip_reason": "",
                "attempts": 0, "verified": False, "artifacts": [],
            },
        ],
        "context": {"results_by_task": {}, "files_created": []},
        "files_created": [], "summary": "", "error": "", "provider": "test", "model": "test",
        "created_at": "2026-12-14T00:00:00Z", "updated_at": "2026-12-14T00:00:00Z",
    }

    res = asyncio.run(orch._execute_workflow_object(wf))
    by_id = {t["id"]: t for t in res["tasks"]}
    assert by_id["t1"]["status"] == "completed"
    assert by_id["t2"]["status"] == "failed"
    assert by_id["t3"]["status"] == "skipped"
    assert "t2" in by_id["t3"]["skip_reason"]
    assert by_id["t4"]["status"] == "completed"
    assert res["status"] == "completed_with_errors"


def test_non_blocking_approval_checkpoint_allows_unrelated_tasks():
    """Approval-required task (e.g. email send) pauses ONLY itself while unrelated safe tasks finish."""
    def needs_approval(**_kw: Any) -> dict[str, Any]:
        return {"ok": True, "awaiting_user_approval": True, "message": "Draft ready. Approve to send?"}

    def safe_task(**_kw: Any) -> dict[str, Any]:
        return {"ok": True, "summary": "Safe task finished"}

    tool_registry.register(ToolSpec(name="test_needs_approval", description="ap", category=PermissionCategory.READ_ONLY, parameters={}, handler=needs_approval))
    tool_registry.register(ToolSpec(name="test_safe_task", description="sf", category=PermissionCategory.READ_ONLY, parameters={}, handler=safe_task))

    orch = MultiTaskOrchestrator()
    wf: dict[str, Any] = {
        "id": "wf_app_01",
        "goal": "Prepare email reply and play Spotify",
        "status": "in_progress",
        "tasks": [
            {
                "id": "t1", "order": 1, "description": "Prepare Gmail reply", "instruction": "reply",
                "tool": "test_needs_approval", "arguments": {}, "fallback_tool": "", "fallback_arguments": {},
                "dependencies": [], "target_app": "Gmail", "branch": 0, "parallel_safe": False,
                "required_inputs": [], "expected_outcome": "draft", "requires_approval": True,
                "status": "pending", "result": None, "summary": "", "error": "", "skip_reason": "",
                "attempts": 0, "verified": False, "artifacts": [],
            },
            {
                "id": "t2", "order": 2, "description": "Play Spotify workout playlist", "instruction": "spotify",
                "tool": "test_safe_task", "arguments": {}, "fallback_tool": "", "fallback_arguments": {},
                "dependencies": [], "target_app": "Spotify", "branch": 1, "parallel_safe": False,
                "required_inputs": [], "expected_outcome": "music", "requires_approval": False,
                "status": "pending", "result": None, "summary": "", "error": "", "skip_reason": "",
                "attempts": 0, "verified": False, "artifacts": [],
            },
        ],
        "context": {"results_by_task": {}, "files_created": []},
        "files_created": [], "summary": "", "error": "", "provider": "test", "model": "test",
        "created_at": "2026-12-14T00:00:00Z", "updated_at": "2026-12-14T00:00:00Z",
    }

    res = asyncio.run(orch._execute_workflow_object(wf))
    by_id = {t["id"]: t for t in res["tasks"]}
    assert by_id["t1"]["status"] == "waiting_for_approval"
    assert by_id["t2"]["status"] == "completed"
    assert res["status"] == "waiting_for_approval"


def test_live_mutations_skip_reorder_and_history_persistence():
    """Verify skip, move_last_to_front, and SQLite workflow persistence."""
    orch = MultiTaskOrchestrator()
    wf: dict[str, Any] = {
        "id": "wf_mut_01",
        "goal": "Open Gmail, check Drive, play Spotify",
        "status": "in_progress",
        "tasks": [
            {
                "id": "t1", "order": 1, "description": "Open Gmail", "instruction": "Open Gmail",
                "tool": "open_website", "arguments": {"target": "gmail"}, "fallback_tool": "", "fallback_arguments": {},
                "dependencies": [], "target_app": "Gmail", "branch": 0, "parallel_safe": False,
                "required_inputs": [], "expected_outcome": "", "requires_approval": False,
                "status": "pending", "result": None, "summary": "", "error": "", "skip_reason": "",
                "attempts": 0, "verified": False, "artifacts": [],
            },
            {
                "id": "t2", "order": 2, "description": "Check Google Drive", "instruction": "Check Google Drive",
                "tool": "google_workspace", "arguments": {"service": "drive"}, "fallback_tool": "", "fallback_arguments": {},
                "dependencies": [], "target_app": "Google Drive", "branch": 1, "parallel_safe": False,
                "required_inputs": [], "expected_outcome": "", "requires_approval": False,
                "status": "pending", "result": None, "summary": "", "error": "", "skip_reason": "",
                "attempts": 0, "verified": False, "artifacts": [],
            },
            {
                "id": "t3", "order": 3, "description": "Play Spotify workout playlist", "instruction": "Play Spotify",
                "tool": "media_search_play", "arguments": {"query": "workout"}, "fallback_tool": "", "fallback_arguments": {},
                "dependencies": [], "target_app": "Spotify", "branch": 2, "parallel_safe": True,
                "required_inputs": [], "expected_outcome": "", "requires_approval": False,
                "status": "pending", "result": None, "summary": "", "error": "", "skip_reason": "",
                "attempts": 0, "verified": False, "artifacts": [],
            },
        ],
        "context": {"results_by_task": {}, "files_created": []},
        "files_created": [], "summary": "", "error": "", "provider": "test", "model": "test",
        "created_at": "2026-12-14T00:00:00Z", "updated_at": "2026-12-14T00:00:00Z",
    }
    orch._workflows[wf["id"]] = wf
    orch._active_workflow_id = wf["id"]

    # Move last task (Spotify) to the beginning
    r1 = asyncio.run(orch.try_handle_followup("Move the last task to the beginning"))
    assert r1 and r1["handled"]
    assert wf["tasks"][0]["id"] == "t3"
    assert wf["tasks"][0]["order"] == 1

    # Skip the Spotify part
    r2 = asyncio.run(orch.try_handle_followup("Skip the Spotify part"))
    assert r2 and r2["handled"]
    assert wf["tasks"][0]["status"] == "skipped"
    assert "user" in wf["tasks"][0]["skip_reason"].lower()

    # Persisted in SQLite
    loaded = memory_store.get_workflow("wf_mut_01")
    assert loaded is not None
    assert loaded["tasks"][0]["status"] == "skipped"


def test_nlu_hedges_synonyms_negations_and_or_alternatives():
    """Verify 'as well as', 'also', 'and', 'or', 'not', 'maybe', and verb synonyms."""
    from backend.agent.nlu import (
        detect_negation,
        normalize_verb_synonyms,
        split_alternative_or,
        strip_conversational_fillers,
    )
    from backend.agent.planner import jarvis_agent

    # 1. Hedges / softeners stripped while preserving quoted content
    assert strip_conversational_fillers("Hey Jarvis, maybe could you please just open Chrome?") == "open Chrome?"
    assert "maybe Friday" in strip_conversational_fillers('Please reply saying "maybe Friday works"')

    # 2. Synonyms -> canonical commands in direct intent matcher
    assert normalize_verb_synonyms("Hey Jarvis, maybe pull up Chrome please") == "open Chrome"
    assert normalize_verb_synonyms("could you look for my tentacle files") == "find my tentacle files"
    assert normalize_verb_synonyms("just put on my workout playlist") == "play my workout playlist"
    assert normalize_verb_synonyms("take a snap of my screen") == "take a screenshot of my screen"

    m_open = jarvis_agent._match_direct_intent("Hey Jarvis, maybe could you please pull up Chrome?")
    assert m_open is not None and m_open[0] == "launch_application"

    m_play = jarvis_agent._match_direct_intent("Can you maybe put on my workout playlist?")
    assert m_play is not None and m_play[0] == "media_search_play"

    # 3. Negations must NEVER trigger direct execution
    assert detect_negation("don't open Chrome") == (True, "open Chrome")
    assert detect_negation("not Spotify") == (True, "Spotify")
    assert jarvis_agent._match_direct_intent("don't open Chrome") is None
    assert jarvis_agent._match_direct_intent("please do not close VS Code") is None

    # 4. 'or' / 'otherwise' alternatives wire fallback_tool + fallback_arguments
    prim, alt = split_alternative_or("Open Chrome or Edge")
    assert prim == "Open Chrome" and alt.lower() == "open edge"

    orch = MultiTaskOrchestrator()
    assert orch.is_multi_task_request("Maybe open Chrome or Edge") is True
    alt_tasks = orch._deterministic_decompose("Open Chrome or Edge")
    assert len(alt_tasks) == 1
    assert alt_tasks[0]["tool"] == "launch_application"
    assert alt_tasks[0]["arguments"]["query"].lower() == "chrome"
    assert alt_tasks[0]["fallback_tool"] == "launch_application"
    assert alt_tasks[0]["fallback_arguments"]["query"].lower() == "edge"

    # 5. Multi-task with 'as well as', 'maybe', synonyms, and 'but don't' negation
    complex_cmd = (
        "Hey Jarvis, maybe pull up Gmail and check my emails, "
        "as well as put on my workout playlist, but don't open Outlook."
    )
    assert orch.is_multi_task_request(complex_cmd) is True
    tasks = orch._deterministic_decompose(complex_cmd)
    assert len(tasks) >= 4
    # Last clause ("but don't open Outlook") must be marked skipped, never pending!
    outlook_task = next(t for t in tasks if "outlook" in t["description"].lower())
    assert outlook_task["status"] == "skipped"
    assert "negation" in outlook_task["skip_reason"].lower()

    # 6. Conversational follow-ups ("forget Spotify", "as well as open my calendar")
    wf = {
        "id": "wf_nlu_01",
        "goal": "Open Gmail and play Spotify",
        "status": "in_progress",
        "tasks": [
            {
                "id": "t1", "order": 1, "description": "Open Gmail", "instruction": "Open Gmail",
                "tool": "open_website", "arguments": {"target": "gmail"}, "fallback_tool": "", "fallback_arguments": {},
                "dependencies": [], "target_app": "Gmail", "branch": 0, "parallel_safe": False,
                "required_inputs": [], "expected_outcome": "", "requires_approval": False,
                "status": "pending", "result": None, "summary": "", "error": "", "skip_reason": "",
                "attempts": 0, "verified": False, "artifacts": [],
            },
            {
                "id": "t2", "order": 2, "description": "Play Spotify", "instruction": "Play Spotify",
                "tool": "media_control", "arguments": {"action": "play"}, "fallback_tool": "", "fallback_arguments": {},
                "dependencies": [], "target_app": "Spotify", "branch": 1, "parallel_safe": True,
                "required_inputs": [], "expected_outcome": "", "requires_approval": False,
                "status": "pending", "result": None, "summary": "", "error": "", "skip_reason": "",
                "attempts": 0, "verified": False, "artifacts": [],
            },
        ],
        "context": {"results_by_task": {}, "files_created": []},
        "files_created": [], "summary": "", "error": "", "provider": "test", "model": "test",
        "created_at": "2026-12-14T00:00:00Z", "updated_at": "2026-12-14T00:00:00Z",
    }
    orch._workflows[wf["id"]] = wf
    orch._active_workflow_id = wf["id"]

    r_neg = asyncio.run(orch.try_handle_followup("actually maybe don't do the Spotify part"))
    assert r_neg and r_neg["handled"]
    assert wf["tasks"][1]["status"] == "skipped"

    r_add = asyncio.run(orch.try_handle_followup("as well as maybe pull up my calendar"))
    assert r_add and r_add["handled"]
    assert len(wf["tasks"]) == 3
    assert "calendar" in wf["tasks"][2]["target_app"].lower()
