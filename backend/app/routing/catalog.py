"""Model routing: which free-tier model answers which task, and what that costs.

One catalogue, one router. The orchestrator never picks a model by name; it asks for a task
("plan", "quick", "vision", "speech") and the router answers with an ordered candidate list that
respects each free tier's daily call/token allowance and credit budget, falling back on failure.
"""

from dataclasses import dataclass

from app.config import Settings


@dataclass(frozen=True)
class ModelSpec:
    key: str
    provider: str
    model: str
    label: str
    tasks: tuple[str, ...]
    weight: float
    calls_per_day: int
    tokens_per_day: int
    credit_budget: int
    typical_latency_ms: int
    note: str


# Free-tier allowances, kept conservative on purpose: a shop hitting these limits should be
# routed to the next model, never sent a bill. Weight = credits charged per 1,000 tokens.
MODELS: tuple[ModelSpec, ...] = (
    ModelSpec(
        key="gemini-flash-lite",
        provider="gemini",
        model="gemini-3.5-flash-lite",
        label="Gemini Flash Lite",
        tasks=("plan", "vision", "quick"),
        weight=1.0,
        calls_per_day=1000,
        tokens_per_day=250_000,
        credit_budget=250,
        typical_latency_ms=900,
        note="Best tool-call accuracy; first choice for planning and invoice reading.",
    ),
    ModelSpec(
        key="groq-gpt-oss",
        provider="groq",
        model="openai/gpt-oss-120b",
        label="Groq GPT-OSS 120B",
        tasks=("quick", "plan", "speech"),
        weight=0.6,
        calls_per_day=1000,
        tokens_per_day=200_000,
        credit_budget=120,
        typical_latency_ms=340,
        note="Fastest first token; first choice for short yes/no turns and speech.",
    ),
    ModelSpec(
        key="groq-qwen-vision",
        provider="groq",
        model="qwen/qwen3.8-27b",
        label="Groq Qwen 3.8 27B (vision)",
        tasks=("vision",),
        weight=0.5,
        calls_per_day=800,
        tokens_per_day=200_000,
        credit_budget=120,
        typical_latency_ms=700,
        note="Camera fallback: reads shelves and cash when Gemini's free tier is spent.",
    ),
    ModelSpec(
        key="cerebras-llama",
        provider="cerebras",
        model="llama-3.3-70b",
        label="Cerebras Llama 3.3 70B",
        tasks=("quick", "plan"),
        weight=0.45,
        calls_per_day=14_400,
        tokens_per_day=1_000_000,
        credit_budget=450,
        typical_latency_ms=420,
        note="Largest free call allowance; absorbs overflow and batch summaries.",
    ),
)

MODELS_BY_KEY = {spec.key: spec for spec in MODELS}

TASK_RULES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("plan", "New instruction (needs a tool)", ("gemini-flash-lite", "groq-gpt-oss", "cerebras-llama")),
    ("quick", "Short yes / no / confirm", ("groq-gpt-oss", "cerebras-llama", "gemini-flash-lite")),
    ("vision", "Camera: shelf and cash scans", ("gemini-flash-lite", "groq-qwen-vision")),
    ("speech", "Speech to text", ("groq-gpt-oss",)),
)

TASK_LABELS = {task: label for task, label, _ in TASK_RULES}
TASK_ORDER = {task: keys for task, _, keys in TASK_RULES}


def provider_key_configured(settings: Settings, provider: str) -> bool:
    return bool(
        {
            "gemini": settings.gemini_api_key,
            "groq": settings.groq_api_key,
            "cerebras": settings.cerebras_api_key,
        }.get(provider, "")
    )


def candidates(task: str) -> tuple[ModelSpec, ...]:
    return tuple(MODELS_BY_KEY[key] for key in TASK_ORDER.get(task, TASK_ORDER["plan"]))


def task_for_transcript(transcript: str) -> str:
    """Short utterances are almost always confirmations; send them down the low-latency road."""
    words = transcript.split()
    return "quick" if len(words) <= 4 else "plan"
