"""WhatsApp Cloud API: one business number, messages out to suppliers and in from them.

Sending is never retried. A retried text can ring a supplier twice for one order, and the supplier
has no way to tell the two apart; a failed send is recorded as `failed` and the back office's
dispatcher retries it as a fresh, visible attempt. Reads (media metadata and the media itself) are
idempotent and do retry, through the same policy every other provider uses.

Nothing here decides whose shop a message belongs to: the transport reports numbers and media, and
`app.services.supplier_channel` resolves them against the database.
"""

import hashlib
import hmac
import logging
import re
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.providers.http import new_client
from app.services.errors import ProviderError

logger = logging.getLogger(__name__)

GRAPH = "https://graph.facebook.com"


def normalize_phone(value: str | None) -> str | None:
    """The last 10 digits of a number, or None. WhatsApp sends `919812345678`, a shopkeeper says
    `98123 45678`; both are the same supplier, so the country code and spacing are stripped once,
    here, and everything downstream compares these strings. A number under 10 digits is not a
    number: it is a typo the gate must catch, not a supplier."""
    digits = re.sub(r"\D", "", value or "")
    if len(digits) < 10:
        return None
    return digits[-10:]


def wa_id(phone: str, country_code: str = "91") -> str:
    """The number as Meta wants it: country code and digits, no plus. Ten digits means India."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 10:
        return f"{country_code}{digits}"
    return digits


@dataclass
class InboundMessage:
    """One message as Meta sent it, before the database has said who it is from."""

    phone_number_id: str
    from_phone: str
    wa_message_id: str
    kind: str  # text | audio | image | document | other
    body: str = ""
    media_id: str | None = None
    media_mime: str | None = None
    timestamp: str = ""
    profile_name: str = ""


@dataclass
class InboundStatus:
    wa_message_id: str
    status: str
    recipient: str = ""
    error: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


def parse_webhook(payload: dict[str, Any]) -> tuple[list[InboundMessage], list[InboundStatus]]:
    """Pull messages and delivery statuses out of a `whatsapp_business_account` event.

    Unknown message types are kept as `other` with whatever caption or body they carry, so a
    supplier's sticker or contact card still reaches the owner's inbox instead of vanishing.
    """
    messages: list[InboundMessage] = []
    statuses: list[InboundStatus] = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            phone_number_id = str((value.get("metadata") or {}).get("phone_number_id") or "")
            names = {
                normalize_phone((contact.get("wa_id") or "")): (contact.get("profile") or {}).get("name", "")
                for contact in value.get("contacts") or []
            }
            for raw in value.get("messages") or []:
                kind = str(raw.get("type") or "other")
                body = ""
                media_id = None
                media_mime = None
                if kind == "text":
                    body = str((raw.get("text") or {}).get("body") or "")
                elif kind == "audio":
                    media_id = (raw.get("audio") or {}).get("id")
                    media_mime = (raw.get("audio") or {}).get("mime_type")
                elif kind == "image":
                    media_id = (raw.get("image") or {}).get("id")
                    media_mime = (raw.get("image") or {}).get("mime_type")
                    body = str((raw.get("image") or {}).get("caption") or "")
                elif kind == "document":
                    media_id = (raw.get("document") or {}).get("id")
                    media_mime = (raw.get("document") or {}).get("mime_type")
                    body = str((raw.get("document") or {}).get("caption") or "")
                elif kind in ("button", "interactive"):
                    body = str(raw.get("button") or raw.get("interactive") or "")
                elif kind in ("sticker", "contacts", "location", "reaction"):
                    kind = "other"
                from_phone = normalize_phone(raw.get("from")) or ""
                messages.append(
                    InboundMessage(
                        phone_number_id=phone_number_id,
                        from_phone=from_phone,
                        wa_message_id=str(raw.get("id") or ""),
                        kind=kind if kind in ("text", "audio", "image", "document") else "other",
                        body=body,
                        media_id=media_id,
                        media_mime=media_mime,
                        timestamp=str(raw.get("timestamp") or ""),
                        profile_name=names.get(from_phone, ""),
                    )
                )
            for raw in value.get("statuses") or []:
                errors = raw.get("errors") or []
                statuses.append(
                    InboundStatus(
                        wa_message_id=str(raw.get("id") or ""),
                        status=str(raw.get("status") or ""),
                        recipient=normalize_phone(raw.get("recipient_id")) or "",
                        error=str((errors[0] or {}).get("title") or "") if errors else "",
                        raw=raw,
                    )
                )
    return messages, statuses


class WhatsAppClient:
    """The Graph API calls this product makes. `configured` is false without a token or number."""

    def __init__(
        self,
        *,
        token: str,
        phone_number_id: str,
        api_version: str = "v23.0",
        app_secret: str = "",
        timeout: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.token = token
        self.phone_number_id = phone_number_id
        self.api_version = api_version
        self.app_secret = app_secret
        self.timeout = timeout
        self.transport = transport

    @property
    def configured(self) -> bool:
        return bool(self.token and self.phone_number_id)

    def _client(self) -> httpx.Client:
        return new_client(
            timeout=self.timeout,
            transport=self.transport,
            headers={"Authorization": f"Bearer {self.token}"},
        )

    def send_text(self, *, to: str, body: str) -> str:
        """One text, one attempt. Returns Meta's message id; raises ProviderError otherwise."""
        if not self.configured:
            raise ProviderError("whatsapp is not configured")
        text = (body or "").strip()
        if not text:
            raise ProviderError("whatsapp refused an empty message")
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": wa_id(to),
            "type": "text",
            "text": {"preview_url": False, "body": text[:4096]},
        }
        try:
            with self._client() as client:
                response = client.post(
                    f"{GRAPH}/{self.api_version}/{self.phone_number_id}/messages", json=payload
                )
        except httpx.HTTPError as exc:
            logger.warning("whatsapp send failed: %s", exc)
            raise ProviderError("WhatsApp could not be reached") from exc
        if response.status_code >= 400:
            logger.warning("whatsapp send rejected: HTTP %s %s", response.status_code, response.text[:300])
            raise ProviderError(f"WhatsApp rejected the message (HTTP {response.status_code})")
        try:
            body_json = response.json()
        except ValueError as exc:
            raise ProviderError("WhatsApp returned a body that is not JSON") from exc
        messages = body_json.get("messages") or []
        return str((messages[0] or {}).get("id") or "") if messages else ""

    def media_link(self, media_id: str) -> tuple[str, str, int]:
        """Where a supplier's voice note or bill photo can be downloaded from, its mime, its size."""
        if not self.configured:
            raise ProviderError("whatsapp is not configured")
        try:
            with self._client() as client:
                response = client.get(f"{GRAPH}/{self.api_version}/{media_id}")
        except httpx.HTTPError as exc:
            raise ProviderError("WhatsApp media could not be reached") from exc
        if response.status_code >= 400:
            raise ProviderError(f"WhatsApp rejected the media lookup (HTTP {response.status_code})")
        body = response.json()
        return str(body.get("url") or ""), str(body.get("mime_type") or ""), int(body.get("file_size") or 0)

    def fetch_media(self, media_id: str, *, max_bytes: int) -> tuple[bytes, str]:
        url, mime, size = self.media_link(media_id)
        if not url:
            raise ProviderError("WhatsApp returned no media url")
        if size and size > max_bytes:
            raise ProviderError("The supplier's file is too large to read")
        try:
            with self._client() as client:
                response = client.get(url)
        except httpx.HTTPError as exc:
            raise ProviderError("WhatsApp media download failed") from exc
        if response.status_code >= 400:
            raise ProviderError(f"WhatsApp media download failed (HTTP {response.status_code})")
        content = response.content
        if len(content) > max_bytes:
            raise ProviderError("The supplier's file is too large to read")
        return content, mime or response.headers.get("content-type", "")

    def signature_ok(self, raw_body: bytes, header: str | None) -> bool:
        """Meta's `X-Hub-Signature-256`, checked constant-time. No secret set means no check (dev)."""
        if not self.app_secret:
            return True
        if not header or not header.startswith("sha256="):
            return False
        expected = hmac.new(self.app_secret.encode(), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, header.split("=", 1)[1].strip().lower())
