"""Task-aware local-first AI Model Router.

Default routing rules:
- Basic commands, file ops, routine automation, simple conversations, sensitive operations -> Local (Ollama or OpenVINO)
- Complex reasoning, difficult research -> Independent Gemini API (ONLY when cloud_ai_enabled=True AND user has configured their own Gemini API key)
- Graceful offline fallback: if neither Ollama nor OpenVINO nor Gemini is available, returns an honest deterministic response while still allowing direct tool execution.
"""
from __future__ import annotations

import re
import time
from typing import Any, Optional

from backend.config import settings
from backend.hardware.openvino_engine import openvino_engine
from backend.memory.store import memory_store
from backend.models.base import ChatMessage, LLMResponse
from backend.models.gemini_provider import GeminiProvider
from backend.models.ollama_provider import OllamaProvider
from backend.models.openvino_provider import OpenVINOProvider


COMPLEX_KEYWORDS = (
    "analyze deeply",
    "analyse deeply",
    "research",
    "compare in detail",
    "architecture",
    "prove",
    "derive",
    "write a paper",
    "literature review",
    "debug complex",
    "explain quantum",
    "multi-step strategy",
)

SENSITIVE_KEYWORDS = (
    "password",
    "bank",
    "private",
    "confidential",
    "local file",
    "delete",
    "rename",
    "my emails",
    "ssn",
    "credit card",
)


