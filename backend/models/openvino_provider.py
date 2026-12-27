"""OpenVINO GenAI / OpenVINO IR local LLM provider for Intel NPU / Arc GPU / CPU."""
from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path
from typing import Any, Optional

from backend.config import settings
from backend.hardware.openvino_engine import openvino_engine
from backend.models.base import ChatMessage, LLMProvider, LLMResponse

try:
    import openvino_genai as ov_genai
    OV_GENAI_AVAILABLE = True
except Exception:
    ov_genai = None  # type: ignore
    OV_GENAI_AVAILABLE = False

# Intel NPU static-shape limits: keep prompt safely within MAX_PROMPT_LEN to prevent intermittent failures on long chats
NPU_MAX_PROMPT_LEN = 1536
NPU_MIN_RESPONSE_LEN = 256
NPU_MAX_PROMPT_CHARS = 4200


class OpenVINOProvider(LLMProvider):
    """Runs OpenVINO-exported quantised LLMs locally on Intel NPU, Arc GPU, or CPU.

    Requires `openvino-genai` and an exported OpenVINO IR model directory under `models/openvino/<model_name>`.
    Always reports the actual OpenVINO device used (never fakes NPU acceleration).
    """

    name = "openvino"

    def __init__(self, models_dir: Optional[str | Path] = None) -> None:
        self.models_dir = Path(models_dir or settings.openvino_models_dir)
        self._pipelines: dict[tuple[str, str], Any] = {}
        self._infer_lock = threading.Lock()
        self.last_error: str = ""

    def _discover_model_dirs(self) -> list[Path]:
        if not self.models_dir.exists():
            return []
        found: list[Path] = []
        for child in self.models_dir.iterdir():
            if child.is_dir() and (child / "openvino_model.xml").exists():
                found.append(child)
        return found

    async def is_available(self) -> bool:
        return OV_GENAI_AVAILABLE and len(self._discover_model_dirs()) > 0

    async def list_models(self) -> list[str]:
        return [d.name for d in self._discover_model_dirs()]

    def get_diagnostics(self) -> dict[str, Any]:
        return {
            "openvino_genai_installed": OV_GENAI_AVAILABLE,
            "models_dir": str(self.models_dir),
            "models": [d.name for d in self._discover_model_dirs()],
            "loaded_pipelines": [f"{Path(p).name}@{dev}" for (p, dev) in self._pipelines.keys()],
            "last_error": self.last_error,
        }

    def _load_pipeline(self, model_dir: Path) -> tuple[Any, str]:
        order = openvino_engine.resolve_execution_order()
        last_err: Optional[Exception] = None
        for dev in order:
            cache_key = (str(model_dir), dev)
            if cache_key in self._pipelines:
                return self._pipelines[cache_key], dev

            is_npu = dev.upper().startswith("NPU")
            if is_npu:
                # Intel NPU requires explicit static prompt/response bounds + blob cache for consistent compilation
                try:
                    pipe = ov_genai.LLMPipeline(
                        str(model_dir),
                        dev,
                        CACHE_DIR=str(openvino_engine.cache_dir),
                        MAX_PROMPT_LEN=NPU_MAX_PROMPT_LEN,
                        MIN_RESPONSE_LEN=NPU_MIN_RESPONSE_LEN,
                    )
                    self._pipelines[cache_key] = pipe
                    openvino_engine.last_inference_device = dev
                    self.last_error = ""
                    return pipe, dev
                except Exception as exc:
                    last_err = exc

            try:
                pipe = ov_genai.LLMPipeline(str(model_dir), dev)
                self._pipelines[cache_key] = pipe
                openvino_engine.last_inference_device = dev
                self.last_error = ""
                return pipe, dev
            except Exception as exc:
                last_err = exc
                self.last_error = f"{dev}: {exc}"
                continue

        raise RuntimeError(f"Failed to load OpenVINO GenAI model '{model_dir.name}' on {order}: {last_err}")

    @staticmethod
    def _build_bounded_prompt(messages: list[ChatMessage], is_npu: bool) -> str:
        """Format chat messages into a prompt, bounding history length on NPU to stay within MAX_PROMPT_LEN."""
        if not messages:
            return "ASSISTANT:"

        if not is_npu:
            parts = [f"{m.role.upper()}: {m.content}" for m in messages]
            parts.append("ASSISTANT:")
            return "\n".join(parts)

        sys_msgs = [m for m in messages if m.role == "system"]
        non_sys = [m for m in messages if m.role != "system"]

        sys_text = ""
        if sys_msgs:
            sys_text = f"SYSTEM: {sys_msgs[0].content[:900]}"

        latest_text = f"{non_sys[-1].role.upper()}: {non_sys[-1].content[:1800]}" if non_sys else ""
        budget = NPU_MAX_PROMPT_CHARS - len(sys_text) - len(latest_text) - 48

        middle_lines: list[str] = []
        for m in reversed(non_sys[:-1]):
            line = f"{m.role.upper()}: {m.content[:700]}"
            if budget - len(line) - 1 < 0:
                break
            middle_lines.append(line)
            budget -= len(line) + 1
        middle_lines.reverse()

        parts: list[str] = []
        if sys_text:
            parts.append(sys_text)
        parts.extend(middle_lines)
        if latest_text:
            parts.append(latest_text)
        parts.append("ASSISTANT:")
        return "\n".join(parts)

    async def chat(
        self,
        messages: list[ChatMessage],
        model: Optional[str] = None,
        temperature: float = 0.4,
        max_tokens: int = 512,
        json_mode: bool = False,
    ) -> LLMResponse:
        if not OV_GENAI_AVAILABLE:
            raise RuntimeError("openvino-genai is not installed.")
        dirs = self._discover_model_dirs()
        if not dirs:
            raise RuntimeError(f"No OpenVINO IR models found in {self.models_dir}")
        chosen = next((d for d in dirs if d.name == model), dirs[0])

        def _run() -> tuple[str, str, float]:
            with self._infer_lock:
                pipe, actual_dev = self._load_pipeline(chosen)
                is_npu = actual_dev.upper().startswith("NPU")
                prompt = self._build_bounded_prompt(messages, is_npu=is_npu)

                config = ov_genai.GenerationConfig()
                config.max_new_tokens = min(max_tokens, NPU_MIN_RESPONSE_LEN) if is_npu else max_tokens
                config.temperature = temperature
                config.do_sample = temperature > 0

                try:
                    t0 = time.perf_counter()
                    text = str(pipe.generate(prompt, config)).strip()
                    ms = (time.perf_counter() - t0) * 1000.0
                except Exception as exc:
                    # Evict broken pipeline, recover NPU Core if needed, and retry once
                    self.last_error = f"{actual_dev} generate failed: {exc}"
                    self._pipelines.pop((str(chosen), actual_dev), None)
                    if is_npu:
                        openvino_engine.recover_npu_core()
                    pipe, actual_dev = self._load_pipeline(chosen)
                    is_npu = actual_dev.upper().startswith("NPU")
                    prompt = self._build_bounded_prompt(messages, is_npu=is_npu)
                    t0 = time.perf_counter()
                    text = str(pipe.generate(prompt, config)).strip()
                    ms = (time.perf_counter() - t0) * 1000.0

                self.last_error = ""
                openvino_engine.last_inference_device = actual_dev
                openvino_engine.last_inference_latency_ms = round(ms, 2)
                return text, actual_dev, ms

        text, actual_dev, ms = await asyncio.to_thread(_run)
        return LLMResponse(
            content=text,
            provider=self.name,
            model=chosen.name,
            device=f"OpenVINO:{actual_dev}",
            latency_ms=ms,
        )
