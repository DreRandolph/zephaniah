"""Central configuration loader for Zephaniah."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
CONFIG_DIR = BACKEND_DIR / "config"


class ZephaniahSettings(BaseSettings):
    """Typed environment settings with sensible zero-config local defaults."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    # Intelligence & Voice
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    live_model: str = Field(default="auto", alias="ZEPHANIAH_LIVE_MODEL")
    reasoning_model: str = Field(default="auto", alias="ZEPHANIAH_REASONING_MODEL")
    live_audio_model: str = Field(default="gemini-4-live", alias="ZEPHANIAH_LIVE_AUDIO_MODEL")
    embedding_model: str = Field(default="gemini-embedding-2", alias="ZEPHANIAH_EMBEDDING_MODEL")
    voice_name: str = Field(default="Fenrir", alias="ZEPHANIAH_VOICE_NAME")

    # Server
    host: str = Field(default="127.0.0.1", alias="ZEPHANIAH_HOST")
    port: int = Field(default=8420, alias="ZEPHANIAH_PORT")
    cors_origins_raw: str = Field(
        default="http://localhost:5173,http://127.0.0.1:5173,tauri://localhost,http://tauri.localhost",
        alias="ZEPHANIAH_CORS_ORIGINS",
    )
    log_level: str = Field(default="INFO", alias="ZEPHANIAH_LOG_LEVEL")

    # Memory & Persistence
    memory_backend: str = Field(default="sqlite", alias="ZEPHANIAH_MEMORY_BACKEND")
    sqlite_path: str = Field(
        default=str(PROJECT_ROOT / "data" / "zephaniah.db"),
        alias="ZEPHANIAH_SQLITE_PATH",
    )
    redis_url: str = Field(default="", alias="REDIS_URL")
    supabase_url: str = Field(default="", alias="SUPABASE_URL")
    supabase_key: str = Field(default="", alias="SUPABASE_KEY")
    database_url: str = Field(default="", alias="DATABASE_URL")
    mongodb_uri: str = Field(default="", alias="MONGODB_URI")
    mongodb_db_name: str = Field(default="zephaniah", alias="MONGODB_DB_NAME")

    # Wake word & Audio
    audio_enabled: bool = Field(default=False, alias="ZEPHANIAH_AUDIO_ENABLED")
    wakeword_engine: str = Field(default="browser", alias="ZEPHANIAH_WAKEWORD_ENGINE")
    wakeword_name: str = Field(default="zephaniah", alias="ZEPHANIAH_WAKEWORD_NAME")
    wakeword_model_path: str = Field(
        default=str(PROJECT_ROOT / "models" / "zephaniah.onnx"),
        alias="ZEPHANIAH_WAKEWORD_MODEL_PATH",
    )
    wakeword_threshold: float = Field(default=0.55, alias="ZEPHANIAH_WAKEWORD_THRESHOLD")
    picovoice_access_key: str = Field(default="", alias="PICOVOICE_ACCESS_KEY")
    porcupine_keyword_path: str = Field(
        default=str(PROJECT_ROOT / "models" / "zephaniah_windows.ppn"),
        alias="ZEPHANIAH_PORCUPINE_KEYWORD_PATH",
    )
    whisper_model: str = Field(default="tiny.en", alias="ZEPHANIAH_WHISPER_MODEL")
    vad_aggressiveness: int = Field(default=2, alias="ZEPHANIAH_VAD_AGGRESSIVENESS")
    vad_energy_threshold: float = Field(default=0.025, alias="ZEPHANIAH_VAD_ENERGY_THRESHOLD")
    sample_rate: int = Field(default=16000, alias="ZEPHANIAH_SAMPLE_RATE")

    # Proactive Daemons
    daemons_enabled: bool = Field(default=True, alias="ZEPHANIAH_DAEMONS_ENABLED")
    workspace_poll_minutes: int = Field(default=5, alias="ZEPHANIAH_WORKSPACE_POLL_MINUTES")
    schedule_poll_minutes: int = Field(default=15, alias="ZEPHANIAH_SCHEDULE_POLL_MINUTES")
    debrief_hour: int = Field(default=20, alias="ZEPHANIAH_DEBRIEF_HOUR")
    debrief_minute: int = Field(default=0, alias="ZEPHANIAH_DEBRIEF_MINUTE")
    timezone: str = Field(default="UTC", alias="ZEPHANIAH_TIMEZONE")

    # Optional Integrations
    github_token: str = Field(default="", alias="GITHUB_TOKEN")
    google_calendar_credentials_path: str = Field(
        default="", alias="GOOGLE_CALENDAR_CREDENTIALS_PATH"
    )
    google_calendar_id: str = Field(default="primary", alias="GOOGLE_CALENDAR_ID")
    openweather_api_key: str = Field(default="", alias="OPENWEATHER_API_KEY")
    default_location: str = Field(default="San Francisco, US", alias="ZEPHANIAH_DEFAULT_LOCATION")
    webhook_secret: str = Field(default="", alias="ZEPHANIAH_WEBHOOK_SECRET")

    # Security
    approval_timeout_seconds: int = Field(
        default=120, alias="ZEPHANIAH_APPROVAL_TIMEOUT_SECONDS"
    )
    allowed_workspaces_raw: str = Field(default=".", alias="ZEPHANIAH_ALLOWED_WORKSPACES")
    user_context_file: str = Field(default="", alias="ZEPHANIAH_USER_CONTEXT_FILE")

    @property
    def cors_origins(self) -> List[str]:
        return [o.strip() for o in self.cors_origins_raw.split(",") if o.strip()]

    @property
    def allowed_workspaces(self) -> List[Path]:
        paths: List[Path] = []
        for raw in self.allowed_workspaces_raw.split(","):
            raw = raw.strip()
            if not raw:
                continue
            p = Path(raw)
            if not p.is_absolute():
                p = (PROJECT_ROOT / p).resolve()
            else:
                p = p.resolve()
            paths.append(p)
        return paths

    @property
    def persona_path(self) -> Path:
        return CONFIG_DIR / "persona.md"

    @property
    def user_context_path(self) -> Path:
        if self.user_context_file:
            return Path(self.user_context_file)
        return CONFIG_DIR / "user_context.md"

    @property
    def permissions_path(self) -> Path:
        return CONFIG_DIR / "permissions.yaml"

    @property
    def resolved_sqlite_path(self) -> Path:
        p = Path(self.sqlite_path)
        if not p.is_absolute():
            p = (PROJECT_ROOT / p).resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        return p


@lru_cache(maxsize=1)
def get_settings() -> ZephaniahSettings:
    return ZephaniahSettings()
