"""Tests for Intel NPU consistency, thread safety, caching, prompt bounding, and recovery."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from backend.hardware.openvino_engine import openvino_engine
from backend.memory.store import memory_store
from backend.models.base import ChatMessage
from backend.models.openvino_provider import NPU_MAX_PROMPT_CHARS, OpenVINOProvider


def test_concurrent_npu_benchmark_is_thread_safe_and_consistent():
    """Run 5 concurrent NPU benchmarks to verify RLock + probe caching + CACHE_DIR."""
    if not openvino_engine.has_npu():
        return  # Skip gracefully on non-NPU hosts

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(lambda _: openvino_engine.run_synthetic_benchmark("NPU"), range(5)))

    assert len(results) == 5
    for res in results:
        assert res["supported"] is True
        assert res["actual_device"].upper().startswith("NPU")
        assert res["fallback_used"] is False
        assert res["latency_ms"] is not None

    assert openvino_engine.cache_dir.exists()


def test_preferred_device_persists_in_memory_store():
    prev = openvino_engine.preferred_device
    try:
        chosen = openvino_engine.set_preferred_device("NPU")
        assert chosen == "NPU"
        assert memory_store.get_setting("openvino_preferred_device") == "NPU"
    finally:
        openvino_engine.set_preferred_device(prev)


def test_openvino_provider_bounds_long_prompts_for_npu():
    """Long chat histories must be trimmed to stay within NPU static MAX_PROMPT_LEN."""
    msgs = [ChatMessage(role="system", content="You are JARVIS.")]
    for i in range(40):
        msgs.append(ChatMessage(role="user", content=f"Turn {i}: " + ("x" * 250)))
        msgs.append(ChatMessage(role="assistant", content=f"Reply {i}: " + ("y" * 250)))
    msgs.append(ChatMessage(role="user", content="FINAL_USER_QUESTION"))

    bounded = OpenVINOProvider._build_bounded_prompt(msgs, is_npu=True)
    assert len(bounded) <= NPU_MAX_PROMPT_CHARS + 64
    assert "You are JARVIS." in bounded
    assert "FINAL_USER_QUESTION" in bounded
    assert bounded.endswith("ASSISTANT:")


def test_openvino_provider_evicts_broken_npu_pipeline_and_recovers(tmp_path: Path):
    """If an NPU pipeline fails mid-generate, it is evicted and recovered on retry."""
    model_dir = tmp_path / "dummy_ir"
    model_dir.mkdir()
    (model_dir / "openvino_model.xml").write_text("<net/>", encoding="utf-8")

    prov = OpenVINOProvider(models_dir=tmp_path)

    class _FailingPipe:
        def generate(self, *_args: Any, **_kwargs: Any) -> str:
            raise RuntimeError("ZE_RESULT_ERROR_DEVICE_LOST")

    class _HealthyPipe:
        def generate(self, *_args: Any, **_kwargs: Any) -> str:
            return "Recovered NPU response"

    prov._pipelines[(str(model_dir), "NPU")] = _FailingPipe()

    def _mock_load(m_dir: Path):
        key = (str(m_dir), "NPU")
        if key not in prov._pipelines:
            prov._pipelines[key] = _HealthyPipe()
        return prov._pipelines[key], "NPU"

    prov._load_pipeline = _mock_load  # type: ignore
    resp = asyncio.run(prov.chat([ChatMessage(role="user", content="Hello")]))
    assert resp.content == "Recovered NPU response"
    assert resp.device == "OpenVINO:NPU"
    assert prov.last_error == ""
