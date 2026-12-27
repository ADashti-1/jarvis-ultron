"""Central configuration for JARVIS / ULTRON."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
LOGS_DIR = ROOT_DIR / "logs"
CONFIG_DIR = ROOT_DIR / "config"

DATA_DIR.mkdir(parents=True, exist_ok=True)
LOGS_DIR.mkdir(parents=True, exist_ok=True)


class JarvisSettings(BaseSettings):
    """Application settings loaded from environment and .env file."""

    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Server (localhost-only by default for security)
    jarvis_host: str = Field(default="127.0.0.1", alias="JARVIS_HOST")
    jarvis_port: int = Field(default=8765, alias="JARVIS_PORT")

    # Paths
    workspace_dir: str = Field(
        default_factory=lambda: str(Path.home()),
        alias="JARVIS_WORKSPACE_DIR",
    )
    downloads_dir: str = Field(
        default_factory=lambda: str(Path.home() / "Downloads"),
        alias="JARVIS_DOWNLOADS_DIR",
    )
    db_path: str = Field(
        default_factory=lambda: str(DATA_DIR / "jarvis.db"),
        alias="JARVIS_DB_PATH",
    )
    vault_path: str = Field(
        default_factory=lambda: str(DATA_DIR / "vault.enc"),
        alias="JARVIS_VAULT_PATH",
    )

    # Local AI (Ollama)
    ollama_base_url: str = Field(
        default="http://127.0.0.1:11434",
        alias="OLLAMA_BASE_URL",
    )
    ollama_default_model: str = Field(
        default="qwen2.5:7b-instruct-q4_K_M",
        alias="OLLAMA_DEFAULT_MODEL",
    )

    # OpenVINO / Intel NPU
    openvino_preferred_device: str = Field(
        default="AUTO",
        alias="OPENVINO_PREFERRED_DEVICE",
    )
    openvino_models_dir: str = Field(
        default_factory=lambda: str(ROOT_DIR / "models" / "openvino"),
        alias="OPENVINO_MODELS_DIR",
    )

    # Cloud AI (Independent Gemini API - never uses Antigravity credentials)
    cloud_ai_enabled: bool = Field(default=False, alias="CLOUD_AI_ENABLED")
    gemini_model: str = Field(default="gemini-2.5-flash", alias="GEMINI_MODEL")

    # Voice
    wake_word: str = Field(default="hey jarvis", alias="WAKE_WORD")
    voice_stt_engine: str = Field(default="faster-whisper", alias="VOICE_STT_ENGINE")
    voice_tts_engine: str = Field(default="sapi5", alias="VOICE_TTS_ENGINE")
    voice_speaking_rate: int = Field(default=175, alias="VOICE_SPEAKING_RATE")
    voice_name: str = Field(default="", alias="VOICE_NAME")
    continuous_conversation: bool = Field(default=False, alias="CONTINUOUS_CONVERSATION")

    # Security & Safety
    autonomous_email_send: bool = Field(default=False, alias="AUTONOMOUS_EMAIL_SEND")
    require_confirmation_for_destructive: bool = Field(
        default=True, alias="REQUIRE_CONFIRMATION_FOR_DESTRUCTIVE"
    )
    memory_enabled: bool = Field(default=True, alias="MEMORY_ENABLED")
    battery_saver_mode: bool = Field(default=False, alias="BATTERY_SAVER_MODE")
    telemetry_interval_sec: float = Field(default=2.0, alias="TELEMETRY_INTERVAL_SEC")

    # Permission defaults
    permission_read_only: bool = True
    permission_app_control: bool = True
    permission_file_modify: bool = True
    permission_communications: bool = True
    permission_admin: bool = False

    def resolved_workspace(self) -> Path:
        p = Path(self.workspace_dir).expanduser() if self.workspace_dir else Path.home()
        return p.resolve()

    def resolved_downloads(self) -> Path:
        p = (
            Path(self.downloads_dir).expanduser()
            if self.downloads_dir
            else Path.home() / "Downloads"
        )
        p.mkdir(parents=True, exist_ok=True)
        return p.resolve()


settings = JarvisSettings()
