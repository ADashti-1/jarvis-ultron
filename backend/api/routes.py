"""REST API endpoints for all JARVIS / ULTRON subsystems."""
from __future__ import annotations

import asyncio
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.agent.orchestrator import orchestrator
from backend.agent.planner import jarvis_agent
from backend.api.ws import ws_manager
from backend.computer.browser import browser_automation
from backend.computer.desktop_settings import (
    detect_fullscreen_app,
    get_desktop_settings,
    update_desktop_settings,
)
from backend.computer.launcher import app_launcher
from backend.computer.screen import screen_inspector
from backend.computer.sites import (
    delete_custom_site_alias,
    list_known_sites,
    save_custom_site_alias,
)
from backend.computer.webmail import webmail_automation
from backend.config import settings
from backend.email_client.gmail import gmail_client
from backend.email_client.monitor import email_monitor
from backend.email_client.outlook import outlook_client
from backend.email_client.service import email_service
from backend.files.drop_queue import file_drop_queue
from backend.files.manager import file_manager
from backend.media.controller import media_controller
from backend.hardware.diagnostics import hardware_diagnostics
from backend.hardware.openvino_engine import openvino_engine
from backend.memory.store import memory_store
from backend.models.gemini_provider import VAULT_GEMINI_KEY
from backend.models.router import model_router
from backend.security.permissions import PermissionCategory, permission_manager
from backend.security.vault import vault
from backend.tools.registry import tool_registry
from backend.voice.engine import voice_engine

router = APIRouter(prefix="/api")


# ---- Request Schemas ----

class ChatRequest(BaseModel):
    message: str
    session_id: str = "default"
    provider: Optional[str] = None
    speak_reply: bool = False


class TaskRequest(BaseModel):
    goal: str
    provider: Optional[str] = None


class WorkflowMutateRequest(BaseModel):
    action: str  # add | add_and_run | skip | move_last_to_front | move_to_front | retry_failed | resume
    target: str = ""
    instruction: str = ""
    provider: Optional[str] = None


class ModelConfigRequest(BaseModel):
    cloud_ai_enabled: Optional[bool] = None
    selected_provider: Optional[str] = None
    selected_local_model: Optional[str] = None
    selected_gemini_model: Optional[str] = None


class GeminiKeyRequest(BaseModel):
    api_key: str


class DeviceSelectRequest(BaseModel):
    device: str


class BenchmarkRequest(BaseModel):
    device: Optional[str] = None


class AppLaunchRequest(BaseModel):
    query: str


class MemoryCreateRequest(BaseModel):
    category: str = "general"
    title: str
    content: str
    tags: list[str] = []


class MemoryUpdateRequest(BaseModel):
    category: Optional[str] = None
    title: Optional[str] = None
    content: Optional[str] = None
    tags: Optional[list[str]] = None


class PermissionUpdateRequest(BaseModel):
    category: str
    enabled: bool


class ConfirmationDecisionRequest(BaseModel):
    approved: bool


class ToolExecuteRequest(BaseModel):
    tool: str
    arguments: dict[str, Any] = {}


class VoiceConfigRequest(BaseModel):
    wake_word: Optional[str] = None
    speaking_rate: Optional[int] = None
    voice_name: Optional[str] = None
    continuous_mode: Optional[bool] = None


class SpeakRequest(BaseModel):
    text: str


class GmailConfigRequest(BaseModel):
    client_config: dict[str, Any]


class OutlookConfigRequest(BaseModel):
    client_id: str


class DraftEmailRequest(BaseModel):
    to: list[str]
    subject: str
    body: str
    provider: str = "gmail"


class PreparedEmailSendRequest(BaseModel):
    edited_body: Optional[str] = None


class DesktopSettingsUpdateRequest(BaseModel):
    dynamic_island_enabled: Optional[bool] = None
    auto_minimize_enabled: Optional[bool] = None
    idle_timeout_sec: Optional[int] = None
    always_on_top: Optional[bool] = None
    position: Optional[str] = None
    monitor_id: Optional[str] = None
    animation_speed: Optional[str] = None
    orb_appearance: Optional[str] = None
    transparency: Optional[float] = None
    notifications_enabled: Optional[bool] = None
    native_windows_notifications: Optional[bool] = None
    fullscreen_auto_hide: Optional[bool] = None
    launch_on_startup: Optional[bool] = None
    minimize_to_tray: Optional[bool] = None


# ---- Health & Status ----

@router.get("/health")
async def health() -> dict[str, Any]:
    return {
        "status": "online",
        "service": "JARVIS / ULTRON",
        "state": ws_manager.current_state,
        "host": settings.jarvis_host,
        "port": settings.jarvis_port,
    }


# ---- Chat & Autonomous Tasks ----

