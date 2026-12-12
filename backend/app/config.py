"""Application settings, loaded from environment variables / `.env`.

Secrets are typed as `SecretStr` so they never appear in logs or reprs by accident.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/config.py -> project root is two levels above `app`
PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- storage ---
    data_dir: Path = PROJECT_ROOT / "data"
    database_url: str | None = None  # default: sqlite file inside data_dir

    # --- credentials (server-side only, never sent to the frontend) ---
    youtube_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None  # used from Phase 3

    # --- ingestion behaviour ---
    transcript_languages: str = "tr,en"  # priority order, comma separated
    fetch_delay_seconds: float = 1.5  # politeness delay between YouTube requests
    network_retries: int = 3
    max_channel_videos: int = 50
    max_upload_mb: int = 5
    start_worker: bool = True  # tests disable the background thread

    log_level: str = "INFO"

    @property
    def language_list(self) -> list[str]:
        return [c.strip().lower() for c in self.transcript_languages.split(",") if c.strip()]

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{(self.data_dir / 'app.db').as_posix()}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
