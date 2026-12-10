"""Model routing: which model answers which task, and what that costs.

One catalogue, one router. The orchestrator never picks a model by name; it asks for a task
("plan", "quick", "vision") and the router answers with an ordered candidate list that respects
each model's daily call/token allowance and credit budget, falling back on failure.

Azure and Cerebras serve the same two open models, so the shop is not tied to either: `llm_priority`
decides which answers first and the other takes over on a failure, a refused request or a rate
limit. Swapping them is one value in the environment, not a code change.
"""

from dataclasses import dataclass

from app.config import Settings, get_settings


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


# Azure is paid, so its ceilings are a runaway guard rather than a free-tier limit. Weight = credits
# charged per 1,000 tokens. The catalogue names the default deployment; the endpoint and deployment
# actually called come from settings (AZURE_TEXT_DEPLOYMENT / AZURE_VISION_DEPLOYMENT).
MODELS: tuple[ModelSpec, ...] = (
    ModelSpec(
        key="azure-oss",
        provider="azure",
        model="gpt-oss-120b",
        label="Azure GPT-OSS 120B",
        tasks=("plan", "quick"),
        weight=0.5,
        calls_per_day=4000,
        # A real plan turn is ~17k tokens, so 50M is a full day of hard use (roughly 2,900 turns,
        # about $3 at gpt-oss-120b rates) — a runaway guard, not a wall that stops the shop.
        tokens_per_day=50_000_000,
        credit_budget=25_000,
        typical_latency_ms=700,
        note="The shop's own deployment in the nearest Azure region; first choice for planning.",
    ),
    ModelSpec(
        key="azure-qwen",
        provider="azure",
        model="gpt-4.1-mini",
        label="Azure GPT-4.1 mini (vision)",
        tasks=("vision",),
        weight=0.4,
        calls_per_day=1500,
        tokens_per_day=300_000,
        credit_budget=600,
        typical_latency_ms=1400,
        note="Reads shelves, invoices and cash from the phone camera, in the same region as the planner.",
    ),
    ModelSpec(
        key="cerebras-oss",
        provider="cerebras",
        model="gpt-oss-120b",
        label="Cerebras GPT-OSS 120B",
        tasks=("plan", "quick"),
        weight=0.45,
        calls_per_day=14_400,
        tokens_per_day=1_000_000,
        credit_budget=450,
        typical_latency_ms=350,
        note="Largest call allowance; fastest tokens, so it takes over the moment Azure stalls.",
    ),
    ModelSpec(
        key="cerebras-qwen",
        provider="cerebras",
        model="qwen-3.8-27b",
        label="Cerebras Qwen 3.8 27B (vision)",
        tasks=("vision",),
        weight=0.4,
        calls_per_day=1000,
        tokens_per_day=300_000,
        credit_budget=200,
        typical_latency_ms=800,
        note="Camera fallback when the Azure vision deployment is unavailable.",
    ),
)

MODELS_BY_KEY = {spec.key: spec for spec in MODELS}

TASK_RULES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("plan", "New instruction (needs a tool)", ("azure-oss", "cerebras-oss")),
    ("quick", "Short yes / no / confirm", ("azure-oss", "cerebras-oss")),
    ("vision", "Camera: shelf and cash scans", ("azure-qwen", "cerebras-qwen")),
)

TASK_LABELS = {task: label for task, label, _ in TASK_RULES}
TASK_ORDER = {task: keys for task, _, keys in TASK_RULES}

CHAT_PROVIDERS: tuple[str, ...] = ("azure", "cerebras")


def provider_key_configured(settings: Settings, provider: str) -> bool:
    """Whether a provider has what it needs to answer: a key, and for Azure an endpoint."""
    if provider == "azure":
        return bool(settings.azure_api_key and (settings.azure_text_endpoint or settings.azure_vision_endpoint))
    if provider == "cerebras":
        return bool(settings.cerebras_api_key)
    return False


def priority(settings: Settings) -> tuple[str, ...]:
    """Which provider answers first, in order, from `llm_priority`."""
    order = tuple(
        name.strip().lower() for name in settings.llm_priority.split(",") if name.strip().lower() in CHAT_PROVIDERS
    )
    return order or CHAT_PROVIDERS


def candidates(task: str, settings: Settings | None = None) -> tuple[ModelSpec, ...]:
    """The models for a task in answering order: `llm_priority` first, the other provider after it."""
    settings = settings or get_settings()
    rank = {provider: index for index, provider in enumerate(priority(settings))}
    specs = [MODELS_BY_KEY[key] for key in TASK_ORDER.get(task, TASK_ORDER["plan"])]
    return tuple(sorted(specs, key=lambda spec: rank.get(spec.provider, len(rank))))


def task_for_transcript(transcript: str) -> str:
    """Short utterances are almost always confirmations; send them down the low-latency road."""
    words = transcript.split()
    return "quick" if len(words) <= 4 else "plan"
