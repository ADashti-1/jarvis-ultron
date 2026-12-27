"""Tool Registry with JSON schemas, permission enforcement, confirmation gates, and audit logging."""
from __future__ import annotations

import asyncio
import inspect
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from backend.memory.store import memory_store
from backend.security.permissions import PermissionCategory, permission_manager


@dataclass
class ToolSpec:
    name: str
    description: str
    category: PermissionCategory
    parameters: dict[str, Any]
    handler: Callable[..., Any]
    requires_confirmation: bool = False

    def schema_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "category": self.category.value,
            "requires_confirmation": self.requires_confirmation,
            "parameters": self.parameters,
        }


class ToolRegistry:
    """Central registry of all JARVIS capabilities with strict permission & audit enforcement."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self._on_tool_event: Optional[Callable[[dict[str, Any]], Any]] = None

    def set_event_callback(self, callback: Callable[[dict[str, Any]], Any]) -> None:
        self._on_tool_event = callback

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def get(self, name: str) -> Optional[ToolSpec]:
        return self._tools.get(name)

    def list_tools(self) -> list[dict[str, Any]]:
        return [t.schema_dict() for t in self._tools.values()]

    async def execute(self, name: str, arguments: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        args = arguments or {}
        spec = self._tools.get(name)
        if not spec:
            return {"ok": False, "error": f"Unknown tool: '{name}'"}

        # 1. Permission check
        if not permission_manager.is_allowed(spec.category):
            entry = memory_store.log_audit(
                tool_name=name,
                category=spec.category.value,
                arguments=args,
                status="denied",
                summary=f"Permission category '{spec.category.value}' is disabled.",
            )
            await self._emit(entry)
            return {
                "ok": False,
                "error": f"Permission denied: category '{spec.category.value}' is disabled in Security settings.",
            }

        # 2. Confirmation gate for irreversible / sensitive tools
        if spec.requires_confirmation:
            approved = await permission_manager.request_confirmation(
                action=name,
                category=spec.category,
                summary=f"Approve execution of '{name}'?",
                details={"tool": name, "arguments": args},
            )
            if not approved:
                entry = memory_store.log_audit(
                    tool_name=name,
                    category=spec.category.value,
                    arguments=args,
                    status="rejected",
                    summary="User declined confirmation.",
                )
                await self._emit(entry)
                return {"ok": False, "error": f"Action '{name}' cancelled by user."}

        # 3. Execute handler
        t0 = time.perf_counter()
        try:
            if inspect.iscoroutinefunction(spec.handler):
                result = await spec.handler(**args)
            else:
                result = await asyncio.to_thread(spec.handler, **args)
            duration_ms = (time.perf_counter() - t0) * 1000.0
            status = "success" if (not isinstance(result, dict) or result.get("ok", True)) else "error"
            summary = (
                str(result.get("error") or result.get("launched") or result.get("saved_path") or "Completed")
                if isinstance(result, dict)
                else str(result)[:200]
            )
            entry = memory_store.log_audit(
                tool_name=name,
                category=spec.category.value,
                arguments=args,
                status=status,
                summary=summary,
                duration_ms=duration_ms,
            )
            await self._emit(entry)
            return result if isinstance(result, dict) else {"ok": True, "result": result}
        except Exception as exc:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            entry = memory_store.log_audit(
                tool_name=name,
                category=spec.category.value,
                arguments=args,
                status="error",
                summary=str(exc),
                duration_ms=duration_ms,
            )
            await self._emit(entry)
            return {"ok": False, "error": str(exc)}

    async def _emit(self, audit_entry: dict[str, Any]) -> None:
        if self._on_tool_event:
            try:
                res = self._on_tool_event(audit_entry)
                if asyncio.iscoroutine(res):
                    await res
            except Exception:
                pass


tool_registry = ToolRegistry()
