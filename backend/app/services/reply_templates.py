"""The lines Meghna says all day long, synthesized once.

Nine times out of ten the reply is one of a handful of sentences ("ठीक है।", "और कुछ?"). Sending
them through the TTS websocket costs the same as novel text, and the wait for the first audio byte
is most of what the owner feels as "slow". So the fixed lines live in `reply_templates` with their
audio: synthesized once by Sarvam, stored as raw PCM, played back instantly by the Pipecat pipeline.
Anything variable ("Rice ka stock 12 kilo hai") still goes through TTS.
"""

from __future__ import annotations

import io
import logging
import time
import wave

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import ReplyTemplate

logger = logging.getLogger(__name__)

SARVAM_TTS_URL = "https://api.sarvam.ai/text-to-speech"
TEMPLATE_SAMPLE_RATE = 22050

# Key -> spoken copy. `hi` and `mr` are the two the shop actually speaks; `en` keeps the fallback
# UI honest. Copy is deliberately short: it is played between turns, not instead of the answer.
HOT_LINES: dict[str, dict[str, str]] = {
    "ack": {"hi": "ठीक है।", "mr": "ठीक आहे.", "en": "Okay."},
    "done": {"hi": "हो गया।", "mr": "झाले.", "en": "Done."},
    "saved": {"hi": "सेव हो गया।", "mr": "सेव्ह झाले.", "en": "Saved."},
    "unclear": {"hi": "समझ नहीं आया, फिर से बोलिए।", "mr": "समजले नाही, पुन्हा सांगा.", "en": "I did not catch that."},
    "anything_else": {"hi": "और कुछ?", "mr": "अजून काही?", "en": "Anything else?"},
    "listening": {"hi": "हाँ, बोलिए।", "mr": "हो, सांगा.", "en": "Yes, go ahead."},
    "sleeping": {"hi": "ठीक है, मैं सो रही हूँ।", "mr": "ठीक आहे, मी झोपते.", "en": "Okay, sleeping."},
    "not_found": {"hi": "यह सामान सूची में नहीं है।", "mr": "हा माल यादीत नाही.", "en": "That is not in the list."},
}

LANGUAGE_CODES = {"hi": "hi-IN", "mr": "mr-IN", "en": "en-IN"}


def spoken_for(key: str, language: str) -> str | None:
    """The copy for a hot line in a language, or None when this key is not a hot line in it.

    Never Hindi for a Marathi or English shop: a line missing in the asked language is synthesized
    from `messages` in that language instead of replaying a Hindi recording.
    """
    lines = HOT_LINES.get(key)
    if not lines:
        return None
    return lines.get(language)


def wav_from_pcm(pcm: bytes, rate: int) -> bytes:
    """Wrap raw PCM16 mono in a WAV container so a browser can play it without decoding."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm)
    return buffer.getvalue()


def pcm_from_wav(wav_bytes: bytes) -> tuple[bytes, int]:
    """Strip a WAV container down to PCM16 mono and its sample rate."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
        channels = wav.getnchannels()
        width = wav.getsampwidth()
        rate = wav.getframerate()
        frames = wav.readframes(wav.getnframes())
    if channels != 1 or width != 2:
        raise ValueError(f"expected mono 16-bit wav, got {channels} channels of {width} bytes")
    return frames, rate


def seed(db: Session) -> int:
    """Insert any hot line that is missing. Idempotent; audio is left alone."""
    existing = {
        (key, language)
        for key, language in db.execute(
            select(ReplyTemplate.template_key, ReplyTemplate.language).where(
                ReplyTemplate.shop_id.is_(None)
            )
        ).all()
    }
    added = 0
    for key, lines in HOT_LINES.items():
        for language, text in lines.items():
            if (key, language) in existing:
                continue
            db.add(ReplyTemplate(template_key=key, language=language, body=text))
            added += 1
    if added:
        db.commit()
    return added


# Warmed PCM, in process. The ack and the hot replies are the first sound of a turn, and a DB
# round trip to a pooler in another region cost more than the audio itself (~600 ms measured).
_PCM_KEY: dict[tuple[str, str], tuple[bytes, int]] = {}
_PCM_TEXT: dict[tuple[str, str], tuple[bytes, int]] = {}
_TEXT_CACHE_LIMIT = 512


def _remember(key: str, language: str, pcm: tuple[bytes, int]) -> None:
    _PCM_KEY[(key, language)] = pcm


def _remember_text(text: str, language: str, pcm: tuple[bytes, int]) -> None:
    if len(_PCM_TEXT) >= _TEXT_CACHE_LIMIT:
        _PCM_TEXT.pop(next(iter(_PCM_TEXT)), None)
    _PCM_TEXT[(text, language)] = pcm


def memory_audio_for(key: str, language: str) -> tuple[bytes, int] | None:
    """A hot line's PCM from process memory; never touches the database."""
    return _PCM_KEY.get((key, language))


