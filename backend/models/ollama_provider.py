"""Local Ollama LLM provider (runs quantised models on local Windows CPU/iGPU)."""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Optional

import httpx

from backend.config import settings
from backend.models.base import ChatMessage, LLMProvider, LLMResponse


def find_ollama_binary() -> Optional[str]:
    """Locate the installed Ollama CLI/server binary on Windows."""
    found = shutil.which("ollama") or shutil.which("ollama.exe")
    if found:
        return found
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe",
        Path.home() / "AppData" / "Local" / "Programs" / "Ollama" / "ollama.exe",
        Path("C:/Program Files/Ollama/ollama.exe"),
    ]
    for cand in candidates:
        if cand.exists() and cand.is_file():
            return str(cand)
    return None


class OllamaProvider(LLMProvider):
    """Connects to (and auto-starts) a local Ollama server at 127.0.0.1:11434."""

    name = "ollama"

    def __init__(self, base_url: Optional[str] = None, default_model: Optional[str] = None) -> None:
        self.base_url = (base_url or settings.ollama_base_url).rstrip("/")
        self.default_model = default_model or settings.ollama_default_model
        self._server_pid: Optional[int] = None

    def get_setup_info(self) -> dict[str, Any]:
        return {
            "binary_path": find_ollama_binary(),
            "base_url": self.base_url,
            "default_model": self.default_model,
            "managed_pid": self._server_pid,
        }

    async def is_available(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                resp = await client.get(f"{self.base_url}/api/tags")
                return resp.status_code == 200
        except Exception:
            return False

    async def list_models(self) -> list[str]:
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(f"{self.base_url}/api/tags")
                if resp.status_code != 200:
                    return []
                data = resp.json()
                return [m["name"] for m in data.get("models", []) if "name" in m]
        except Exception:
            return []

    async def ensure_server_running(self, timeout_sec: float = 8.0) -> dict[str, Any]:
        """Ensure `ollama serve` is running on 127.0.0.1:11434, auto-starting it if installed."""
        if await self.is_available():
            return {"ok": True, "already_running": True, "models": await self.list_models()}

        ollama_bin = find_ollama_binary()
        if not ollama_bin:
            return {"ok": False, "error": "Ollama binary not found. Install Ollama from https://ollama.com."}

        env = os.environ.copy()
        env["OLLAMA_HOST"] = "127.0.0.1:11434"
        try:
            proc = subprocess.Popen(
                [ollama_bin, "serve"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            )
            self._server_pid = proc.pid
        except Exception as exc:
            return {"ok": False, "error": f"Failed to start Ollama server: {exc}"}

        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            if await self.is_available():
                return {
                    "ok": True,
                    "started": True,
                    "pid": self._server_pid,
                    "models": await self.list_models(),
                }
            await asyncio.sleep(0.4)

        return {
            "ok": False,
            "pid": self._server_pid,
            "error": "Started `ollama serve`, but server did not respond on 127.0.0.1:11434 within timeout.",
        }

    async def chat(
        self,
        messages: list[ChatMessage],
        model: Optional[str] = None,
        temperature: float = 0.4,
        max_tokens: int = 1024,
        json_mode: bool = False,
    ) -> LLMResponse:
        if not await self.is_available():
            await self.ensure_server_running(timeout_sec=6.0)

        target_model = model or self.default_model
        available = await self.list_models()
        if available and target_model not in available:
            target_model = available[0]

        payload: dict[str, Any] = {
            "model": target_model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "stream": False,
            "keep_alive": "10m",
            "options": {
                "temperature": temperature,
                "num_predict": max_tokens,
            },
        }
        if json_mode:
            payload["format"] = "json"

        t0 = time.perf_counter()
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(f"{self.base_url}/api/chat", json=payload)
            resp.raise_for_status()
            data = resp.json()
        latency_ms = (time.perf_counter() - t0) * 1000.0

        content = data.get("message", {}).get("content", "").strip()
        return LLMResponse(
            content=content,
            provider=self.name,
            model=target_model,
            device="LOCAL (Ollama)",
            latency_ms=latency_ms,
            raw=data,
        )
