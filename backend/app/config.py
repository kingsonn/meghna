"""Runtime configuration. Every secret is read from the environment, never from the client."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPO_ROOT / "supabase" / "migrations" / "0001_init.sql"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+psycopg2://postgres:postgres@localhost:5432/meghna"
    demo_shop_slug: str = "meghna-kirana"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000,http://localhost:5173,http://127.0.0.1:5173"

    # Provider selection. "auto" is the shipped default: the router picks a real free-tier model for
    # each task, and only falls back to the deterministic mock when no key is present at all.
    reasoning_provider: str = "auto"
    speech_provider: str = "auto"
    # "" (auto) uses gemini_vision when a Gemini key is set, otherwise the offline mock reader.
    inference_provider: str = ""

    gemini_api_key: str = ""
    gemini_text_model: str = "gemini-3.5-flash-lite"
    gemini_vision_model: str = "gemini-3.5-flash-lite"

    groq_api_key: str = ""
    groq_text_model: str = "openai/gpt-oss-120b"
    groq_speech_model: str = "whisper-large-v3-turbo"

    cerebras_api_key: str = ""
    cerebras_text_model: str = "llama-3.3-70b"

    # Sarvam Saarika reads Hinglish and Marathi as spoken; preferred over Whisper when the key is set.
    sarvam_api_key: str = ""
    sarvam_speech_model: str = "saaras:v4"

    provider_timeout_seconds: float = 10.0
    provider_max_attempts: int = 3
    provider_retry_backoff_seconds: float = 0.5
    session_ttl_minutes: int = 60
    max_turn_history: int = 12
    # Redis is the agent's working memory (setup scratchpad, last exchange). Empty url = in-process.
    redis_url: str = "redis://localhost:6379/0"
    memory_backend: str = "supabase"
    memory_ttl_minutes: int = 180
    setup_batch_max: int = 20
    log_level: str = "INFO"

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