@router.post("/chat")
async def chat(req: ChatRequest) -> dict[str, Any]:
    res = await jarvis_agent.handle_message(
        req.message, session_id=req.session_id, force_provider=req.provider
    )
    if req.speak_reply and res.get("message", {}).get("content"):
        await ws_manager.set_state("speaking", {})
        asyncio.create_task(_speak_and_reset(res["message"]["content"]))
    return res


async def _speak_and_reset(text: str) -> None:
    try:
        await voice_engine.speak(text)
    finally:
        await ws_manager.set_state("idle", {})


@router.get("/conversations")
async def get_conversations(session_id: str = "default", limit: int = 50) -> dict[str, Any]:
    return {"messages": memory_store.get_messages(session_id=session_id, limit=limit)}


@router.delete("/conversations")
async def clear_conversations(session_id: str = "default") -> dict[str, Any]:
    deleted = memory_store.clear_conversation(session_id=session_id)
    return {"ok": True, "deleted": deleted}


@router.post("/tasks")
async def start_task(req: TaskRequest) -> dict[str, Any]:
    wf = await orchestrator.run_workflow(req.goal, force_provider=req.provider)
    return {"task": orchestrator._to_legacy_task_view(wf), "workflow": wf}


@router.get("/tasks")
async def list_tasks() -> dict[str, Any]:
    return {"tasks": memory_store.list_tasks(limit=30)}


@router.post("/tasks/{task_id}/cancel")
async def cancel_task(task_id: str) -> dict[str, Any]:
    return {"ok": jarvis_agent.cancel_task(task_id)}


# ---- Multi-Task Orchestration & Live Task Manager ----

@router.get("/workflows")
async def list_workflows(limit: int = 20) -> dict[str, Any]:
    return {"workflows": orchestrator.list_workflows(limit=limit)}


@router.get("/workflows/active")
async def get_active_workflow() -> dict[str, Any]:
    wf = orchestrator.get_active_workflow() or memory_store.get_latest_workflow()
    return {"workflow": wf}


@router.post("/workflows/stop-all")
async def stop_all_workflows() -> dict[str, Any]:
    stopped = orchestrator.stop_all_workflows()
    return {"ok": True, "stopped": stopped}


@router.get("/workflows/{workflow_id}")
async def get_workflow(workflow_id: str) -> dict[str, Any]:
    wf = orchestrator.get_workflow(workflow_id)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found.")
    return {"workflow": wf}


@router.post("/workflows/{workflow_id}/mutate")
async def mutate_workflow(workflow_id: str, req: WorkflowMutateRequest) -> dict[str, Any]:
    res = await orchestrator.mutate_workflow(
        workflow_id=workflow_id,
        action=req.action,
        target=req.target,
        instruction=req.instruction,
        force_provider=req.provider,
    )
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Mutation failed."))
    return res


@router.post("/workflows/{workflow_id}/cancel")
async def cancel_workflow(workflow_id: str) -> dict[str, Any]:
    return {"ok": orchestrator.cancel_workflow(workflow_id)}


# ---- AI Models & Independent Gemini Key ----

@router.get("/models")
async def models_status() -> dict[str, Any]:
    return await model_router.get_status()


@router.post("/models/config")
async def update_model_config(req: ModelConfigRequest) -> dict[str, Any]:
    cfg = model_router.configure(
        cloud_ai_enabled=req.cloud_ai_enabled,
        selected_provider=req.selected_provider,
        selected_local_model=req.selected_local_model,
        selected_gemini_model=req.selected_gemini_model,
    )
    return {"ok": True, "config": cfg}


@router.post("/models/ollama/start")
async def start_ollama_server() -> dict[str, Any]:
    return await model_router.ollama.ensure_server_running()


@router.post("/vault/gemini-key")
async def set_gemini_key(req: GeminiKeyRequest) -> dict[str, Any]:
    if not req.api_key.strip():
        raise HTTPException(status_code=400, detail="API key cannot be empty.")
    vault.set_secret(VAULT_GEMINI_KEY, req.api_key.strip())
    return {"ok": True, "configured": True}


@router.delete("/vault/gemini-key")
async def delete_gemini_key() -> dict[str, Any]:
    vault.delete_secret(VAULT_GEMINI_KEY)
    return {"ok": True, "configured": False}


@router.get("/vault/keys")
async def list_vault_keys() -> dict[str, Any]:
    return {"keys": vault.list_secret_names()}


# ---- Hardware & Intel NPU / OpenVINO Diagnostics ----

@router.get("/hardware")
async def get_hardware(refresh: bool = False) -> dict[str, Any]:
    return await asyncio.to_thread(hardware_diagnostics.get_full_diagnostics, refresh)


@router.post("/hardware/device")
async def select_inference_device(req: DeviceSelectRequest) -> dict[str, Any]:
    try:
        chosen = openvino_engine.set_preferred_device(req.device)
        memory_store.set_setting("openvino_preferred_device", chosen)
        return {"ok": True, "preferred_device": chosen}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/hardware/benchmark")
