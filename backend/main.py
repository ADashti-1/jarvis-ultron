"""JARVIS / ULTRON FastAPI Application Entrypoint (localhost-only by default)."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncGenerator

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.agent.planner import jarvis_agent
from backend.api.routes import router as api_router
from backend.api.ws import ws_manager
from backend.computer.launcher import app_launcher
from backend.computer.webmail import webmail_automation
from backend.config import ROOT_DIR, settings
from backend.email_client.monitor import email_monitor
from backend.files.drop_queue import file_drop_queue
from backend.hardware.diagnostics import hardware_diagnostics
from backend.media.controller import media_controller
from backend.models.router import model_router
from backend.security.permissions import permission_manager
from backend.tools.builtin_tools import register_builtin_tools
from backend.tools.registry import tool_registry
from backend.voice.engine import voice_engine


async def _telemetry_loop() -> None:
    """Broadcast real-time system telemetry and GSMTC media state over WebSocket."""
    tick = 0
    while True:
        try:
            telemetry = await asyncio.to_thread(hardware_diagnostics.get_live_telemetry)
            await ws_manager.broadcast({"type": "telemetry", "data": telemetry})
            if tick % 2 == 0:
                media = await media_controller.get_media_state()
                await ws_manager.broadcast({"type": "media_state", "media": media})
            tick += 1
            # Battery optimisation: slow telemetry polling when on battery or battery saver enabled
            batt = telemetry.get("battery", {})
            interval = settings.telemetry_interval_sec
            if settings.battery_saver_mode or (batt.get("plugged_in") is False and (batt.get("percent") or 100) < 40):
                interval = max(interval, 5.0)
            await asyncio.sleep(interval)
        except asyncio.CancelledError:
            break
        except Exception:
            await asyncio.sleep(3.0)


def _classify_tool_activity(entry: dict) -> dict:
    """Map real tool audit entries into Dynamic Island live activity events."""
    tool = str(entry.get("tool_name") or "").lower()
    status = str(entry.get("status") or "success")
    summary = str(entry.get("summary") or tool)

    if status in ("error", "denied", "rejected"):
        kind = "error"
    elif "download" in tool:
        kind = "downloading"
    elif "prepare_reply" in tool or "prepare_compose" in tool or "draft_email" in tool:
        kind = "drafting_email"
    elif "webmail_search" in tool or "search_emails" in tool:
        kind = "searching_emails"
    elif "email" in tool or "mail" in tool:
        kind = "reading_emails"
    elif tool.startswith("browser_"):
        kind = "browsing"
    elif "launch" in tool or "window" in tool or "menu" in tool or "ui_" in tool:
        kind = "opening_app"
    elif any(k in tool for k in ("file", "folder", "pdf", "zip", "duplicate")):
        kind = "managing_files"
    else:
        kind = "completed"

    return {
        "id": entry.get("id"),
        "kind": kind,
        "tool": tool,
        "status": status,
        "title": tool.replace("_", " ").title(),
        "detail": summary[:160],
        "duration_ms": entry.get("duration_ms", 0),
        "created_at": entry.get("created_at"),
    }


async def _on_tool_audit(entry: dict) -> None:
    await ws_manager.broadcast({"type": "tool_audit", "entry": entry})
    await ws_manager.broadcast({"type": "activity", "activity": _classify_tool_activity(entry)})


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    # Register all real tools
    register_builtin_tools()

    # Wire real-time event callbacks into WebSocket hub
    loop = asyncio.get_running_loop()

    jarvis_agent.set_callbacks(
        on_state_change=ws_manager.set_state,
        on_task_update=lambda task: ws_manager.broadcast({"type": "task_update", "task": task}),
        on_workflow_update=lambda wf: ws_manager.broadcast({"type": "workflow_update", "workflow": wf}),
    )
    tool_registry.set_event_callback(_on_tool_audit)
    permission_manager.set_notifier(
        lambda conf: ws_manager.broadcast({"type": "confirmation_request", "confirmation": conf})
    )
    webmail_automation.set_notifiers(
        on_request=lambda draft: ws_manager.broadcast({"type": "email_approval_request", "draft": draft}),
        on_resolved=lambda draft: ws_manager.broadcast({"type": "email_approval_resolved", "draft": draft}),
    )
    file_drop_queue.set_notifier(
        lambda items: ws_manager.broadcast({"type": "file_queue_updated", "items": items})
    )
    email_monitor.set_notifier(
        lambda alert: ws_manager.broadcast({"type": "priority_email_alert", "alert": alert})
    )
    email_monitor.start_background_loop()
    voice_engine.set_callbacks(
        on_audio_level=lambda lvl: asyncio.run_coroutine_threadsafe(
            ws_manager.broadcast({"type": "audio_level", "level": lvl}), loop
        ),
        on_wake_transcript=lambda cmd: asyncio.run_coroutine_threadsafe(
            jarvis_agent.handle_message(cmd), loop
        ),
    )

    # Background initial app registry index & Ollama auto-start (non-blocking)
    asyncio.create_task(asyncio.to_thread(app_launcher.refresh_registry))
    asyncio.create_task(model_router.ollama.ensure_server_running())
    telemetry_task = asyncio.create_task(_telemetry_loop())

    try:
        yield
    finally:
        telemetry_task.cancel()
        email_monitor.stop_background_loop()
        voice_engine.stop_wake_listener()
        voice_engine.stop_speaking()


app = FastAPI(
    title="JARVIS / ULTRON Backend",
    version="1.0.0",
    lifespan=lifespan,
)

# Restrict CORS strictly to localhost and packaged Electron file:// origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        f"http://127.0.0.1:{settings.jarvis_port}",
        f"http://localhost:{settings.jarvis_port}",
        "null",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    await ws_manager.connect(ws)
    try:
        while True:
            msg = await ws.receive_json()
            if msg.get("type") == "ping":
                await ws_manager.send_personal(ws, {"type": "pong"})
    except WebSocketDisconnect:
        ws_manager.disconnect(ws)
    except Exception:
        ws_manager.disconnect(ws)


# Serve built ULTRON frontend bundle automatically when present
DIST_DIR = ROOT_DIR / "frontend" / "dist"
if DIST_DIR.exists():
    app.mount("/", StaticFiles(directory=str(DIST_DIR), html=True), name="ultron-ui")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "backend.main:app",
        host=settings.jarvis_host,
        port=settings.jarvis_port,
        reload=False,
    )
