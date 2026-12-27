"""Independent Gemini API cloud provider.

IMPORTANT:
- Uses ONLY the user's own independently configured Gemini API key stored in CredentialVault.
- NEVER uses Antigravity CLI authentication, credits, or internal model access.
- Can be completely disabled via `cloud_ai_enabled = False`.
"""
from __future__ import annotations

import asyncio
import time
from typing import Optional

from backend.config import settings
from backend.models.base import ChatMessage, LLMProvider, LLMResponse
from backend.security.vault import vault

try:
    from google import genai
    from google.genai import types as genai_types
    GENAI_SDK_AVAILABLE = True
except Exception:
    genai = None  # type: ignore
    genai_types = None  # type: ignore
    GENAI_SDK_AVAILABLE = False


VAULT_GEMINI_KEY = "gemini_api_key"

SUPPORTED_GEMINI_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.5-pro",
    "gemini-2.0-flash",
]


class GeminiProvider(LLMProvider):
    """Calls Google's public Gemini API directly using the user's own API key."""

    name = "gemini"

    def __init__(self, default_model: Optional[str] = None) -> None:
        self.default_model = default_model or settings.gemini_model

    def _get_api_key(self) -> Optional[str]:
        # Strictly from our encrypted local vault — never from Antigravity or hardcoded strings
        key = vault.get_secret(VAULT_GEMINI_KEY)
        return str(key).strip() if key else None

    async def is_available(self) -> bool:
        return bool(GENAI_SDK_AVAILABLE and self._get_api_key())

    async def list_models(self) -> list[str]:
        if not await self.is_available():
            return []
        return list(SUPPORTED_GEMINI_MODELS)

    async def chat(
        self,
        messages: list[ChatMessage],
        model: Optional[str] = None,
        temperature: float = 0.4,
        max_tokens: int = 2048,
        json_mode: bool = False,
    ) -> LLMResponse:
        if not GENAI_SDK_AVAILABLE or genai is None or genai_types is None:
            raise RuntimeError("google-genai SDK is not installed.")
        api_key = self._get_api_key()
        if not api_key:
            raise RuntimeError(
                "No Gemini API key configured in the local encrypted vault. "
                "Add your own Gemini API key in ULTRON Settings."
            )

        target_model = model or self.default_model
        system_parts = [m.content for m in messages if m.role == "system"]
        convo_parts = [
            f"{m.role.upper()}: {m.content}" for m in messages if m.role != "system"
        ]
        user_prompt = "\n\n".join(convo_parts)

        def _invoke() -> tuple[str, float]:
            client = genai.Client(api_key=api_key)
            cfg_kwargs: dict = {
                "temperature": temperature,
                "max_output_tokens": max_tokens,
            }
            if system_parts:
                cfg_kwargs["system_instruction"] = "\n\n".join(system_parts)
            if json_mode:
                cfg_kwargs["response_mime_type"] = "application/json"

            t0 = time.perf_counter()
            resp = client.models.generate_content(
                model=target_model,
                contents=user_prompt,
                config=genai_types.GenerateContentConfig(**cfg_kwargs),
            )
            ms = (time.perf_counter() - t0) * 1000.0
            return (resp.text or "").strip(), ms

        text, ms = await asyncio.to_thread(_invoke)
        return LLMResponse(
            content=text,
            provider=self.name,
            model=target_model,
            device="CLOUD (Gemini API)",
            latency_ms=ms,
        )

    async def vision_analyze(
        self,
        images_jpeg: list[bytes],
        prompt: str,
        model: Optional[str] = None,
        system_instruction: Optional[str] = None,
        max_tokens: int = 1200,
    ) -> LLMResponse:
        """Analyze one or more JPEG screenshots using the user's independent Gemini API key."""
        if not GENAI_SDK_AVAILABLE or genai is None or genai_types is None:
            raise RuntimeError("google-genai SDK is not installed.")
        api_key = self._get_api_key()
        if not api_key:
            raise RuntimeError("No Gemini API key configured in the local encrypted vault.")

        target_model = model or self.default_model

        def _invoke() -> tuple[str, float]:
            client = genai.Client(api_key=api_key)
            parts: list = [prompt]
            for raw_bytes in images_jpeg:
                parts.append(genai_types.Part.from_bytes(data=raw_bytes, mime_type="image/jpeg"))
            cfg_kwargs: dict = {
                "temperature": 0.3,
                "max_output_tokens": max_tokens,
            }
            if system_instruction:
                cfg_kwargs["system_instruction"] = system_instruction
            t0 = time.perf_counter()
            resp = client.models.generate_content(
                model=target_model,
                contents=parts,
                config=genai_types.GenerateContentConfig(**cfg_kwargs),
            )
            ms = (time.perf_counter() - t0) * 1000.0
            return (resp.text or "").strip(), ms

        text, ms = await asyncio.to_thread(_invoke)
        return LLMResponse(
            content=text,
            provider=self.name,
            model=target_model,
            device="CLOUD (Gemini Vision API)",
            latency_ms=ms,
        )
