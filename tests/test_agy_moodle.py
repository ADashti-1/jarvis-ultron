"""Tests for Antigravity CLI PowerShell session controller & UCL Moodle weekly downloader."""
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.agent.orchestrator import MultiTaskOrchestrator
from backend.agent.planner import jarvis_agent
from backend.computer.agy_session import AntigravityCLISessionManager, find_agy_binary
from backend.computer.moodle import (
    extract_week_number,
    matches_material_type,
    normalize_material_types,
    parse_moodle_instruction,
    score_module_match,
)
from backend.security.permissions import permission_manager
from backend.tools.builtin_tools import register_builtin_tools
from backend.tools.registry import tool_registry


@pytest.fixture(autouse=True)
def _ensure_tools():
    register_builtin_tools()


def test_agy_binary_discovery_and_tool_registration():
    assert tool_registry.get("start_antigravity_cli") is not None
    assert tool_registry.get("send_antigravity_prompt") is not None
    assert tool_registry.get("moodle_list_modules") is not None
    assert tool_registry.get("moodle_open_module") is not None
    assert tool_registry.get("moodle_download_materials") is not None

    # On this laptop, agy.exe is installed under %LOCALAPPDATA%\agy\bin\agy.exe
    agy_bin = find_agy_binary()
    assert agy_bin is not None
    assert agy_bin.lower().endswith("agy.exe")


def test_agy_prompt_confirmation_gate_blocks_when_rejected():
    """Verify send_prompt requests confirmation and NEVER sends when rejected by user."""
    mgr = AntigravityCLISessionManager()
    called_type = []
    mgr._type_and_submit_to_hwnd = lambda hwnd, prompt: called_type.append((hwnd, prompt)) or True  # type: ignore

    async def _run():
        task = asyncio.create_task(
            mgr.send_prompt("refactor the PID controller", require_confirmation=True)
        )
        # Wait briefly for confirmation request to appear in permission_manager
        for _ in range(20):
            pending = permission_manager.list_pending()
            if pending:
                permission_manager.resolve_confirmation(pending[-1]["id"], approved=False)
                break
            await asyncio.sleep(0.05)
        return await task

    res = asyncio.run(_run())
    assert res["ok"] is False
    assert res.get("rejected") is True
    assert called_type == []


def test_agy_and_moodle_natural_language_routing():
    # Direct single-command Antigravity CLI routing (with conversational hedges!)
    m1 = jarvis_agent._match_direct_intent("Hey Jarvis, maybe start an Antigravity CLI session in PowerShell")
    assert m1 is not None and m1[0] == "start_antigravity_cli"

    m2 = jarvis_agent._match_direct_intent("Could you please prompt Antigravity to fix the unit tests?")
    assert m2 is not None and m2[0] == "send_antigravity_prompt"
    assert m2[1]["prompt"] == "fix the unit tests"
    assert m2[1]["require_confirmation"] is True

    # Multi-task Antigravity CLI chain: start session AND send prompt
    orch = MultiTaskOrchestrator()
    tasks = orch._deterministic_decompose(
        "Start an Antigravity CLI session in PowerShell and tell it to build a robotics script"
    )
    assert len(tasks) == 2
    assert tasks[0]["tool"] == "start_antigravity_cli"
    assert tasks[1]["tool"] == "send_antigravity_prompt"
    assert tasks[1]["requires_approval"] is True
    assert "robotics script" in tasks[1]["arguments"]["prompt"].lower()

    # Multi-task Moodle chain: open module AND download week 4 labs AND summarise them
    moodle_tasks = orch._deterministic_decompose(
        "Open my Moodle for Robotics, download week 4 labs, and summarise them"
    )
    assert len(moodle_tasks) == 3
    assert moodle_tasks[0]["tool"] == "moodle_open_module"
    assert "robotics" in moodle_tasks[0]["arguments"]["module_query"].lower()
    assert moodle_tasks[1]["tool"] == "moodle_download_materials"
    assert moodle_tasks[1]["arguments"]["week"] == 4
    assert "labs" in moodle_tasks[1]["arguments"]["material_types"]
    assert moodle_tasks[2]["tool"] == "summarise_content"


def test_moodle_parsing_scoring_and_material_filters():
    # Week extraction (digits + words)
    assert extract_week_number("download week 4 labs") == 4
    assert extract_week_number("Topic 11 seminar slides") == 11
    assert extract_week_number("week three lectures") == 3
    assert extract_week_number("open moodle for robotics") is None

    # Natural-language Moodle parser
    p1 = parse_moodle_instruction("Open my Moodle for COMP0016 and download week 5 labs and seminar files")
    assert "comp0016" in p1["module_query"].lower()
    assert p1["week"] == 5
    assert set(p1["material_types"]) == {"labs", "seminars"}
    assert p1["download"] is True

    p2 = parse_moodle_instruction("Download week 2 lecture slides from my Fluid Mechanics Moodle module")
    assert "fluid mechanics" in p2["module_query"].lower()
    assert p2["week"] == 2
    assert p2["material_types"] == ["lectures"]
    assert p2["download"] is True

    # Module fuzzy & code scoring
    s_code = score_module_match("COMP0016", "COMP0016: Systems Engineering (2025/26)")
    s_name = score_module_match("Robotics", "MECH0045 Autonomous Robotics Systems")
    s_miss = score_module_match("Robotics", "HIST0012 Medieval Europe")
    assert s_code >= 85.0
    assert s_name >= 70.0
    assert s_miss == 0.0

    # Material type filtering
    assert matches_material_type("Week 4 Lab Sheet.pdf", "/mod/resource/view.php?id=10", ["labs"]) is True
    assert matches_material_type("Week 4 Lecture Slides.pptx", "/mod/resource/view.php?id=11", ["labs"]) is False
    assert matches_material_type("Week 4 Lecture Slides.pptx", "/mod/resource/view.php?id=11", ["lectures"]) is True
    assert matches_material_type("Seminar 4 Problem Sheet.pdf", "/mod/resource/view.php?id=12", ["seminars"]) is True
    assert normalize_material_types(["lab", "tutorial", "slides"]) == ["labs", "seminars", "lectures"]
