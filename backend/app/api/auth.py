"""Login for the shopkeeper: a spoken mobile number, a 4-digit PIN, one long session per phone.

The rules live in Postgres (`0020_auth.sql`, `0021_auth_onboarding.sql`); this module is only the
HTTP shape around them, so the same functions can be called by tests without a browser.

A session is an httpOnly cookie holding an opaque token. The database stores its sha256, so a dump
of `auth_sessions` cannot be replayed. Every non-GET call from a signed-in phone must also carry the
`X-Device-Id` header of the device the session was issued to: a page on another origin can post a
cookie, but it cannot know that header (SameSite=Lax is the first line, this is the second).
"""

from __future__ import annotations

import logging
from ipaddress import ip_address
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Header, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import get_db
from app.schemas import Language
from app.voice.numbers import digits_in

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])

COOKIE_NAME = "meghna_session"
COOKIE_MAX_AGE = 180 * 24 * 60 * 60

# Postgres error code -> HTTP status. Anything unlisted is a bad request: the owner has to retype.
STATUS_FOR_CODE = {
    "invalid_device": 400,
    "invalid_phone": 400,
    "invalid_name": 400,
    "invalid_language": 400,
    "weak_pin": 400,
    "same_pin": 400,
    "no_session": 401,
    "session_expired": 401,
    "session_revoked": 401,
    "invalid_credentials": 401,
    "bad_pin": 401,
    "already_registered": 409,
    "phone_in_use": 409,
    "too_many_devices": 409,
    "onboarding_expired": 410,
    "locked": 423,
    "rate_limited": 429,
}


class RegisterDetails(BaseModel):
    token: str
    name: str | None = None
    phone: str | None = None
    language: str | None = Field(default=None, pattern="^(hi|mr|en)$")
    secondary_language: str | None = Field(default=None, pattern="^(hi|mr|en)$")


class RegisterFinish(BaseModel):
    token: str
    pin: str
    shop_name: str = ""


class LoginRequest(BaseModel):
    # Empty on a phone this shop already signed in: the device binding supplies the number.
    phone: str = ""
    pin: str


class PhoneLookup(BaseModel):
    phone: str


class PinChange(BaseModel):
    current_pin: str
    new_pin: str


class LanguageChange(BaseModel):
    language: str = Field(pattern="^(hi|mr|en)$")
    secondary_language: str | None = Field(default=None, pattern="^(hi|mr|en)$")


def _call(db: Session, function: str, **params: Any) -> dict[str, Any]:
    """Call one security-definer function and always hand back a dict."""
    sql = f"select {function}({', '.join(f':{key}' for key in params)})"
    result = db.execute(text(sql), params).scalar()
    # These functions are the transaction: a sign-up that only lived until the session closed would
    # hand the app a token for a row nobody can find on the next step.
    db.commit()
    return result if isinstance(result, dict) else {"ok": False, "error": {"code": "internal", "message": "No answer."}}


def _error(result: dict[str, Any]) -> Response:
    err = result.get("error") or {"code": "internal", "message": "Something went wrong."}
    status = STATUS_FOR_CODE.get(str(err.get("code")), 400)
    return _json(status, {"ok": False, "error": err})


def _json(status: int, content: dict[str, Any]) -> Response:
    from fastapi.responses import JSONResponse

    return JSONResponse(status_code=status, content=content)


def _device_id(header: str | None) -> str | None:
    value = (header or "").strip()
    return value or None


def _client_ip(request: Request) -> str | None:
    """A real address for `auth_attempts.ip`, or None when the test client sends a hostname."""
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    candidate = forwarded or (request.client.host if request.client else "")
    try:
        return str(ip_address(candidate))
    except ValueError:
        return None


def _secure(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip()
    return request.url.scheme == "https" or proto == "https"


def _sign_in(response: Response, request: Request, token: str, expires_at: str | None) -> None:
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        secure=_secure(request),
        samesite="lax",
        path="/",
    )
    response.headers["X-Session-Expires"] = str(expires_at or "")