def memory_audio_for_text(text: str, language: str) -> tuple[bytes, int] | None:
    """The PCM already held for this exact reply, if any; never touches the database."""
    return _PCM_TEXT.get((text.strip(), language))


def load_cache(db: Session) -> int:
    """Read every synthesized line into memory once, at boot."""
    rows = db.execute(select(ReplyTemplate).where(ReplyTemplate.audio.is_not(None))).scalars().all()
    for row in rows:
        if not row.audio:
            continue
        pcm = (bytes(row.audio), row.sample_rate)
        if row.template_key:
            _remember(row.template_key, row.language, pcm)
        _remember_text(row.body or "", row.language, pcm)
    logger.info("reply templates: %s lines held in memory", len(rows))
    return len(rows)


def lookup(db: Session, key: str, language: str) -> ReplyTemplate | None:
    return db.execute(
        select(ReplyTemplate).where(
            ReplyTemplate.template_key == key,
            ReplyTemplate.language == language,
            ReplyTemplate.shop_id.is_(None),
        )
    ).scalar_one_or_none()


def audio_for(db: Session, key: str, language: str) -> tuple[bytes, int] | None:
    """Raw PCM and its rate for a hot line, when it has already been synthesized."""
    row = lookup(db, key, language)
    if row is None or not row.audio:
        return None
    pcm = (bytes(row.audio), row.sample_rate)
    _remember(key, language, pcm)
    return pcm


def audio_for_text(db: Session, text: str, language: str) -> tuple[bytes, int] | None:
    """The pre-synthesized audio for an exact reply, so a hot line never waits for TTS."""
    cached = memory_audio_for_text(text, language)
    if cached is not None:
        return cached
    row = db.execute(
        select(ReplyTemplate).where(
            ReplyTemplate.body == text.strip(),
            ReplyTemplate.language == language,
            ReplyTemplate.audio.is_not(None),
        )
    ).scalars().first()
    if row is None or not row.audio:
        return None
    pcm = (bytes(row.audio), row.sample_rate)
    _remember_text(text.strip(), language, pcm)
    return pcm


def synthesize(text: str, language: str, settings: Settings) -> tuple[bytes, int]:
    """One Sarvam TTS call returning raw PCM. Raises on any provider problem."""
    if not settings.sarvam_api_key:
        raise RuntimeError("SARVAM_API_KEY is not set, so templates cannot be synthesized")
    response = httpx.post(
        SARVAM_TTS_URL,
        headers={
            "api-subscription-key": settings.sarvam_api_key,
            "Content-Type": "application/json",
        },
        json={
            "text": text,
            "target_language_code": LANGUAGE_CODES.get(language, "hi-IN"),
            "speaker": settings.tts_speaker(language),
            "model": settings.sarvam_tts_model,
            "speech_sample_rate": TEMPLATE_SAMPLE_RATE,
        },
        timeout=settings.provider_timeout_seconds * 3,
    )
    response.raise_for_status()
    payload = response.json()
    audios = payload.get("audios") or []
    if not audios:
        raise RuntimeError(f"sarvam returned no audio: {payload}")
    import base64

    return pcm_from_wav(base64.b64decode(audios[0]))


def warm(db: Session, settings: Settings, keys: list[str] | None = None, *, pause: float = 0.7) -> int:
    """Synthesize every hot line that has no audio yet. Returns how many were made.

    One request at a time, a beat apart, committed per line: Sarvam's REST endpoint answers a burst
    with 429, and a shop that restarts mid-warm should resume rather than start over.
    """
    wanted = set(keys) if keys is not None else set(HOT_LINES)
    made = 0
    rows = db.execute(
        select(ReplyTemplate).where(ReplyTemplate.audio.is_(None)).order_by(ReplyTemplate.id)
    ).scalars().all()
    for row in rows:
        if row.template_key not in wanted:
            continue
        audio = None
        for attempt in range(3):
            try:
                audio, rate = synthesize(row.body, row.language, settings)
                break
            except Exception:  # noqa: BLE001 - a rate limit or a dropped call, retried below
                if attempt == 2:
                    logger.warning("hot line %s/%s not synthesized", row.template_key, row.language, exc_info=True)
                    rate = 0
                else:
                    time.sleep(2.0 * (attempt + 1))
        if audio is None:
            continue
        row.audio = audio
        row.sample_rate = rate
        row.voice = f"{settings.sarvam_tts_model}:{settings.tts_speaker(row.language)}"
        from datetime import datetime, timezone

        row.synthesized_at = datetime.now(timezone.utc)
        db.commit()
        _remember(row.template_key, row.language, (bytes(audio), rate))
        _remember_text(row.body or "", row.language, (bytes(audio), rate))
        made += 1
        if pause:
            time.sleep(pause)
    return made