async def benchmark_openvino(req: BenchmarkRequest) -> dict[str, Any]:
    return await asyncio.to_thread(openvino_engine.run_synthetic_benchmark, req.device)


# ---- Application Launcher & Screen ----

@router.get("/apps")
async def list_apps(q: Optional[str] = None) -> dict[str, Any]:
    return {"apps": memory_store.list_apps(query=q, limit=150)}


@router.post("/apps/refresh")
async def refresh_apps() -> dict[str, Any]:
    return await asyncio.to_thread(app_launcher.refresh_registry)


@router.post("/apps/launch")
async def launch_app(req: AppLaunchRequest) -> dict[str, Any]:
    return await tool_registry.execute("launch_application", {"query": req.query})


@router.get("/screen/capture")
async def capture_screen(include_base64: bool = True) -> dict[str, Any]:
    return await asyncio.to_thread(screen_inspector.capture_screenshot, 1, None, True, include_base64)


@router.get("/screen/windows")
async def get_windows() -> dict[str, Any]:
    return {
        "active": await asyncio.to_thread(screen_inspector.get_active_window),
        "windows": await asyncio.to_thread(screen_inspector.list_windows, 25),
    }


@router.get("/screen/ocr")
async def get_screen_ocr(monitor_index: int = 1) -> dict[str, Any]:
    return await asyncio.to_thread(screen_inspector.ocr_screen, monitor_index)


# ---- Files ----

@router.get("/files/search")
async def search_files(q: str = "", root: Optional[str] = None, ext: Optional[str] = None) -> dict[str, Any]:
    return await asyncio.to_thread(file_manager.search_files, q, root, ext)


# ---- Email (Gmail & Outlook OAuth 2.0) ----

@router.get("/email/status")
async def email_status() -> dict[str, Any]:
    return email_service.get_status()


@router.post("/email/gmail/config")
async def config_gmail(req: GmailConfigRequest) -> dict[str, Any]:
    gmail_client.configure_client_secret(req.client_config)
    return {"ok": True}


@router.post("/email/gmail/connect")
async def connect_gmail() -> dict[str, Any]:
    return await asyncio.to_thread(gmail_client.authenticate_interactive)


@router.post("/email/outlook/config")
async def config_outlook(req: OutlookConfigRequest) -> dict[str, Any]:
    outlook_client.configure_client_id(req.client_id)
    return {"ok": True}


@router.post("/email/outlook/connect")
async def connect_outlook() -> dict[str, Any]:
    return await asyncio.to_thread(outlook_client.authenticate_interactive)


@router.get("/email/search")
async def search_emails(q: str = "", provider: str = "all", limit: int = 10) -> dict[str, Any]:
    return await email_service.search(query=q, provider=provider, max_results=limit)


@router.post("/email/drafts")
async def create_draft(req: DraftEmailRequest) -> dict[str, Any]:
    return email_service.create_draft(req.to, req.subject, req.body, req.provider)


@router.post("/email/drafts/{draft_id}/send")
async def approve_draft(draft_id: str) -> dict[str, Any]:
    return await email_service.approve_and_send_draft(draft_id)


@router.delete("/email/drafts/{draft_id}")
async def discard_draft(draft_id: str) -> dict[str, Any]:
    return email_service.discard_draft(draft_id)


@router.get("/email/prepared")
async def list_prepared_emails() -> dict[str, Any]:
    return {"drafts": webmail_automation.list_prepared()}


@router.post("/email/prepared/{draft_id}/send")
async def approve_send_prepared_email(draft_id: str, req: PreparedEmailSendRequest) -> dict[str, Any]:
    return await webmail_automation.approve_and_send(draft_id, edited_body=req.edited_body)


@router.post("/email/prepared/{draft_id}/cancel")
async def cancel_prepared_email(draft_id: str) -> dict[str, Any]:
    return await webmail_automation.cancel_draft(draft_id)


# ---- Voice ----

@router.get("/voice/status")
async def voice_status() -> dict[str, Any]:
    status = voice_engine.get_status()
    status["tts_voices"] = voice_engine.list_tts_voices()
    return status


@router.post("/voice/config")
async def voice_config(req: VoiceConfigRequest) -> dict[str, Any]:
    return voice_engine.configure(
        wake_word=req.wake_word,
        speaking_rate=req.speaking_rate,
        voice_name=req.voice_name,
        continuous_mode=req.continuous_mode,
    )


@router.post("/voice/listen")
async def voice_listen(max_seconds: float = 8.0) -> dict[str, Any]:
    await ws_manager.set_state("listening", {})
    res = await voice_engine.listen_once(max_seconds=max_seconds)
    await ws_manager.set_state("idle", {})
    return res


