"""Provider-independent LLM interface and response metadata."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class ChatMessage:
    role: str  # system | user | assistant | tool
    content: str


@dataclass
class LLMResponse:
    content: str
    provider: str       # ollama | openvino | gemini | local-deterministic
    model: str
    device: str         # CPU | GPU | NPU | CLOUD
    latency_ms: float
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    raw: Optional[dict[str, Any]] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "content": self.content,
            "provider": self.provider,
            "model": self.model,
            "device": self.device,
            "latency_ms": round(self.latency_ms, 2),
            "tool_calls": self.tool_calls,
        }


class LLMProvider(ABC):
    """Abstract provider interface so models/backends can be swapped freely."""

    name: str = "base"

    @abstractmethod
    async def is_available(self) -> bool:
        ...

    @abstractmethod
    async def list_models(self) -> list[str]:
        ...

    @abstractmethod
    async def chat(
        self,
        messages: list[ChatMessage],
        model: Optional[str] = None,
        temperature: float = 0.4,
        max_tokens: int = 1024,
        json_mode: bool = False,
    ) -> LLMResponse:
        ...