def _session(db: Session, token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    result = _call(db, "meghna_owner_session", p_token=token)
    return result if result.get("ok") else None


def _shop_language(db: Session, shop_id: Any) -> tuple[str | None, str | None]:
    row = db.execute(
        text("select preferred_language, secondary_language from shops where id = :id"), {"id": shop_id}
    ).first()
    return (row[0], row[1]) if row else (None, None)


def session_shop_id(db: Session, token: str | None) -> int | None:
    """The shop a session token belongs to, or None. Used by `current_shop`."""
    session = _session(db, token)
    if session is None:
        return None
    shop = session.get("shop") or {}
    return int(shop["id"]) if shop.get("id") is not None else None


def _require_same_device(session: dict[str, Any] | None, device_id: str | None) -> Response | None:
    """The cookie proves the phone is signed in; the header proves this is the same phone's app."""
    if session is None:
        return _json(401, {"ok": False, "error": {"code": "no_session", "message": "Not logged in."}})
    if device_id and session.get("device_id") and device_id != session["device_id"]:
        return _json(403, {"ok": False, "error": {"code": "device_mismatch", "message": "This is not the phone that signed in."}})
    return None


@router.get("/status")
def status(
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    x_device_id: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    """What the app asks before it draws anything: is this phone known, and is it signed in?"""
    device_id = _device_id(x_device_id)
    if device_id:
        device = _call(db, "meghna_device_status", p_device_id=device_id)
    else:
        device = {"ok": True, "known": False, "revoked": False, "has_owner": False,
                  "needs_choice": True, "needs_registration": False, "needs_login": False}

    session = _session(db, request.cookies.get(COOKIE_NAME))
    if session is None and request.cookies.get(COOKIE_NAME):
        response.delete_cookie(COOKIE_NAME, path="/")

    payload: dict[str, Any] = {
        "ok": True,
        "device": {key: value for key, value in device.items() if key != "ok"},
        "signed_in": session is not None,
        "owner": None,
        "shop": None,
        "language": None,
        "secondary_language": None,
        "expires_at": None,
        "devices": [],
    }
    if session is not None:
        language, secondary = _shop_language(db, (session.get("shop") or {}).get("id"))
        payload.update(
            owner=session.get("owner"),
            shop=session.get("shop"),
            language=language,
            secondary_language=secondary,
            expires_at=session.get("expires_at"),
        )
        devices = _call(db, "meghna_owner_devices", p_token=request.cookies.get(COOKIE_NAME))
        if devices.get("ok"):
            payload["devices"] = devices.get("devices", [])
    return payload


@router.post("/register/start")
def register_start(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    x_device_id: Annotated[str | None, Header()] = None,
) -> Response:
    device_id = _device_id(x_device_id)
    if device_id is None:
        return _json(400, {"ok": False, "error": {"code": "invalid_device", "message": "A device id is required."}})
    result = _call(db, "meghna_onboarding_start", p_device_id=device_id)
    return _json(200, result) if result.get("ok") else _error(result)


@router.post("/register/details")
def register_details(
    body: RegisterDetails,
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    result = _call(
        db,
        "meghna_onboarding_update",
        p_token=body.token,
        p_name=body.name,
        p_phone=body.phone,
        p_language=body.language,
        p_secondary_language=body.secondary_language,
    )
    return _json(200, result) if result.get("ok") else _error(result)


@router.post("/register/finish")
def register_finish(
    body: RegisterFinish,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    x_device_id: Annotated[str | None, Header()] = None,
) -> Response:
    device_id = _device_id(x_device_id)
    result = _call(
        db,
        "meghna_owner_register_new",
        p_token=body.token,
        p_pin=body.pin,
        p_shop_name=body.shop_name,
        p_device_label=(request.headers.get("x-device-label") or "")[:60],
        p_platform=(request.headers.get("x-device-platform") or "")[:40],
        p_ip=_client_ip(request),
        p_user_agent=(request.headers.get("user-agent") or "")[:300],
    )
    if not result.get("ok"):
        return _error(result)
    response = _json(200, result)
    _sign_in(response, request, result["token"], result.get("expires_at"))
    return response


@router.post("/login")
def login(
    body: LoginRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    x_device_id: Annotated[str | None, Header()] = None,
) -> Response:
    device_id = _device_id(x_device_id)
    if device_id is None:
        return _json(400, {"ok": False, "error": {"code": "invalid_device", "message": "A device id is required."}})
    common = {
        "p_device_label": (request.headers.get("x-device-label") or "")[:60],
        "p_platform": (request.headers.get("x-device-platform") or "")[:40],
        "p_ip": _client_ip(request),
        "p_user_agent": (request.headers.get("user-agent") or "")[:300],
    }
    if body.phone.strip():
        result = _call(db, "meghna_owner_login", p_phone=body.phone, p_pin=body.pin, p_device_id=device_id, **common)
    else:
        result = _call(db, "meghna_device_login", p_device_id=device_id, p_pin=body.pin, **common)
    if not result.get("ok"):
        return _error(result)
    response = _json(200, result)
    _sign_in(response, request, result["token"], result.get("expires_at"))
    return response


@router.post("/phone")
def phone_lookup(
    body: PhoneLookup,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    """Does this number already have a shop? The door needs it to choose PIN or PIN setup."""
    result = _call(db, "meghna_phone_lookup", p_phone=body.phone, p_ip=_client_ip(request))
    return _json(200, result) if result.get("ok") else _error(result)


MAX_VOICE_BYTES = 4 * 1024 * 1024


@router.post("/phone/voice")
async def phone_by_voice(
    audio: Annotated[UploadFile, File()],
    language: Annotated[Language, Form()] = "hi",
) -> Response:
    """The same question, asked by ear: the owner says the number and the door reads back digits.

    Speech is the phone's only input for a blind owner, so a press records here, the speech provider
    transcribes it, and `digits_in` keeps just the digits. Nothing is stored and no number is looked
    up until the owner confirms: an unclear recording answers with no digits and the door asks again.
    """
    from app.api.routes import providers  # routes imports this module, so read it at call time

    payload = await audio.read()
    if not payload:
        return _json(200, {"ok": True, "digits": "", "heard": ""})
    if len(payload) > MAX_VOICE_BYTES:
        return _json(413, {"ok": False, "error": {"code": "too_long", "message": "Recording too long."}})
    if providers is None:
        return _json(
            503,
            {"ok": False, "error": {"code": "no_speech", "message": "Speech is not configured."}},
        )

    try:
        heard = await run_in_threadpool(
            providers.speech.transcribe,
            audio=payload,
            filename=audio.filename or 'number.webm',
            language=language,
        )
    except Exception as exc:  # noqa: BLE001 - a provider that cannot listen must not break the door
        logger.warning("phone by voice: speech failed: %s", exc)
        return _json(200, {"ok": True, "digits": "", "heard": ""})

    digits = digits_in(heard.text, language)
    if not digits and language in ('hi', 'mr'):
        # Hindi and Marathi share Devanagari and most speakers mix them; the other table covers it.
        digits = digits_in(heard.text, 'mr' if language == 'hi' else 'hi')
    return _json(200, {"ok": True, "digits": digits, "heard": heard.text})


@router.post("/hear")
async def hear(
    audio: Annotated[UploadFile, File()],
    language: Annotated[Language, Form()] = "hi",
) -> Response:
    """The door's ear for answers that are words, not digits: the language said, the name said.

    Same recording path as the number, and the answer is the transcript itself. Nothing is stored
    and nothing is decided here: the screen reads the words and writes only what it was told.
    """
    from app.api.routes import providers  # routes imports this module, so read it at call time

    payload = await audio.read()
    if not payload:
        return _json(200, {"ok": True, "text": ""})
    if len(payload) > MAX_VOICE_BYTES:
        return _json(413, {"ok": False, "error": {"code": "too_long", "message": "Recording too long."}})
    if providers is None:
        return _json(
            503,
            {"ok": False, "error": {"code": "no_speech", "message": "Speech is not configured."}},
        )

    try:
        heard = await run_in_threadpool(
            providers.speech.transcribe,
            audio=payload,
            filename=audio.filename or 'answer.webm',
            language=language,
        )
    except Exception as exc:  # noqa: BLE001 - a provider that cannot listen must not break the door
        logger.warning("hear: speech failed: %s", exc)
        return _json(200, {"ok": True, "text": ""})

    return _json(200, {"ok": True, "text": heard.text})


@router.post("/logout")
def logout(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    x_device_id: Annotated[str | None, Header()] = None,
) -> Response:
    token = request.cookies.get(COOKIE_NAME)
    denied = _require_same_device(_session(db, token), _device_id(x_device_id))
    if denied is not None:
        return denied
    result = _call(db, "meghna_owner_logout", p_token=token)
    response = _json(200, result)
    response.delete_cookie(COOKIE_NAME, path="/")
    return response


@router.post("/pin")
def change_pin(
    body: PinChange,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    x_device_id: Annotated[str | None, Header()] = None,
) -> Response:
    token = request.cookies.get(COOKIE_NAME)
    denied = _require_same_device(_session(db, token), _device_id(x_device_id))
    if denied is not None:
        return denied
    result = _call(
        db, "meghna_owner_change_pin", p_token=token, p_old_pin=body.current_pin, p_new_pin=body.new_pin
    )
    return _json(200, result) if result.get("ok") else _error(result)


@router.post("/language")
def set_language(
    body: LanguageChange,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    x_device_id: Annotated[str | None, Header()] = None,
) -> Response:
    token = request.cookies.get(COOKIE_NAME)
    denied = _require_same_device(_session(db, token), _device_id(x_device_id))
    if denied is not None:
        return denied
    result = _call(
        db,
        "meghna_owner_set_language",
        p_token=token,
        p_language=body.language,
        p_secondary_language=body.secondary_language,
    )
    return _json(200, result) if result.get("ok") else _error(result)


@router.get("/devices")
def devices_list(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    token = request.cookies.get(COOKIE_NAME)
    if _session(db, token) is None:
        return _json(401, {"ok": False, "error": {"code": "no_session", "message": "Not logged in."}})
    return _json(200, _call(db, "meghna_owner_devices", p_token=token))


@router.post("/devices/{device_id}/revoke")
def revoke_device(
    device_id: str,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    x_device_id: Annotated[str | None, Header()] = None,
) -> Response:
    token = request.cookies.get(COOKIE_NAME)
    denied = _require_same_device(_session(db, token), _device_id(x_device_id))
    if denied is not None:
        return denied
    result = _call(db, "meghna_owner_revoke_device", p_token=token, p_device_id=device_id)
    return _json(200, result) if result.get("ok") else _error(result)