@router.post("/voice/speak")
async def voice_speak(req: SpeakRequest) -> dict[str, Any]:
    await ws_manager.set_state("speaking", {})
    res = await voice_engine.speak(req.text)
    await ws_manager.set_state("idle", {})
    return res


@router.post("/voice/stop-speaking")
async def voice_stop_speaking() -> dict[str, Any]:
    voice_engine.stop_speaking()
    await ws_manager.set_state("idle", {})
    return {"ok": True}


@router.post("/voice/wake/start")
async def start_wake() -> dict[str, Any]:
    return voice_engine.start_wake_listener()


@router.post("/voice/wake/stop")
async def stop_wake() -> dict[str, Any]:
    return voice_engine.stop_wake_listener()


# ---- Persistent Memory ----

@router.get("/memories")
async def list_memories(q: Optional[str] = None, category: Optional[str] = None) -> dict[str, Any]:
    if q:
        return {"memories": memory_store.search_memories(q, top_k=20)}
    return {"memories": memory_store.list_memories(category=category, limit=100)}


@router.post("/memories")
async def create_memory(req: MemoryCreateRequest) -> dict[str, Any]:
    try:
        mem = memory_store.add_memory(req.category, req.title, req.content, req.tags)
        return {"ok": True, "memory": mem}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.put("/memories/{mem_id}")
async def update_memory(mem_id: str, req: MemoryUpdateRequest) -> dict[str, Any]:
    try:
        mem = memory_store.update_memory(mem_id, req.title, req.content, req.category, req.tags)
        if not mem:
            raise HTTPException(status_code=404, detail="Memory not found.")
        return {"ok": True, "memory": mem}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/memories/{mem_id}")
async def delete_memory(mem_id: str) -> dict[str, Any]:
    return {"ok": memory_store.delete_memory(mem_id)}


# ---- Security, Permissions, Confirmations, Tools & Audit ----

@router.get("/security/permissions")
async def get_permissions() -> dict[str, Any]:
    return {
        "permissions": permission_manager.get_permissions(),
        "pending_confirmations": permission_manager.list_pending(),
    }


@router.post("/security/permissions")
async def update_permission(req: PermissionUpdateRequest) -> dict[str, Any]:
    try:
        cat = PermissionCategory(req.category)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid permission category: {req.category}")
    permission_manager.set_permission(cat, req.enabled)
    return {"ok": True, "permissions": permission_manager.get_permissions()}


@router.post("/security/confirmations/{confirmation_id}")
async def decide_confirmation(confirmation_id: str, req: ConfirmationDecisionRequest) -> dict[str, Any]:
    resolved = permission_manager.resolve_confirmation(confirmation_id, req.approved)
    if not resolved:
        raise HTTPException(status_code=404, detail="Pending confirmation not found.")
    await ws_manager.broadcast({"type": "confirmation_resolved", "confirmation": resolved})
    return {"ok": True, "confirmation": resolved}


@router.get("/tools")
async def list_tools() -> dict[str, Any]:
    return {"tools": tool_registry.list_tools()}


@router.post("/tools/execute")
async def execute_tool(req: ToolExecuteRequest) -> dict[str, Any]:
    return await tool_registry.execute(req.tool, req.arguments)


@router.get("/audit")
async def list_audit(limit: int = 80) -> dict[str, Any]:
    return {"logs": memory_store.list_audit_logs(limit=limit)}


# ---- Native Windows Desktop & Dynamic Island Settings ----

@router.get("/desktop/settings")
async def read_desktop_settings() -> dict[str, Any]:
    return {"settings": get_desktop_settings()}


@router.post("/desktop/settings")
async def write_desktop_settings(req: DesktopSettingsUpdateRequest) -> dict[str, Any]:
    updated = update_desktop_settings(req.model_dump(exclude_none=True))
    await ws_manager.broadcast({"type": "desktop_settings", "settings": updated})
    return {"ok": True, "settings": updated}


@router.get("/desktop/fullscreen-status")
async def get_fullscreen_status() -> dict[str, Any]:
    return await asyncio.to_thread(detect_fullscreen_app)


# --- Dynamic Island File Drop Queue & Clipboard ---

class FileDropAddRequest(BaseModel):
    paths: list[str]
    source: str = "drag"


class FilePasteImageRequest(BaseModel):
    image_b64: str
    filename: Optional[str] = None


class FilePasteTextRequest(BaseModel):
    text: str
    filename: Optional[str] = None


class FileReorderRequest(BaseModel):
    ids: list[str]


class FileOpenInAppRequest(BaseModel):
    path: str
    app_name: Optional[str] = None


@router.get("/files/queue")
async def get_file_queue() -> dict[str, Any]:
    return {"ok": True, "items": file_drop_queue.list_items()}


@router.post("/files/queue/add")
async def add_files_to_queue(req: FileDropAddRequest) -> dict[str, Any]:
    return await file_drop_queue.add_paths(req.paths, source=req.source)


