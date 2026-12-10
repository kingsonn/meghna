"""Runtime configuration. Every secret is read from the environment, never from the client."""

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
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

    # Memory recall finds a saved fact by meaning, not only by the words it was said with, so each
    # note carries an embedding. `auto` uses Azure when its key and an endpoint exist, `hashing` is
    # a language-agnostic stand-in for tests and a machine with no key, `none` keeps keyword search
    # only. The deployment is an embedding model, never the chat one.
    embedding_provider: str = "auto"
    azure_embedding_deployment: str = ""
    embedding_model_dir: str = ""
    embedding_allow_download: bool = True
    embedding_timeout_seconds: float = 12.0

    cerebras_api_key: str = ""
    cerebras_text_model: str = "gpt-oss-120b"
    cerebras_vision_model: str = "qwen-3.8-27b"

    # Sarvam Saarika reads Hinglish and Marathi as spoken; preferred over Whisper when the key is set.
    sarvam_api_key: str = ""
    sarvam_speech_model: str = "saaras:v4"
    # Supplier messages arrive in the supplier's language; this turns them into the owner's.
    sarvam_translate_model: str = "sarvam-translate:v1"
    sarvam_timeout_seconds: float = 20.0
    # The reply voice, and whether the browser uses the Pipecat pipeline ("pipecat") or the old
    # in-browser Web Speech loop ("browser"). Pipecat is primary; the browser path is the fallback.
    sarvam_tts_model: str = "bulbul:v4-flash"
    # bulbul v4 names its voices per language, so each language speaks in its own voice.
    sarvam_tts_speaker: str = "kavya_hi_conversational"
    sarvam_tts_speakers: str = "hi=kavya_hi_conversational,mr=ishita_mr_conversational,en=simran_enhi_customer"
    voice_pipeline: str = "pipecat"
    # Silero's stop window: how much silence ends a turn. Lower is snappier and cuts a slow talker.
    voice_stop_secs: float = 0.4
    voice_latency_target_ms: int = 1200

    # Azure answers gpt-oss plans in 1.5-3.4 s observed; 4 s killed slow turns and starved the
    # fallback. 10 s only bites a stalled provider — normal turns never wait this long.
    provider_timeout_seconds: float = 10.0
    # One try per model, then the next model at once. A retry on the same model spends the owner's
    # patience on a provider that has already answered slowly once; the fallback is usually faster.
    # A throttle is the exception: `providers/http.py` spends one extra try on it, spaced by
    # Retry-After, because that wait is the provider saying when it will answer.
    provider_max_attempts: int = 1
    # gpt-oss reasons before it answers, so a plan's cap covers reasoning tokens plus the JSON.
    plan_max_tokens: int = 700
    # A camera read is one image and one object; a shelf photo can be a longer list than a plan.
    # A shelf read returns ~360 tokens of JSON; 900 let a confused model ramble for seconds longer.
    vision_max_tokens: int = 600
    vision_timeout_seconds: float = 15.0
    provider_retry_backoff_seconds: float = 0.5
    # Wall clock for the whole plan stage (all models together). Past this the turn answers with an
    # apology instead of stalling the voice. Two models at up to ~10 s each used to fit in 6 s,
    # which meant a slow first answer left the fallback no time at all.
    plan_deadline_seconds: float = 15.0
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

    # WhatsApp Cloud API (Meta): the supplier channel. The token and the business number live on the
    # host, never in the repo. With no token the outbox still records what it would have sent, so a
    # shop without WhatsApp configured loses no order; the dispatcher reports `skipped`.
    whatsapp_token: str = Field("", validation_alias=AliasChoices("WHATSAPP_TOKEN", "WHATSAPP_ACCESS_TOKEN"))
    whatsapp_phone_number_id: str = ""
    # The string Meta's "Verify and save" sends back; must match this exactly.
    whatsapp_verify_token: str = "meghna-supplier-inbox"
    # Meta signs every webhook body with this (App settings > Basic > App secret). Empty means the
    # signature check is skipped, which is only acceptable on a local machine.
    whatsapp_app_secret: str = ""
    whatsapp_api_version: str = "v23.0"
    whatsapp_timeout_seconds: float = 10.0
    # A supplier's bill photo is a few hundred KB; this is the ceiling before it is refused.
    whatsapp_media_max_bytes: int = 16_000_000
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
