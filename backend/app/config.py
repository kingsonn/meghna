"""Runtime configuration. Every secret is read from the environment, never from the client."""

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPO_ROOT / "supabase" / "migrations" / "0001_init.sql"

# A timeout shorter than the provider's measured tail removes that model from every turn instead of
# speeding the turn up. These are the floors `Settings` clamps to, so no stale `.env` can do it.
PROVIDER_TIMEOUT_FLOOR = 10.0
PLAN_DEADLINE_FLOOR = 15.0
VISION_TIMEOUT_FLOOR = 15.0


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+psycopg2://postgres:postgres@localhost:5432/meghna"
    demo_shop_slug: str = "meghna-kirana"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000,http://localhost:5173,http://127.0.0.1:5173"

    # A pooled connection is cheap to keep and expensive to re-check (one round trip each). Recycle
    # before the server idle timeout closes it server-side.
    db_pool_recycle_seconds: int = 300
    # Supabase's session pooler admits 15 clients for the whole project, so one process must never
    # reserve all of them: at 10 + 20 a single revision could, and the next revision to start died at
    # startup with EMAXCONNSESSION while the old one was still draining. Two overlapping revisions
    # (a rolling deploy) now fit in 12 with room for the pooler's own clients.
    db_pool_size: int = 4
    db_max_overflow: int = 2
    # How long a read-mostly answer (today's totals, setup state, hot audio) is reused in process.
    turn_cache_seconds: int = 60

    # Provider selection. "auto" is the shipped default: the router picks a real model for each task,
    # and only falls back to the deterministic mock when no key is present at all.
    reasoning_provider: str = "auto"
    speech_provider: str = "auto"
    # "" (auto) uses the Azure/cerebras vision model when its key is set, otherwise the mock reader.
    inference_provider: str = ""

    # Which chat provider answers first. Azure serves gpt-6-luna and Cerebras gpt-oss-120b, so the
    # two are swapped by editing this one value: "azure,cerebras" or "cerebras,azure". Measured on
    # a real shop turn, Azure answers in ~2 s and Cerebras in ~0.4 s, so Cerebras first is the
    # lower-latency choice.
    llm_priority: str = "azure,cerebras"

    # Azure OpenAI / Foundry over its OpenAI-compatible v1 surface: {endpoint}/openai/v1/chat/completions.
    azure_api_key: str = ""
    azure_text_endpoint: str = ""
    azure_text_deployment: str = "gpt-6-luna"
    # The camera reads with `azure_text_deployment` too — one Azure model, one quota, one place to
    # change it. The vision endpoint is only a fallback for a host that set no text endpoint.
    azure_vision_endpoint: str = ""

    # Memory recall finds a saved fact by meaning, not only by the words it was said with, so each
    # note carries an embedding. `auto` uses Azure when its key and an endpoint exist, `hashing` is
    # a language-agnostic stand-in for tests and a machine with no key, `none` keeps keyword search
    # only. The deployment is an embedding model, never the chat one.
    embedding_provider: str = "auto"
    azure_embedding_deployment: str = ""
    embedding_model_dir: str = ""
    embedding_allow_download: bool = True
    embedding_timeout_seconds: float = 12.0

    # What a model refused (its token-cap name, its temperature) is remembered here so a restarted
    # process does not pay the two refused round trips again. Empty means ~/.cache/meghna.
    provider_learned_path: str = ""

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

    # Azure answers gpt-6-luna plans in 2.5-5 s, with single turns reaching 13.1 s and 23.5 s; 4 s
    # cut every slow turn off and silently handed it to the fallback. The floors below exist for
    # exactly that: an old .env carrying the 4 s default made the paid model unreachable while the
    # code said 25 s.
    provider_timeout_seconds: float = 25.0
    # One try per model, then the next model at once. A retry on the same model spends the owner's
    # patience on a provider that has already answered slowly once; the fallback is usually faster.
    # A throttle is the exception: `providers/http.py` spends one extra try on it, spaced by
    # Retry-After, because that wait is the provider saying when it will answer.
    provider_max_attempts: int = 1
    # The planner reasons before it answers (gpt-6-luna on Azure), so a plan's cap covers reasoning
    # tokens plus the JSON.
    plan_max_tokens: int = 700
    # Reasoning tokens are decoded before the first word, so in a voice turn they are silence the
    # owner hears. `none` is what Microsoft documents for latency-critical work such as voice, and it
    # is what the planner now uses too: on the 50-case suite `none` cut p90 from 7.0 s to 4.1 s and
    # p99 from 22.4 s to 6.0 s for one conversation out of 46. One value per task, so a provider that
    # refuses the field is adapted per model rather than by name.
    reasoning_effort_quick: str = "none"
    reasoning_effort_plan: str = "none"
    reasoning_effort_vision: str = "none"
    # A camera read is one image and one object; a shelf photo can be a longer list than a plan.
    # A shelf read returns ~360 tokens of JSON; 900 let a confused model ramble for seconds longer.
    vision_max_tokens: int = 600
    # gpt-6-luna reads a shelf photo in 8-13 s (it reasons first, ~500 output tokens), against 4.3 s
    # for the gpt-4.1-mini this replaced. One attempt gets this much, and the whole read (all models)
    # gets `vision_total_seconds`: a phone photo once spent 50 s across two models tried twice, and
    # the owner re-asked by hand because silence looked like a dead app.
    vision_timeout_seconds: float = 15.0
    vision_total_seconds: float = 20.0
    provider_retry_backoff_seconds: float = 0.5
    # Wall clock for the whole plan stage (all models together). Past this the turn answers with an
    # apology instead of stalling the voice. Two models at up to 25 s each do not fit in less.
    plan_deadline_seconds: float = 30.0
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

    # The supplier channel: "email" sends every purchase order to `supplier_order_email`; "whatsapp"
    # is kept for a later move back and is never chosen by default. WhatsApp stays wired but idle.
    supplier_channel: str = "email"
    # SMTP for supplier order mail. With no host the mailer writes the whole message to the log and
    # the order is marked as logged, so an order is never lost waiting for credentials.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_starttls: bool = True
    smtp_timeout_seconds: float = 15.0
    # Every supplier order goes here, whatever supplier it is for: one inbox for the shop's orders.
    supplier_order_email: str = Field(
        "", validation_alias=AliasChoices("SUPPLIER_ORDER_EMAIL", "ORDER_EMAIL_TO")
    )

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

    @model_validator(mode="after")
    def _floor_timeouts(self) -> "Settings":
        """A timeout under the provider's measured tail does not shorten a turn, it removes a model.

        Left unclamped, a `.env` copied from an older `.env.example` still carries 4 s and every
        Azure turn is abandoned just before its answer lands, so the owner is always served by the
        fallback and the paid model looks switched off.
        """
        self.provider_timeout_seconds = max(self.provider_timeout_seconds, PROVIDER_TIMEOUT_FLOOR)
        self.plan_deadline_seconds = max(self.plan_deadline_seconds, PLAN_DEADLINE_FLOOR)
        self.vision_timeout_seconds = max(self.vision_timeout_seconds, VISION_TIMEOUT_FLOOR)
        # The whole read has to leave room for at least one attempt, or the camera never answers.
        self.vision_total_seconds = max(self.vision_total_seconds, self.vision_timeout_seconds)
        return self

    def effort_for(self, task: str) -> str:
        """The reasoning effort a task's call asks for; an unknown task plans like the planner."""
        return {
            "quick": self.reasoning_effort_quick,
            "plan": self.reasoning_effort_plan,
            "vision": self.reasoning_effort_vision,
        }.get(task, self.reasoning_effort_plan)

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