@router.post("/files/queue/paste-image")
async def paste_image_to_queue(req: FilePasteImageRequest) -> dict[str, Any]:
    return await file_drop_queue.add_pasted_image(req.image_b64, req.filename)


@router.post("/files/queue/paste-text")
async def paste_text_to_queue(req: FilePasteTextRequest) -> dict[str, Any]:
    return await file_drop_queue.add_pasted_text(req.text, req.filename)


@router.post("/files/queue/reorder")
async def reorder_file_queue(req: FileReorderRequest) -> dict[str, Any]:
    return await file_drop_queue.reorder_items(req.ids)


@router.delete("/files/queue/{item_id}")
async def remove_file_from_queue(item_id: str) -> dict[str, Any]:
    return await file_drop_queue.remove_item(item_id)


@router.delete("/files/queue")
async def clear_file_queue() -> dict[str, Any]:
    return await file_drop_queue.clear()


@router.post("/files/open-in-app")
async def open_file_in_app_endpoint(req: FileOpenInAppRequest) -> dict[str, Any]:
    return await asyncio.to_thread(file_drop_queue.open_file_in_app, req.path, req.app_name)


# --- Universal Windows GSMTC Media & Spotify Controller ---

class MediaControlRequest(BaseModel):
    action: str
    session_id: Optional[str] = None
    seek_sec: Optional[float] = None


class MediaSelectSessionRequest(BaseModel):
    session_id: str


class MediaSearchPlayRequest(BaseModel):
    query: str
    service: str = "spotify"
    item_type: str = "track"


class SpotifyConfigRequest(BaseModel):
    client_id: str
    client_secret: str = ""
    access_token: str = ""
    refresh_token: str = ""


@router.get("/media/state")
async def get_media_state() -> dict[str, Any]:
    return await media_controller.get_media_state()


@router.post("/media/control")
async def control_media(req: MediaControlRequest) -> dict[str, Any]:
    res = await media_controller.control(req.action, req.session_id, req.seek_sec)
    state = await media_controller.get_media_state()
    await ws_manager.broadcast({"type": "media_state", "media": state})
    return {**res, "media": state}


@router.post("/media/select-session")
async def select_media_session(req: MediaSelectSessionRequest) -> dict[str, Any]:
    res = media_controller.select_session(req.session_id)
    state = await media_controller.get_media_state()
    await ws_manager.broadcast({"type": "media_state", "media": state})
    return {**res, "media": state}


@router.post("/media/search-play")
async def search_and_play_media(req: MediaSearchPlayRequest) -> dict[str, Any]:
    return await media_controller.search_and_play(req.query, req.service, req.item_type)


@router.post("/media/spotify/config")
async def save_spotify_config(req: SpotifyConfigRequest) -> dict[str, Any]:
    return media_controller.save_spotify_config(
        req.client_id, req.client_secret, req.access_token, req.refresh_token
    )


@router.post("/media/spotify/favourite")
async def spotify_add_favourite() -> dict[str, Any]:
    return await media_controller.add_current_to_favourites()


# --- Intelligent Email Monitoring, Per-Account Disconnect & Morning Briefing ---

class EmailAccountDisconnectRequest(BaseModel):
    provider: str
    account: str


class EmailConnectOptionsRequest(BaseModel):
    readonly_only: bool = True


@router.post("/email/gmail/connect-readonly")
async def connect_gmail_readonly(req: EmailConnectOptionsRequest) -> dict[str, Any]:
    return await asyncio.to_thread(gmail_client.authenticate_interactive, req.readonly_only)


@router.post("/email/outlook/connect-readonly")
async def connect_outlook_readonly(req: EmailConnectOptionsRequest) -> dict[str, Any]:
    return await asyncio.to_thread(outlook_client.authenticate_interactive, req.readonly_only)


@router.post("/email/accounts/disconnect")
async def disconnect_email_account(req: EmailAccountDisconnectRequest) -> dict[str, Any]:
    if req.provider.lower() == "gmail":
        return await asyncio.to_thread(gmail_client.disconnect_account, req.account)
    if req.provider.lower() == "outlook":
        return await asyncio.to_thread(outlook_client.disconnect_account, req.account)
    return {"ok": False, "error": f"Unknown provider: {req.provider}"}


@router.get("/email/monitor/status")
async def get_email_monitor_status() -> dict[str, Any]:
    return email_monitor.get_status()


@router.put("/email/monitor/settings")
async def update_email_monitor_settings(patch: dict[str, Any]) -> dict[str, Any]:
    updated = email_monitor.update_settings(patch)
    await ws_manager.broadcast({"type": "email_monitor_settings", "settings": updated})
    return {"ok": True, "settings": updated}


@router.post("/email/monitor/poll")
async def trigger_email_monitor_poll() -> dict[str, Any]:
    return await email_monitor.poll_once()