class ModelRouter:
    """Routes requests across local (Ollama, OpenVINO) and independent cloud (Gemini) providers."""

    def __init__(self) -> None:
        self.ollama = OllamaProvider()
        self.openvino = OpenVINOProvider()
        self.gemini = GeminiProvider()

        # Runtime overrides loaded from SQLite if present
        self.cloud_ai_enabled: bool = bool(
            memory_store.get_setting("cloud_ai_enabled", settings.cloud_ai_enabled)
        )
        self.selected_provider: str = str(
            memory_store.get_setting("selected_provider", "auto")
        )  # auto | ollama | openvino | gemini
        self.selected_local_model: str = str(
            memory_store.get_setting("selected_local_model", settings.ollama_default_model)
        )
        self.selected_gemini_model: str = str(
            memory_store.get_setting("selected_gemini_model", settings.gemini_model)
        )

    def configure(
        self,
        cloud_ai_enabled: Optional[bool] = None,
        selected_provider: Optional[str] = None,
        selected_local_model: Optional[str] = None,
        selected_gemini_model: Optional[str] = None,
    ) -> dict[str, Any]:
        if cloud_ai_enabled is not None:
            self.cloud_ai_enabled = bool(cloud_ai_enabled)
            memory_store.set_setting("cloud_ai_enabled", self.cloud_ai_enabled)
        if selected_provider is not None:
            self.selected_provider = selected_provider
            memory_store.set_setting("selected_provider", self.selected_provider)
        if selected_local_model is not None:
            self.selected_local_model = selected_local_model
            self.ollama.default_model = selected_local_model
            memory_store.set_setting("selected_local_model", self.selected_local_model)
        if selected_gemini_model is not None:
            self.selected_gemini_model = selected_gemini_model
            self.gemini.default_model = selected_gemini_model
            memory_store.set_setting("selected_gemini_model", self.selected_gemini_model)
        return self.get_config()

    def get_config(self) -> dict[str, Any]:
        return {
            "cloud_ai_enabled": self.cloud_ai_enabled,
            "selected_provider": self.selected_provider,
            "selected_local_model": self.selected_local_model,
            "selected_gemini_model": self.selected_gemini_model,
        }

    async def get_status(self) -> dict[str, Any]:
        ollama_ok = await self.ollama.is_available()
        ov_ok = await self.openvino.is_available()
        gemini_ok = await self.gemini.is_available()

        return {
            "config": self.get_config(),
            "providers": {
                "ollama": {
                    "available": ollama_ok,
                    "models": await self.ollama.list_models() if ollama_ok else [],
                    "base_url": self.ollama.base_url,
                },
                "openvino": {
                    "available": ov_ok,
                    "models": await self.openvino.list_models() if ov_ok else [],
                    "models_dir": str(self.openvino.models_dir),
                    **self.openvino.get_diagnostics(),
                },
                "gemini": {
                    "available": gemini_ok,
                    "enabled": self.cloud_ai_enabled,
                    "models": await self.gemini.list_models() if gemini_ok else [],
                    "independent_key_configured": gemini_ok,
                },
            },
        }

    def classify_task(self, user_text: str) -> str:
        """Classify request sensitivity & complexity to decide local vs cloud routing."""
        low = user_text.lower()
        if any(k in low for k in SENSITIVE_KEYWORDS):
            return "sensitive_local"
        if len(user_text) > 350 or any(k in low for k in COMPLEX_KEYWORDS):
            return "complex"
        return "standard_local"

    async def chat(
        self,
        messages: list[ChatMessage],
        task_hint: Optional[str] = None,
        force_provider: Optional[str] = None,
        temperature: float = 0.4,
        max_tokens: int = 1024,
        json_mode: bool = False,
    ) -> LLMResponse:
        provider_pref = (force_provider or self.selected_provider or "auto").lower()

        last_user = next((m.content for m in reversed(messages) if m.role == "user"), "")
        classification = task_hint or self.classify_task(last_user)

        ollama_ok = await self.ollama.is_available()
        ov_ok = await self.openvino.is_available()
        gemini_ok = self.cloud_ai_enabled and await self.gemini.is_available()

        # Build ordered candidate list
        candidates: list[str] = []
        if provider_pref == "gemini":
            if gemini_ok:
                candidates = ["gemini", "ollama", "openvino"]
            else:
                candidates = ["ollama", "openvino"]
        elif provider_pref == "ollama":
            candidates = ["ollama", "openvino"] + (["gemini"] if gemini_ok else [])
        elif provider_pref == "openvino":
            candidates = ["openvino", "ollama"] + (["gemini"] if gemini_ok else [])
        else:
            # Auto local-first policy: respect NPU preference when OpenVINO IR model is available
            prefer_ov = openvino_engine.preferred_device.startswith("NPU") and ov_ok
            local_pair = ["openvino", "ollama"] if prefer_ov else ["ollama", "openvino"]
            if classification == "complex" and gemini_ok:
                candidates = ["gemini"] + local_pair
            elif classification == "sensitive_local":
                candidates = local_pair
            else:
                candidates = local_pair + (["gemini"] if gemini_ok else [])

        errors: list[str] = []
        for cand in candidates:
            try:
                if cand == "ollama" and ollama_ok:
                    return await self.ollama.chat(
                        messages,
                        model=self.selected_local_model,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        json_mode=json_mode,
                    )
                if cand == "openvino" and ov_ok:
                    return await self.openvino.chat(
                        messages,
                        model=self.selected_local_model,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        json_mode=json_mode,
                    )
                if cand == "gemini" and gemini_ok:
                    return await self.gemini.chat(
                        messages,
                        model=self.selected_gemini_model,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        json_mode=json_mode,
                    )
            except Exception as exc:
                errors.append(f"{cand}: {exc}")

        # Honest offline fallback when no LLM backend is running
        t0 = time.perf_counter()
        hint_msg = (
            "Local deterministic mode active (no Ollama server, OpenVINO IR model, or enabled Gemini API key detected). "
            "I can still execute direct Windows commands such as launching apps ('Open Chrome', 'Open Downloads'), "
            "searching files, capturing the screen, checking hardware diagnostics, and managing memory. "
            "For conversational reasoning, start Ollama (`ollama run qwen2.5:7b-instruct-q4_K_M`) or configure your "
            "independent Gemini API key in ULTRON Settings."
        )
        if errors:
            hint_msg += f" Provider errors: {'; '.join(errors)}"
        return LLMResponse(
            content=hint_msg,
            provider="local-deterministic",
            model="rule-engine",
            device="CPU",
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )


model_router = ModelRouter()
