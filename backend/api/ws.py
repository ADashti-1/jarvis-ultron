"""WebSocket connection hub broadcasting ULTRON state, telemetry, waveform, and confirmations."""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import WebSocket


class ConnectionManager:
    """Manages active ULTRON WebSocket clients."""

    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()
        self.current_state: str = "idle"  # idle | listening | processing | speaking | executing | error

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._connections.add(ws)
        await self.send_personal(ws, {"type": "state", "state": self.current_state, "detail": {}})

    def disconnect(self, ws: WebSocket) -> None:
        self._connections.discard(ws)

    async def send_personal(self, ws: WebSocket, payload: dict[str, Any]) -> None:
        try:
            await ws.send_json(payload)
        except Exception:
            self._connections.discard(ws)

    async def broadcast(self, payload: dict[str, Any]) -> None:
        if not self._connections:
            return
        dead: list[WebSocket] = []
        for ws in list(self._connections):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._connections.discard(ws)

    async def set_state(self, state: str, detail: dict[str, Any] | None = None) -> None:
        self.current_state = state
        await self.broadcast({"type": "state", "state": state, "detail": detail or {}})


ws_manager = ConnectionManager()