@router.get("/email/monitor/alerts")
async def list_email_monitor_alerts(include_dismissed: bool = False) -> dict[str, Any]:
    return {"ok": True, "alerts": email_monitor.list_notifications(include_dismissed=include_dismissed)}


@router.post("/email/monitor/alerts/{alert_id:path}/dismiss")
async def dismiss_email_monitor_alert(alert_id: str) -> dict[str, Any]:
    res = email_monitor.dismiss_notification(alert_id)
    await ws_manager.broadcast({"type": "priority_email_dismissed", "id": alert_id})
    return res


@router.get("/email/monitor/briefing")
async def get_email_morning_briefing(hours: int = 24) -> dict[str, Any]:
    return email_monitor.generate_briefing(hours=hours)


# --- Universal Website, Google Workspace & Existing Chrome Tab Control ---

class BrowserOpenRequest(BaseModel):
    target: str
    target_mode: str = "new_tab"  # new_tab | current_tab | tab_index | new_window
    tab_index: Optional[int] = None
    allow_duplicate: bool = False


class GoogleWorkspaceRequest(BaseModel):
    service: str
    action: str = "open"
    query: str = ""
    date_hint: str = ""
    target_mode: str = "new_tab"


class BrowserTabTargetRequest(BaseModel):
    target: Optional[Any] = None
    pin: bool = True


class SiteAliasRequest(BaseModel):
    alias: str
    url: str


@router.get("/browser/status")
async def get_browser_status() -> dict[str, Any]:
    return await asyncio.to_thread(browser_automation.get_status)


@router.get("/browser/tabs")
async def get_browser_tabs() -> dict[str, Any]:
    return await browser_automation.list_tabs()


@router.post("/browser/open")
async def open_website_endpoint(req: BrowserOpenRequest) -> dict[str, Any]:
    return await browser_automation.open_website(
        target=req.target,
        target_mode=req.target_mode,
        tab_index=req.tab_index,
        allow_duplicate=req.allow_duplicate,
    )


@router.post("/browser/workspace")
async def google_workspace_endpoint(req: GoogleWorkspaceRequest) -> dict[str, Any]:
    return await browser_automation.google_workspace(
        service=req.service,
        action=req.action,
        query=req.query,
        date_hint=req.date_hint,
        target_mode=req.target_mode,
    )


@router.post("/browser/tabs/switch")
async def switch_browser_tab(req: BrowserTabTargetRequest) -> dict[str, Any]:
    return await browser_automation.switch_tab(req.target)


@router.post("/browser/tabs/close")
async def close_browser_tab(req: BrowserTabTargetRequest) -> dict[str, Any]:
    return await browser_automation.close_tab(req.target)


@router.post("/browser/tabs/pin")
async def pin_browser_tab(req: BrowserTabTargetRequest) -> dict[str, Any]:
    return await browser_automation.pin_tab(req.target, pin=req.pin)


@router.get("/browser/tabs/search")
async def search_browser_tabs(query: str) -> dict[str, Any]:
    return await browser_automation.search_tabs(query)


@router.post("/browser/tabs/organise")
async def organise_browser_tabs(deduplicate: bool = True) -> dict[str, Any]:
    return await browser_automation.organise_tabs(deduplicate=deduplicate)


@router.get("/browser/sites")
async def get_known_sites() -> dict[str, Any]:
    return list_known_sites()


@router.post("/browser/sites")
async def add_custom_site(req: SiteAliasRequest) -> dict[str, Any]:
    return save_custom_site_alias(req.alias, req.url)


@router.delete("/browser/sites/{alias}")
async def remove_custom_site(alias: str) -> dict[str, Any]:
    return delete_custom_site_alias(alias)


# ---- Universal Screen Control, Advanced Screenshots, Text Extraction, Recording, Intelligence & Privacy ----


class UniversalInteractRequest(BaseModel):
    target: str
    action: str = "click"
    value: Optional[str] = None
    window_title: Optional[str] = None
    ordinal: Optional[int] = None
    relative_to: Optional[str] = None
    verify: bool = True
    highlight: bool = True
    confirmed: bool = False


class UniversalWindowRequest(BaseModel):
    action: str
    target: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    x: Optional[int] = None
    y: Optional[int] = None
    confirmed: bool = False


class AdvancedScreenshotRequest(BaseModel):
    mode: str = "fullscreen"
    target_app: Optional[str] = None
    monitor_index: int = 1
    region: Optional[dict[str, int]] = None
    section: Optional[str] = None
    delay_sec: float = 0.0
    folder: Optional[str] = None
    filename: Optional[str] = None
    overwrite: bool = False


class TextExtractRequest(BaseModel):
    mode: str = "auto"
    target_app: Optional[str] = None
    region: Optional[dict[str, int]] = None
    section: Optional[str] = None
    copy_to_clipboard: bool = False
    export_format: Optional[str] = None
    export_name: Optional[str] = None


