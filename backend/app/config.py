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

    # A pooled connection is cheap to keep and expensive to re-check (one round trip each). Recycle
    # before the server idle timeout closes it server-side.
    db_pool_recycle_seconds: int = 300
    db_pool_size: int = 10
    db_max_overflow: int = 20
    # How long a read-mostly answer (today's totals, setup state, hot audio) is reused in process.
    turn_cache_seconds: int = 60

    # Provider selection. "auto" is the shipped default: the router picks a real model for each task,
    # and only falls back to the deterministic mock when no key is present at all.
    reasoning_provider: str = "auto"
    speech_provider: str = "auto"
    # "" (auto) uses the Azure/cerebras vision model when its key is set, otherwise the mock reader.
    inference_provider: str = ""

    # Which chat provider answers first. Both serve gpt-oss-120b for planning, so the two are swapped
    # by editing this one value: "azure,cerebras" or "cerebras,azure". Measured on a real shop turn,
    # Azure answers in ~2.2 s and Cerebras in ~0.4 s, so Cerebras first is the lower-latency choice.
    llm_priority: str = "azure,cerebras"

    # Azure OpenAI / Foundry over its OpenAI-compatible v1 surface: {endpoint}/openai/v1/chat/completions.
    azure_api_key: str = ""
    azure_text_endpoint: str = ""
    azure_text_deployment: str = "gpt-oss-120b"
    # The camera model, addressed by deployment name. Leave the endpoint empty to reuse the text one.
    azure_vision_endpoint: str = ""
    azure_vision_deployment: str = "vision"

    cerebras_api_key: str = ""
    cerebras_text_model: str = "gpt-oss-120b"
    cerebras_vision_model: str = "qwen-3.8-27b"

    # Sarvam Saarika reads Hinglish and Marathi as spoken; preferred over Whisper when the key is set.
    sarvam_api_key: str = ""
    sarvam_speech_model: str = "saaras:v4"
    # The reply voice, and whether the browser uses the Pipecat pipeline ("pipecat") or the old
    # in-browser Web Speech loop ("browser"). Pipecat is primary; the browser path is the fallback.
    sarvam_tts_model: str = "bulbul:v4-flash"
    # bulbul v4 names its voices per language, so each language speaks in its own voice.
    sarvam_tts_speaker: str = "kavya_hi_conversational"
    sarvam_tts_speakers: str = "hi=kavya_hi_conversational,mr=ishita_mr_conversational,en=simran_enhi_customer"
    voice_pipeline: str = "pipecat"
    # Silero's stop window: how much silence ends a turn. Lower is snappier and cuts a slow talker.
    voice_stop_secs: float = 0.4
    # A turn still unanswered after this long says "ठीक है।" from disk; 0 turns the ack off.
    voice_ack_delay_secs: float = 0.35
    voice_latency_target_ms: int = 1200

    provider_timeout_seconds: float = 4.0
    # One try per model, then the next model at once. A retry on the same model spends the owner's
    # patience on a provider that has already answered slowly once; the fallback is usually faster.
    # A throttle is the exception: `providers/http.py` spends one extra try on it, spaced by
    # Retry-After, because that wait is the provider saying when it will answer.
    provider_max_attempts: int = 1
    # gpt-oss reasons before it answers, so a plan's cap covers reasoning tokens plus the JSON.
    plan_max_tokens: int = 700
    # A camera read is one image and one object; a shelf photo can be a longer list than a plan.
    vision_max_tokens: int = 900
    vision_timeout_seconds: float = 15.0
    provider_retry_backoff_seconds: float = 0.5
    # Wall clock for the whole plan stage (all models together). Past this the turn answers with an
    # apology instead of stalling the voice.
    plan_deadline_seconds: float = 6.0
    session_ttl_minutes: int = 60
    max_turn_history: int = 12
    # Redis is the agent's working memory (setup scratchpad, last exchange). Empty url = in-process.
    redis_url: str = "redis://localhost:6379/0"
    memory_backend: str = "supabase"
    memory_ttl_minutes: int = 180
    setup_batch_max: int = 20
    # How long a simulated supplier takes to answer a purchase order. Tests set 0.
    supplier_reply_delay_seconds: int = 30
    # Layer 3 runs on a thread inside the API process, so one command serves the whole prototype.
    # Set BACKOFFICE_WORKER=false to run it separately (`python3 -m app.backoffice.worker`) or in tests.
    backoffice_worker: bool = True
    backoffice_tick_seconds: int = 15
    # The morning brief is queued once a day, after this hour in India time.
    brief_hour_ist: int = 8
    log_level: str = "INFO"

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    def tts_speaker(self, language: str | None) -> str:
        """The bulbul voice for a language, falling back to the single configured speaker."""
        for pair in self.sarvam_tts_speakers.split(","):
            code, _, speaker = pair.partition("=")
            if speaker.strip() and code.strip() == (language or "").strip():
                return speaker.strip()
        return self.sarvam_tts_speaker


@lru_cache
def get_settings() -> Settings:
    return Settings()