class RecordingStartRequest(BaseModel):
    mode: str = "fullscreen"
    target_app: Optional[str] = None
    monitor_index: int = 1
    region: Optional[dict[str, int]] = None
    fps: int = 15
    folder: Optional[str] = None


class ScreenAnalyzeRequest(BaseModel):
    question: str = "What am I looking at?"
    target_app: Optional[str] = None
    compare_previous: bool = False


class PrivacyExclusionRequest(BaseModel):
    pattern: str
    reason: str = "User excluded"


@router.get("/screen/windows")
async def api_screen_windows():
    from backend.computer.universal_control import universal_controller

    return {"ok": True, "windows": universal_controller.list_windows_z_order()}


@router.post("/screen/interact")
async def api_screen_interact(req: UniversalInteractRequest):
    from backend.computer.universal_control import universal_controller

    res = universal_controller.interact_element(
        target=req.target,
        action=req.action,
        value=req.value,
        window_title=req.window_title,
        ordinal=req.ordinal,
        relative_to=req.relative_to,
        verify=req.verify,
        highlight=req.highlight,
        confirmed=req.confirmed,
    )
    await ws_manager.broadcast(
        {
            "type": "activity",
            "kind": "screen_control",
            "title": f"{req.action.replace('_', ' ').title()}: {req.target}",
            "detail": res.get("window") or res.get("error") or "",
            "data": res,
        }
    )
    return res


@router.post("/screen/window")
async def api_screen_window(req: UniversalWindowRequest):
    from backend.computer.universal_control import universal_controller

    res = universal_controller.manage_window(
        action=req.action,
        target=req.target,
        width=req.width,
        height=req.height,
        x=req.x,
        y=req.y,
        confirmed=req.confirmed,
    )
    await ws_manager.broadcast(
        {
            "type": "activity",
            "kind": "screen_control",
            "title": f"Window {req.action}: {res.get('window') or req.target or 'Active'}",
            "detail": res.get("process_name") or res.get("error") or "",
        }
    )
    return res


@router.post("/screen/undo")
async def api_screen_undo():
    from backend.computer.universal_control import universal_controller

    return universal_controller.undo_last_action()


@router.post("/screenshots/capture")
async def api_screenshots_capture(req: AdvancedScreenshotRequest):
    from backend.computer.screenshots import screenshot_manager

    if req.mode == "full_page":
        res = await screenshot_manager.capture_full_page_browser(folder=req.folder, filename=req.filename)
    else:
        res = screenshot_manager.capture(
            mode=req.mode,
            target_app=req.target_app,
            monitor_index=req.monitor_index,
            region=req.region,
            section=req.section,
            delay_sec=req.delay_sec,
            folder=req.folder,
            filename=req.filename,
            overwrite=req.overwrite,
            include_thumbnail=True,
        )
    if res.get("ok"):
        await ws_manager.broadcast(
            {
                "type": "activity",
                "kind": "screenshot",
                "title": f"Screenshot captured ({res.get('mode')})",
                "detail": res.get("filename") or "",
                "data": {
                    "id": res.get("id"),
                    "file_path": res.get("file_path"),
                    "filename": res.get("filename"),
                    "window_title": res.get("window_title"),
                    "thumbnail_data_url": res.get("thumbnail_data_url"),
                },
            }
        )
    return res


@router.get("/screenshots")
async def api_screenshots_list(limit: int = 10, query: str = "", date_filter: str = "", thumbnails: bool = False):
    from backend.computer.screenshots import screenshot_manager

    return {
        "ok": True,
        "screenshots": screenshot_manager.list_screenshots(
            limit=limit, query=query, date_filter=date_filter, include_thumbnails=thumbnails
        ),
    }


@router.post("/screenshots/open")
async def api_screenshots_open(target: str = "latest"):
    from backend.computer.screenshots import screenshot_manager

    return screenshot_manager.open_screenshot(target=target)


@router.post("/screenshots/compare")
async def api_screenshots_compare(first: Optional[str] = None, second: Optional[str] = None):
    from backend.computer.screenshots import screenshot_manager

    return screenshot_manager.compare_screenshots(first=first, second=second)


@router.post("/screen/extract-text")
async def api_screen_extract_text(req: TextExtractRequest):
    from backend.computer.text_extract import screen_text_extractor

    res = await screen_text_extractor.extract(
        mode=req.mode,
        target_app=req.target_app,
        region=req.region,
        section=req.section,
        copy_to_clipboard=req.copy_to_clipboard,
        export_format=req.export_format,
        export_name=req.export_name,
    )
    if res.get("ok"):
        await ws_manager.broadcast(
            {
                "type": "activity",
                "kind": "text_extract",
                "title": f"Extracted text ({res.get('source')})",
                "detail": f"{res.get('char_count', 0)} chars from {res.get('window') or 'Screen'}",
                "data": {
                    "preview": res.get("preview", ""),
                    "source": res.get("source"),
                    "window": res.get("window"),
                    "copied_to_clipboard": res.get("copied_to_clipboard", False),
                },
            }
        )
    return res


@router.get("/recording/status")
async def api_recording_status():
    from backend.computer.recorder import screen_recorder

    return screen_recorder.get_status()


@router.post("/recording/start")
async def api_recording_start(req: RecordingStartRequest):
    from backend.computer.recorder import screen_recorder

    res = screen_recorder.start_recording(
        mode=req.mode,
        target_app=req.target_app,
        monitor_index=req.monitor_index,
        region=req.region,
        fps=req.fps,
        folder=req.folder,
    )
    await ws_manager.broadcast({"type": "recording_status", "recording": res})
    return res


@router.post("/recording/pause")
async def api_recording_pause():
    from backend.computer.recorder import screen_recorder

    res = screen_recorder.pause_recording()
    await ws_manager.broadcast({"type": "recording_status", "recording": res})
    return res


@router.post("/recording/resume")
async def api_recording_resume():
    from backend.computer.recorder import screen_recorder

    res = screen_recorder.resume_recording()
    await ws_manager.broadcast({"type": "recording_status", "recording": res})
    return res


@router.post("/recording/stop")
async def api_recording_stop():
    from backend.computer.recorder import screen_recorder

    res = screen_recorder.stop_recording()
    await ws_manager.broadcast({"type": "recording_status", "recording": screen_recorder.get_status()})
    return res


@router.get("/recording/list")
async def api_recording_list(limit: int = 10):
    from backend.computer.recorder import screen_recorder

    return {"ok": True, "recordings": screen_recorder.list_recordings(limit=limit)}


@router.post("/screen/analyze")
async def api_screen_analyze(req: ScreenAnalyzeRequest):
    from backend.computer.intelligence import screen_intelligence

    return await screen_intelligence.analyze(
        question=req.question,
        target_app=req.target_app,
        compare_previous=req.compare_previous,
    )


@router.get("/screen/history")
async def api_screen_history(query: str = "", action_type: str = "", limit: int = 30):
    from backend.computer.privacy_history import screen_privacy_history

    return {"ok": True, "history": screen_privacy_history.search_history(query=query, action_type=action_type, limit=limit)}


@router.get("/screen/privacy")
async def api_screen_privacy_list():
    from backend.computer.privacy_history import screen_privacy_history

    return {"ok": True, "exclusions": screen_privacy_history.list_exclusions()}


@router.post("/screen/privacy")
async def api_screen_privacy_add(req: PrivacyExclusionRequest):
    from backend.computer.privacy_history import screen_privacy_history

    return screen_privacy_history.add_exclusion(req.pattern, req.reason)


@router.delete("/screen/privacy")
async def api_screen_privacy_delete(pattern: str):
    from backend.computer.privacy_history import screen_privacy_history

    return screen_privacy_history.remove_exclusion(pattern)


# ---- Antigravity CLI PowerShell Session & UCL Moodle Automation ----

class AgyStartRequest(BaseModel):
    working_dir: str = ""


class AgyPromptRequest(BaseModel):
    prompt: str
    working_dir: str = ""
    require_confirmation: bool = True


class MoodleDownloadRequest(BaseModel):
    module_query: str
    week: Optional[int] = None
    material_types: Optional[list[str]] = None
    download: bool = True
    dest_folder: str = ""


@router.get("/antigravity/status")
async def api_agy_status() -> dict[str, Any]:
    from backend.computer.agy_session import agy_session_manager

    return agy_session_manager.get_status()


@router.post("/antigravity/start")
async def api_agy_start(req: AgyStartRequest) -> dict[str, Any]:
    from backend.computer.agy_session import agy_session_manager

    return await asyncio.to_thread(agy_session_manager.start_session, req.working_dir)


@router.post("/antigravity/prompt")
async def api_agy_prompt(req: AgyPromptRequest) -> dict[str, Any]:
    from backend.computer.agy_session import agy_session_manager

    return await agy_session_manager.send_prompt(
        prompt=req.prompt,
        working_dir=req.working_dir,
        require_confirmation=req.require_confirmation,
    )


@router.get("/moodle/modules")
async def api_moodle_modules() -> dict[str, Any]:
    from backend.computer.moodle import moodle_automation

    return await moodle_automation.list_modules()


@router.post("/moodle/download")
async def api_moodle_download(req: MoodleDownloadRequest) -> dict[str, Any]:
    from backend.computer.moodle import moodle_automation

    return await moodle_automation.open_module_and_download(
        module_query=req.module_query,
        week=req.week,
        material_types=req.material_types,
        download=req.download,
        dest_folder=req.dest_folder,
    )
