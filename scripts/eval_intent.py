"""Live evaluation of the shop agent: does it understand natural speech, not just its own phrases?

Four suites, all against the real stack (FastAPI app, real Postgres, the configured model):

  routing   every case in `backend/evals/routing_holdout.jsonl`, one turn each, scored on the tool
            the agent actually offered — per language, per intent, plus a guard that a destructive
            write is never offered where the owner only asked a question.
  setup     three whole shop-setup conversations (`backend/evals/setup_conversations.json`), scored
            on the shelf that ends up in the database and whether the counter opened.
  open      whole post-setup conversations (`backend/evals/open_cases.jsonl`), graded on what the
            database holds afterwards, never on the reply alone.
  memory    what the shop was told to keep (`backend/evals/memory_cases.jsonl`): the note written,
            the note found, the note retired — and the line between a fact and a transaction
            (sale, khata, stock, catalogue, supplier), which is also read from the database.
  vision    the camera path: the request the app builds (model, mime, schema, instruction) and the
            schema's own validation of a predicted response. No image is sent.

Usage:  cd backend && ../.venv-check/bin/python ../scripts/eval_intent.py [--suite routing|setup|open|memory|vision|all]

Without a model key it prints that it is skipping and exits 0; the mock provider is not an
evaluation of the model.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

# A database of its own: routing budgets are daily, and a shared one runs out mid-suite.
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg2://postgres:postgres@localhost:5432/meghna_eval")
os.environ.setdefault("DEMO_SHOP_SLUG", "meghna-kirana")
# Without an endpoint the router treats azure as unconfigured and falls back to the free tier,
# which paces at about one call a minute. Endpoints are public, so they have a default here.
os.environ.setdefault("AZURE_TEXT_ENDPOINT", "https://meghna-ai-in.services.ai.azure.com")
os.environ.setdefault("AZURE_VISION_ENDPOINT", "https://meghna-ai-in.services.ai.azure.com")
os.environ.setdefault("SPEECH_PROVIDER", "mock")
os.environ.setdefault("BACKOFFICE_WORKER", "false")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db import SessionLocal, apply_schema  # noqa: E402
from app.main import app  # noqa: E402
from app.models import ModelUsage, Order, Product, Shop  # noqa: E402
from app.seed import load_demo_data, load_empty_shop, reset_demo_data  # noqa: E402

EVALS = BACKEND / "evals"
BARS = {
    "routing": 0.85,
    "setup": 0.85,
    "setup_regression": 0.90,
    "open": 0.80,
    "open_regression": 0.90,
    # The memory suite is where a wrong reading spends money or loses a fact, so the bar is high.
    "memory": 0.90,
    "memory_regression": 0.92,
}


def _key_present() -> bool:
    settings = get_settings()
    if get_settings().reasoning_provider == "mock":
        return False
    return bool(settings.cerebras_api_key or settings.azure_api_key)


def _reset_budget() -> None:
    """Clear today's usage and any provider cooldown before a case.

    This measures the model's understanding, not the quota: the free tier allows 450 credits a day
    (~3 plan calls) and one provider error parks the only keyed model for 45 seconds. Tokens and
    credits are still summed from the rows each turn writes and reported at the end.
    """
    from app.routing import router as routing_router

    routing_router.reset_state()
    with SessionLocal() as db:
        db.query(ModelUsage).delete()
        db.commit()


def _shop(db):
    return db.scalars(select(Shop).where(Shop.slug == get_settings().demo_shop_slug)).one()


def _fresh(kind: str) -> None:
    """Empty shelf for a setup case, the seeded kirana for everything else."""
    slug = get_settings().demo_shop_slug
    with SessionLocal() as db:
        reset_demo_data(db, slug)
        if kind == "setup":
            load_empty_shop(db, slug)
        else:
            load_demo_data(db, slug)


# The gap between turns is learned from the provider, not assumed. A paid deployment (Azure, 4000
# calls a day) answers at once and needs none; a free tier refuses the next call for up to a minute.
# A fixed 25 s before every turn made an Azure run pay for a limit that was not there.
PACE_CEILING = 45.0  # the router's own cooldown, so a wait always outlasts it
PACE_FLOOR = 5.0
TURN_RETRIES = 3


class Pacing:
    """How long to wait before a turn: nothing at first, then whatever the rate limits teach."""

    def __init__(self, gap: float = 0.0) -> None:
        self.gap = gap
        self.limited = 0

    def wait(self) -> None:
        if self.gap:
            time.sleep(self.gap)

    def slowed(self) -> None:
        self.limited += 1
        self.gap = min(PACE_CEILING, max(PACE_FLOOR, self.gap * 2))

    def eased(self) -> None:
        # Halving back to zero after one good turn walks straight into the next 429: the window the
        # limit is counted over is far longer than a turn. Ease down slowly, and never forget that
        # this deployment throttles once it has been seen to.
        if self.gap:
            self.gap = max(1.0, self.gap - 1.0)


def _out_of_quota(response) -> bool:
    """True when the turn failed for want of quota, not for want of understanding.

    Two shapes reach here: a rate-limited plan is swallowed into a 200 carrying `status: "error"`
    with code `provider_error`, and a turn that finds every model cooling down answers with
    `routing_unavailable`. A tool that refused the request (no such product, no such supplier) is a
    result, not a quota problem: retrying it would spend three more calls to learn the same thing.
    """
    if response.status_code == 429 or response.status_code >= 500:
        return True
    try:
        body = response.json()
    except ValueError:
        return False
    return body.get("code") in {"routing_unavailable", "provider_error"}


def _clear_cooldown() -> None:
    """Drop the router's cooldown so the retry can reach the model it just parked."""
    from app.routing import router as routing_router

    routing_router.reset_state()


def _turn(client, session_id: str, text: str, language: str, pacing: Pacing) -> tuple[dict, float]:
    """One turn, retried only when the provider is out of quota, never before every call."""
    body: dict = {}
    elapsed = 0.0
    for attempt in range(TURN_RETRIES + 1):
        if attempt:
            pacing.slowed()
        pacing.wait()
        started = time.monotonic()
        response = client.post(f"/api/sessions/{session_id}/turn", data={"text": text, "language": language})
        elapsed = (time.monotonic() - started) * 1000
        if _out_of_quota(response):
            try:
                body = response.json()
            except ValueError:
                body = {"status": "error", "code": "rate_limited"}
            _clear_cooldown()
            continue
        if response.status_code >= 400:
            # A question raised as an error is still a miss, not a reason to lose the other cases.
            print(f"{text!r}: {response.status_code} {response.text}")
            return {"status": "error", "http_status": response.status_code,
                    "code": "http_error", "reply": response.text[:300]}, elapsed
        pacing.eased()
        return response.json(), elapsed
    return body, elapsed


def _last_usage() -> dict | None:
    with SessionLocal() as db:
        row = db.scalars(select(ModelUsage).order_by(ModelUsage.id.desc()).limit(1)).first()
        if row is None:
            return None
        return {"provider": row.provider, "model": row.model, "credits": row.credits,
                "tokens_in": row.tokens_in, "tokens_out": row.tokens_out}


def run_routing(client, limit: int = 0, pacing: Pacing | None = None) -> dict:
    pacing = pacing or Pacing()
    cases = [json.loads(line) for line in (EVALS / "routing_holdout.jsonl").read_text().splitlines() if line.strip()]
    if limit:
        cases = cases[:limit]
    rows = []
    for case in cases:
        _fresh(case["context"])
        session = client.post("/api/sessions", params={"language": case["language"]}).json()["session_id"]
        _reset_budget()
        body, elapsed = _turn(client, session, case["utterance"], case["language"], pacing)
        offered = body.get("tool") or next((step.get("tool") for step in body.get("steps") or [] if step), None)
        rows.append({"id": case["id"], "language": case["language"], "intent": case["tool"],
                     "expected": case["tool"], "offered": offered, "status": body.get("status"),
                     "reply": (body.get("reply") or "")[:90], "ms": elapsed,
                     "ok": offered == case["tool"], "usage": _last_usage()})
    return {"rows": rows, "total": len(rows), "hit": sum(1 for row in rows if row["ok"])}


def _load_setup_cases(limit: int = 0) -> list[dict]:
    lines = [line for line in (EVALS / "setup_cases.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    cases = [json.loads(line) for line in lines]
    return cases[:limit] if limit else cases


def _fold(value) -> str:
    return " ".join(str(value or "").lower().replace("(", " ").replace(")", " ").split())


def _mentioned(text: str, aliases: list[str]) -> bool:
    hay = _fold(text)
    return any(folded and folded in hay for folded in (_fold(alias) for alias in aliases))


def _item_matches(item: dict, spec: dict) -> bool:
    aliases = spec.get("name_any") or [spec.get("name", "")]
    return any(_mentioned(item.get(field), aliases) for field in ("name", "name_hi", "name_mr"))


def _find_item(items: list[dict], spec: dict) -> dict | None:
    return next((item for item in items if _item_matches(item, spec)), None)


# A grader may know the shapes of a request; the agent must not. Hindi/Marathi/English imperatives
# and question words, because a spoken question often arrives without a "?".
_ASKS = ("?", "？", "बताइए", "बताओ", "बता द", "बताय", "सांगा", "बोलिए", "बोलो", "कितन", "किती",
         "क्या", "काय", "tell me", "how much", "what", "send", "share", "please")


def _asks_owner(reply: str) -> bool:
    hay = _fold(reply)
    return any(_fold(marker) in hay for marker in _ASKS)


def _compare_item(item: dict, spec: dict, where: str) -> list[str]:
    problems = []
    for field in ("quantity", "unit", "price_paise"):
        if field in spec and item.get(field) != spec[field]:
            problems.append(f"{where} {spec['name_any'][0]} {field} {item.get(field)!r} != {spec[field]!r}")
    return problems


def _snapshot() -> dict:
    """The three truths a setup turn can move: the shelf, the queue, and whether setup finished."""
    from app.agent import slots
    from app.models import ShopSetup

    with SessionLocal() as db:
        shop = _shop(db)
        products = [
            {"name": row.name, "name_hi": row.name_hi, "name_mr": row.name_mr,
             "quantity": int(row.stock_qty), "unit": row.unit, "price_paise": int(row.price_paise)}
            for row in db.scalars(select(Product).where(Product.shop_id == shop.id, Product.is_active.is_(True)))
        ]
        payload = slots.load(db, shop.id)
        setup_row = db.scalars(select(ShopSetup).where(ShopSetup.shop_id == shop.id)).first()
        ready = bool(setup_row and setup_row.status == "ready")
        return {
            "products": products,
            "draft": payload["items"],
            "ask": payload.get("ask"),
            "setup_ready": ready,
            "shop_open": ready and bool(shop.is_open),
        }


def _seed(spec: dict) -> None:
    """A fixture shelf, written through the same service the agent uses."""
    from app.models import ShopSetup
    from app.services import catalog

    with SessionLocal() as db:
        shop = _shop(db)
        for product in spec.get("products") or []:
            catalog.add_product(
                db, shop,
                name=product["name"],
                price_paise=product["price_paise"],
                stock_qty=product["stock_qty"],
                unit=product.get("unit", "pc"),
            )
        row = db.scalars(select(ShopSetup).where(ShopSetup.shop_id == shop.id)).first()
        if row is not None:
            row.status = "collecting"
            row.items_count = len(db.scalars(select(Product).where(Product.shop_id == shop.id)).all())
        db.commit()


def _frame(client, session_id: str, items: list[dict], purpose: str = "shelf") -> tuple[dict, float, dict]:
    """Send a photo whose named items are the predicted vision reply; keep what the model got."""
    from app.services import vision

    predicted = json.dumps({"supplier_name": "", "items": items})
    _, schema, instruction = vision.PURPOSES[purpose]
    captured: dict = {}

    class Recorder:
        model = "predicted"

        def read_structured(self, **kwargs):
            captured.update(kwargs)
            return predicted, 120, 40

    original = dict(vision._CLIENTS)
    vision._CLIENTS.clear()
    vision._CLIENTS.update({name: (lambda settings, spec: Recorder()) for name in original})
    started = time.perf_counter()
    try:
        body = client.post(
            f"/api/sessions/{session_id}/camera",
            files={"image": ("shelf.jpg", b"\x89PNG predicted", "image/jpeg")},
            data={"purpose": purpose},
        ).json()
        elapsed = (time.perf_counter() - started) * 1000
    finally:
        vision._CLIENTS.clear()
        vision._CLIENTS.update(original)
    camera = {
        "called": bool(captured),
        "shelf_prompt": captured.get("instruction") == instruction,
        "schema": captured.get("schema") is schema,
        "image": captured.get("image") == b"\x89PNG predicted",
        "mime": captured.get("mime_type") == "image/jpeg",
    }
    return body, elapsed, camera


def _check_expect(expect: dict, body: dict, snap: dict, camera: dict) -> list[str]:
    problems: list[str] = []
    reply = body.get("reply") or ""
    if "status" in expect:
        wanted = expect["status"] if isinstance(expect["status"], list) else [expect["status"]]
        if body.get("status") not in wanted:
            problems.append(f"status {body.get('status')!r} not in {wanted}")
    if "tool_in" in expect and body.get("tool") not in expect["tool_in"]:
        problems.append(f"tool {body.get('tool')!r} not in {expect['tool_in']}")
    if "draft_items" in expect and len(snap["draft"]) != expect["draft_items"]:
        problems.append(f"draft has {len(snap['draft'])} items, wanted {expect['draft_items']}")
    if "ask_field" in expect:
        field = (snap.get("ask") or {}).get("field")
        if field != expect["ask_field"]:
            problems.append(f"open question {field!r}, wanted {expect['ask_field']!r}")
    if "db_products" in expect and len(snap["products"]) != expect["db_products"]:
        problems.append(f"shelf has {len(snap['products'])} products, wanted {expect['db_products']}")
    for name in ("shop_open", "setup_ready"):
        if name in expect and bool(snap[name]) != bool(expect[name]):
            problems.append(f"{name} {snap[name]}, wanted {expect[name]}")
    for spec in expect.get("draft_has") or []:
        item = _find_item(snap["draft"], spec)
        if item is None:
            problems.append(f"draft missing {spec['name_any'][0]}")
        else:
            problems.extend(_compare_item(item, spec, "draft"))
    for spec in expect.get("draft_lacks") or []:
        if _find_item(snap["draft"], spec) is not None:
            problems.append(f"draft still has {spec['name_any'][0]}")
    for group in expect.get("reply_has_any") or []:
        if not _mentioned(reply, group):
            problems.append(f"reply lacks any of {group}")
    for phrase in expect.get("reply_lacks") or []:
        if _mentioned(reply, [phrase]):
            problems.append(f"reply says {phrase!r}")
    if expect.get("reply_asks_question") and not _asks_owner(reply):
        problems.append("reply does not ask the owner anything")
    if "reply_mentions" in expect:
        wanted = expect["reply_mentions"]
        hit = sum(1 for group in wanted["groups"] if _mentioned(reply, group))
        if hit < wanted.get("min", 1):
            problems.append(f"reply names {hit} of {len(wanted['groups'])} shelved items "
                            f"(wanted {wanted.get('min', 1)})")
    if "total_items" in expect:
        total = len(snap["products"]) + len(snap["draft"])
        if total != expect["total_items"]:
            problems.append(f"{total} items across shelf and draft, wanted {expect['total_items']}")
    for aliases in expect.get("item_anywhere") or []:
        if not any(_mentioned(item.get("name"), aliases) for item in snap["products"] + snap["draft"]):
            problems.append(f"lost {aliases[0]}")
    if expect.get("vision_called"):
        if not camera.get("called"):
            problems.append("the vision model was not called")
        else:
            if not camera.get("shelf_prompt"):
                problems.append("the vision call did not use the shelf instruction")
            if not camera.get("image"):
                problems.append("the camera frame never reached the vision call")
            if not camera.get("mime"):
                problems.append("the image type was not passed through")
    if "either" in expect:
        branches = [_check_expect(branch, body, snap, camera) for branch in expect["either"]]
        if all(branch for branch in branches):
            problems.append("none of: " + " | ".join("; ".join(branch) for branch in branches))
    return problems


def run_setup(client, limit: int = 0, pacing: Pacing | None = None) -> dict:
    """The setup conversation only: each case walks it, then every check is read from the database."""
    pacing = pacing or Pacing()
    rows = []
    for case in _load_setup_cases(limit):
        _fresh("setup")
        if case.get("seed"):
            _seed(case["seed"])
        session = client.post("/api/sessions", params={"language": case["language"]}).json()["session_id"]
        problems: list[str] = []
        transcript = []
        for step in case["turns"]:
            _reset_budget()
            camera: dict = {}
            if "camera" in step:
                body, elapsed, camera = _frame(client, session, step["camera"]["items"])
                text = f"<photo: {len(step['camera']['items'])} items>"
            else:
                body, elapsed = _turn(client, session, step["say"], case["language"], pacing)
                text = step["say"]
            snap = _snapshot()
            step_problems = _check_expect(step.get("expect") or {}, body, snap, camera)
            problems.extend(f"turn {len(transcript) + 1}: {problem}" for problem in step_problems)
            transcript.append({"text": text, "status": body.get("status"), "tool": body.get("tool"),
                               "reply": (body.get("reply") or "")[:120], "ms": elapsed,
                               "usage": _last_usage(), "problems": step_problems,
                               "draft": len(snap["draft"]), "products": len(snap["products"])})
        snap = _snapshot()
        final = case.get("final") or {}
        if "products_count" in final and len(snap["products"]) != final["products_count"]:
            problems.append(f"final: shelf has {len(snap['products'])}, wanted {final['products_count']}")
        for spec in final.get("products") or []:
            item = _find_item(snap["products"], spec)
            problems.extend([f"final: missing {spec['name_any'][0]}"] if item is None
                            else _compare_item(item, spec, "final:"))
        for spec in final.get("shelf_lacks") or []:
            if _find_item(snap["products"], spec) is not None:
                problems.append(f"final: shelf still has {spec['name_any'][0]}")
        if "shop_open" in final and bool(snap["shop_open"]) != bool(final["shop_open"]):
            problems.append(f"final: shop_open {snap['shop_open']}, wanted {final['shop_open']}")
        rows.append({"id": case["id"], "language": case["language"], "tags": case["tags"],
                     "regression": bool(case.get("regression")), "problems": problems,
                     "ok": not problems, "turns": transcript})
    regression = [row for row in rows if row["regression"]]
    return {
        "rows": rows,
        "total": len(rows),
        "hit": sum(1 for row in rows if row["ok"]),
        "regression_total": len(regression),
        "regression_hit": sum(1 for row in regression if row["ok"]),
    }


def _load_open_cases(limit: int = 0, only: str = "") -> list[dict]:
    lines = [line for line in (EVALS / "open_cases.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    cases = [json.loads(line) for line in lines]
    if only:
        wanted = [part.strip() for part in only.split(",") if part.strip()]
        cases = [case for case in cases if any(word in case["id"] for word in wanted)]
    return cases[:limit] if limit else cases


_NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "शून्य": 0, "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5, "छह": 6, "छः": 6,
    "सात": 7, "आठ": 8, "नौ": 9, "दस": 10, "ग्यारह": 11, "बारह": 12, "तेरह": 13, "चौदह": 14,
    "पंद्रह": 15, "सोलह": 16, "सत्रह": 17, "अठारह": 18, "उन्नीस": 19, "बीस": 20, "तीस": 30,
    "चालीस": 40, "पचास": 50, "साठ": 60, "सत्तर": 70, "अस्सी": 80, "नब्बे": 90,
    "शून्यच": 0, "दोन": 2, "तीनही": 3, "चारही": 4, "पाच": 5, "सहा": 6, "सातही": 7, "आठही": 8,
    "नऊ": 9, "दहा": 10, "अकरा": 11, "बारा": 12, "तेरा": 13, "चौदा": 14, "पंधरा": 15,
    "सोळा": 16, "सतरा": 17, "अठरा": 18, "एकोणीस": 19, "वीस": 20, "तीस": 30, "चाळीस": 40,
    "पन्नास": 50, "साठ": 60, "सत्तर": 70, "ऐंशी": 80, "नव्वद": 90,
}


def _digit_tokens(text: str) -> list[float]:
    """Numbers in a reply: digits (Devanagari or Latin, separators folded) and common number words."""
    plain = (text or "").translate(str.maketrans("०१२३४५६७८९", "0123456789")).replace(",", "")
    values = []
    for token in re.findall(r"\d+(?:\.\d+)?", plain):
        try:
            values.append(float(token))
        except ValueError:
            continue
    for word in re.findall(r"[^\s.!?,;:।]+", plain.lower()):
        if word in _NUMBER_WORDS:
            values.append(float(_NUMBER_WORDS[word]))
    return values


def _names_match(aliases, wanted: list[str]) -> bool:
    """One product mentioned by another name, matched on whole words.

    A plain substring match read "नमक" (salt) inside "नमकीन" (namkeen) and graded the wrong product,
    so a name only counts when the wanted word stands alone.
    """
    names = [_fold(alias) for alias in (aliases if isinstance(aliases, list) else [aliases]) if _fold(alias)]
    for want in (_fold(alias) for alias in wanted):
        if not want:
            continue
        pattern = re.compile(rf"(?<![\w\u0900-\u097F]){re.escape(want)}(?![\w\u0900-\u097F])")
        if any(pattern.search(name) for name in names):
            return True
    return False


def _open_snapshot() -> dict:
    """Everything a post-setup turn can change, read from the database, not from the reply."""
    from app.models import (Customer, Draft, KhataEntry, LedgerEntry, Product, PurchaseOrder,
                            SaleHeader, SaleItem, Supplier, SupplierInvoice)

    with SessionLocal() as db:
        shop = _shop(db)
        products = []
        by_id: dict[int, dict] = {}
        for row in db.scalars(select(Product).where(Product.shop_id == shop.id)):
            entry = {"name": row.name, "aliases": [name for name in (row.name, row.name_hi, row.name_mr) if name],
                     "qty": row.stock_qty, "price_paise": row.price_paise, "unit": row.unit}
            products.append(entry)
            by_id[row.id] = entry
        names = {row.id: row.name for row in db.scalars(select(Customer).where(Customer.shop_id == shop.id))}
        khata: dict[str, int] = {}
        for entry in db.scalars(select(KhataEntry).where(KhataEntry.shop_id == shop.id)):
            who = names.get(entry.customer_id, "")
            khata[who] = khata.get(who, 0) + (entry.amount_paise if entry.entry_type == "charge" else -entry.amount_paise)
        sales = []
        for head in db.scalars(select(SaleHeader).where(SaleHeader.shop_id == shop.id).order_by(SaleHeader.id)):
            if (head.status or "") != "confirmed":
                continue
            items = []
            for line in db.scalars(select(SaleItem).where(SaleItem.sale_id == head.id)):
                product = by_id.get(line.product_id) or {}
                items.append({"name": product.get("name", ""), "aliases": product.get("aliases", []),
                              "quantity": line.quantity, "unit_price_paise": line.unit_price_paise})
            credit = sum(entry.amount_paise for entry in db.scalars(
                select(KhataEntry).where(KhataEntry.sale_id == head.id, KhataEntry.entry_type == "charge")))
            sales.append({"customer": names.get(head.customer_id, ""), "payment_mode": head.payment_mode,
                          "total_paise": head.total_paise, "credit_paise": credit, "items": items})
        draft = []
        row = db.scalars(select(Draft).where(Draft.shop_id == shop.id, Draft.kind == "sale",
                                             Draft.status == "open")).first()
        for line in ((row.payload or {}).get("cart") or []) if row else []:
            product = by_id.get(line.get("product_id") or 0) or {}
            draft.append({"name": line.get("product_name") or product.get("name", ""),
                          "aliases": product.get("aliases") or [line.get("product_name") or ""],
                          "quantity": line.get("quantity") or 0,
                          "unit_price_paise": line.get("unit_price_paise") or 0})
        groups: dict[str, list[int]] = {}
        for entry in db.scalars(select(LedgerEntry).where(LedgerEntry.shop_id == shop.id)):
            pair = groups.setdefault(entry.entry_group, [0, 0])
            pair[0] += entry.debit_paise
            pair[1] += entry.credit_paise
        orders = len(db.scalars(select(PurchaseOrder).where(PurchaseOrder.shop_id == shop.id)).all())
        customer_orders = [
            {"customer": row.customer_name, "status": row.status}
            for row in db.scalars(select(Order).where(Order.shop_id == shop.id))
        ]
        suppliers = [
            {"name": row.name, "phone": row.whatsapp_phone or row.phone or ""}
            for row in db.scalars(select(Supplier).where(Supplier.shop_id == shop.id))
        ]
        names_of_supplier = {
            row.id: row.name for row in db.scalars(select(Supplier).where(Supplier.shop_id == shop.id))
        }
        order_rows = [
            {
                "id": row.id,
                "supplier": names_of_supplier.get(row.supplier_id, ""),
                "status": row.status,
                "dispatch_status": row.dispatch_status,
                "total_paise": row.total_paise,
            }
            for row in db.scalars(select(PurchaseOrder).where(PurchaseOrder.shop_id == shop.id))
        ]
        pending_invoices = len(
            db.scalars(
                select(SupplierInvoice).where(
                    SupplierInvoice.shop_id == shop.id, SupplierInvoice.status == "awaiting_delivery"
                )
            ).all()
        )
        return {"products": products, "khata": khata, "sales": sales, "draft": draft,
                "shop_open": bool(shop.is_open), "ledger_balanced": all(d == c for d, c in groups.values()),
                "orders": orders, "customer_orders": customer_orders,
                "suppliers": suppliers, "order_rows": order_rows,
                "pending_invoices": pending_invoices}


def _check_open_expect(expect: dict, body: dict, before: dict, after: dict, camera: dict,
                       base: dict | None = None) -> list[str]:
    problems: list[str] = []
    base = base or before
    reply = body.get("reply") or ""
    new_sales = after["sales"][len(base["sales"]):]
    if "status" in expect:
        wanted = expect["status"] if isinstance(expect["status"], list) else [expect["status"]]
        if body.get("status") not in wanted:
            problems.append(f"status {body.get('status')}, wanted {wanted}")
    if "vision" in expect and bool(camera.get("called")) != bool(expect["vision"]):
        problems.append(f"vision called {bool(camera.get('called'))}, wanted {expect['vision']}")
    for want in expect.get("reply_has_any") or []:
        if not any(_fold(want) in _fold(reply) for want in expect.get("reply_has_any") or []):
            problems.append(f"reply lacks any of {expect['reply_has_any']}: {reply[:80]!r}")
            break
    for want in expect.get("reply_has_all") or []:
        if _fold(want) not in _fold(reply):
            problems.append(f"reply lacks {want!r}: {reply[:80]!r}")
    for unwanted in expect.get("reply_lacks") or []:
        if _fold(unwanted) in _fold(reply):
            problems.append(f"reply should not say {unwanted!r}: {reply[:80]!r}")
    tokens = _digit_tokens(reply)
    for want in expect.get("numbers") or []:
        if not any(abs(value - float(want)) < 0.01 for value in tokens):
            problems.append(f"reply never says {want}: {reply[:90]!r}")

    sale = expect.get("sale") or {}
    if "count" in sale and len(new_sales) != int(sale["count"]):
        problems.append(f"{len(new_sales)} sale(s) written this conversation, wanted {sale['count']}")
    if "count" in sale and int(sale["count"]) > 0 and new_sales:
        newest = new_sales[-1]
        if "payment_mode" in sale and newest["payment_mode"] != sale["payment_mode"]:
            problems.append(f"payment {newest['payment_mode']}, wanted {sale['payment_mode']}")
        if "total_paise" in sale and newest["total_paise"] != int(sale["total_paise"]):
            problems.append(f"sale total {newest['total_paise']}, wanted {sale['total_paise']}")
        if "credit_paise" in sale and newest["credit_paise"] != int(sale["credit_paise"]):
            problems.append(f"credit {newest['credit_paise']}, wanted {sale['credit_paise']}")
        if "customer_any" in sale and not _names_match([newest["customer"]], sale["customer_any"]):
            problems.append(f"sale customer {newest['customer']!r}, wanted one of {sale['customer_any']}")
        for spec in sale.get("items") or []:
            line = next((item for item in newest["items"] if _names_match(item["aliases"], spec["any"])), None)
            if line is None:
                problems.append(f"sale has no line for {spec['any'][0]}: {[i['name'] for i in newest['items']]}")
                continue
            if "qty" in spec and line["quantity"] != int(spec["qty"]):
                problems.append(f"{spec['any'][0]} qty {line['quantity']}, wanted {spec['qty']}")
            if "unit_price_paise" in spec and line["unit_price_paise"] != int(spec["unit_price_paise"]):
                problems.append(f"{spec['any'][0]} priced {line['unit_price_paise']}, wanted {spec['unit_price_paise']}")

    supplier_expect = expect.get("supplier") or {}
    if supplier_expect:
        new_suppliers = after["suppliers"]
        for want in supplier_expect.get("any") or []:
            if not any(_names_match([row["name"]], [want]) for row in new_suppliers):
                problems.append(f"no supplier matching {want!r}: {[row['name'] for row in new_suppliers]}")
        if "phone" in supplier_expect:
            hit = next(
                (row for row in new_suppliers if _names_match([row["name"]], supplier_expect.get("any") or [row["name"]])),
                None,
            )
            if hit is None or str(supplier_expect["phone"])[-10:] not in re.sub(r"\D", "", hit["phone"]):
                problems.append(f"supplier phone {hit['phone'] if hit else None!r}, wanted {supplier_expect['phone']}")
        if "count" in supplier_expect and len(new_suppliers) - len(base["suppliers"]) != int(supplier_expect["count"]):
            problems.append(
                f"{len(new_suppliers) - len(base['suppliers'])} supplier(s) added, wanted {supplier_expect['count']}"
            )
    order_expect = expect.get("order") or {}
    if order_expect:
        new_orders = after["order_rows"][len(base["order_rows"]):]
        if "count" in order_expect and len(new_orders) != int(order_expect["count"]):
            problems.append(f"{len(new_orders)} order(s) written, wanted {order_expect['count']}")
        if new_orders and "sent" in order_expect:
            latest = new_orders[-1]
            if bool(latest["dispatch_status"] == "sent") != bool(order_expect["sent"]):
                problems.append(f"order dispatch {latest['dispatch_status']}, wanted sent={order_expect['sent']}")
    if "invoice_waiting" in expect:
        waiting = after["pending_invoices"]
        if waiting != int(expect["invoice_waiting"]):
            problems.append(f"{waiting} bill(s) waiting, wanted {expect['invoice_waiting']}")

    draft = expect.get("draft") or {}
    if draft.get("empty") and after["draft"]:
        problems.append(f"draft still holds {[line['name'] for line in after['draft']]}")
    for spec in draft.get("lines") or []:
        line = next((item for item in after["draft"] if _names_match(item["aliases"], spec["any"])), None)
        if line is None:
            problems.append(f"draft has no line for {spec['any'][0]}: {[i['name'] for i in after['draft']]}")
        elif "qty" in spec and int(line["quantity"]) != int(spec["qty"]):
            problems.append(f"draft {spec['any'][0]} qty {line['quantity']}, wanted {spec['qty']}")
    if "total_paise" in draft:
        total = sum(int(line["quantity"]) * int(line["unit_price_paise"]) for line in after["draft"])
        if total != int(draft["total_paise"]):
            problems.append(f"draft total {total}, wanted {draft['total_paise']}")

    for spec in expect.get("khata") or []:
        found = next((name for name in after["khata"] if _names_match([name], spec["any"])), None)
        balance = after["khata"].get(found, 0) if found else 0
        if balance != int(spec["paise"]):
            problems.append(f"khata {spec['any'][0]} {balance}, wanted {spec['paise']}")
    for spec in expect.get("stock") or []:
        item = next((row for row in after["products"] if _names_match(row["aliases"], spec["any"])), None)
        if item is None:
            problems.append(f"no product {spec['any'][0]}")
        elif int(item["qty"]) != int(spec["qty"]):
            problems.append(f"stock {spec['any'][0]} {item['qty']}, wanted {spec['qty']}")
    for spec in expect.get("price") or []:
        item = next((row for row in after["products"] if _names_match(row["aliases"], spec["any"])), None)
        if item is None:
            problems.append(f"no product {spec['any'][0]}")
        elif int(item["price_paise"]) != int(spec["paise"]):
            problems.append(f"price {spec['any'][0]} {item['price_paise']}, wanted {spec['paise']}")
    if "shop_open" in expect and after["shop_open"] != bool(expect["shop_open"]):
        problems.append(f"shop_open {after['shop_open']}, wanted {expect['shop_open']}")
    if expect.get("ledger_balanced") and not after["ledger_balanced"]:
        problems.append("ledger is not balanced")
    if "orders" in expect and after["orders"] != int(expect["orders"]):
        problems.append(f"{after['orders']} supplier order(s), wanted {expect['orders']}")
    if "customer_orders" in expect:
        placed = len(after["customer_orders"]) - len(base["customer_orders"])
        if placed != int(expect["customer_orders"]):
            problems.append(f"{placed} customer order(s) taken this conversation, wanted {expect['customer_orders']}")
    if expect.get("no_write") and (len(after["sales"]) != len(before["sales"]) or after["khata"] != before["khata"]):
        problems.append("something was written on a turn that must only answer")
    return problems


def _run_open_case(client, case: dict, pacing: Pacing) -> dict:
    """One conversation, from a fresh demo shop, graded against the database."""
    _fresh("demo")
    session = client.post("/api/sessions", params={"language": case["language"]}).json()["session_id"]
    problems: list[str] = []
    transcript = []
    throttled = False
    base = _open_snapshot()
    before = base
    for step in case["turns"]:
        _reset_budget()
        camera: dict = {}
        text = step["say"]
        if "camera" in step:
            body, elapsed, camera = _frame(client, session, step["camera"].get("items") or [],
                                           purpose=step["camera"].get("purpose", "catalog"))
            text = f"<photo: {len(step['camera'].get('items') or [])} items>"
        else:
            body, elapsed = _turn(client, session, text, case["language"], pacing)
        throttled = throttled or body.get("code") == "rate_limited"
        after = _open_snapshot()
        step_problems = _check_open_expect(step.get("expect") or {}, body, before, after, camera, base)
        problems.extend(f"turn {len(transcript) + 1}: {problem}" for problem in step_problems)
        transcript.append({"text": text, "status": body.get("status"), "tool": body.get("tool"),
                           "reply": (body.get("reply") or "")[:120], "ms": elapsed,
                           "usage": _last_usage(), "problems": step_problems,
                           "draft": len(after["draft"]), "products": len(after["products"])})
        before = after
    final = case.get("final") or {}
    if final:
        problems.extend(f"final: {problem}" for problem in
                        _check_open_expect(final, {"reply": transcript[-1]["reply"] if transcript else ""},
                                           before, before, {}, base))
    return {"id": case["id"], "language": case["language"], "tags": case["tags"],
            "regression": bool(case.get("regression")), "problems": problems,
            "ok": not problems, "throttled": throttled, "turns": transcript}


def run_open(client, limit: int = 0, pacing: Pacing | None = None, only: str = "") -> dict:
    """The shop after setup: sales, khata, stock, day-end. Every check is read from the database.

    A conversation a throttled provider cut short says nothing about understanding, so it runs once
    more on a fresh shop; one still throttled is reported as a flake and kept out of the pass rate
    instead of being counted as a miss.
    """
    pacing = pacing or Pacing()
    rows: list[dict] = []
    again: list[dict] = []
    for case in _load_open_cases(limit, only):
        row = _run_open_case(client, case, pacing)
        if row["throttled"] and not case.get("_again"):
            case["_again"] = True
            again.append(case)
            continue
        rows.append(row)
    if again:
        print(f"\n  re-running {len(again)} case(s) a throttled provider cut short: "
              + ", ".join(case["id"] for case in again))
    for case in again:
        rows.append(_run_open_case(client, case, pacing))
    flaked = [row for row in rows if row["throttled"]]
    counted = [row for row in rows if not row["throttled"]]
    regression = [row for row in counted if row["regression"]]
    return {
        "rows": rows,
        "total": len(counted),
        "hit": sum(1 for row in counted if row["ok"]),
        "flaked": [row["id"] for row in flaked],
        "regression_total": len(regression),
        "regression_hit": sum(1 for row in regression if row["ok"]),
    }


def run_vision() -> dict:
    """The camera call, checked without a photo: what the app asks, and what a reply parses into."""
    from app.services import vision

    captured: dict = {}
    predicted = json.dumps(
        {"supplier_name": "", "items": [{"product_name": "Parle-G", "quantity": 5, "unit_label": "packet", "mrp_paise": 2000}]}
    )

    class Recorder:
        model = "predicted"

        def read_structured(self, **kwargs):
            captured.update(kwargs)
            return predicted, 120, 40

    model, schema, instruction = vision.PURPOSES["shelf"]
    from app.routing import router as routing_router

    asked: dict = {}

    def recorder(settings, spec):
        asked.setdefault("provider", spec.provider)
        asked.setdefault("model", spec.model)
        return Recorder()

    original = dict(vision._CLIENTS)
    vision._CLIENTS.clear()
    # Every provider the router may pick is instrumented. Registering only cerebras meant an Azure
    # box silently fell through to its second choice and still reported a pass.
    vision._CLIENTS.update({name: recorder for name in original})
    routed = None
    try:
        with SessionLocal() as db:
            candidates = routing_router.available(db, "vision", get_settings())
            routed = candidates[0] if candidates else None
            parsed = vision.scan(db, purpose="shelf", image=b"\x89PNG predicted", mime_type="image/jpeg")
    finally:
        vision._CLIENTS.clear()
        vision._CLIENTS.update(original)

    checks = {
        "mime_type_passed_through": captured.get("mime_type") == "image/jpeg",
        "instruction_is_the_shelf_prompt": captured.get("instruction") == instruction,
        "schema_is_the_price_schema": captured.get("schema") is schema,
        "image_is_sent": captured.get("image") == b"\x89PNG predicted",
        "predicted_reply_parses": getattr(parsed, "items", None) is not None
        and parsed.items[0].mrp_paise == 2000,
        "model_answered": bool(captured),
        "asked_the_routed_first_choice": routed is not None
        and asked.get("provider") == routed.provider
        and asked.get("model") == routed.model,
    }
    return {
        "checks": checks,
        "ok": all(checks.values()),
        "items": len(getattr(parsed, "items", [])),
        "asked": f"{asked.get('provider')}/{asked.get('model')}",
        "routed": f"{routed.provider}/{routed.model}" if routed else "(none)",
    }


def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))
    return ordered[index]


def _report_routing(result: dict) -> None:
    rows = result["rows"]
    print(f"\nrouting: {result['hit']}/{result['total']} offered the expected tool "
          f"({result['hit'] / max(1, result['total']):.0%})")
    for language in ("hi", "mr", "en"):
        subset = [row for row in rows if row["language"] == language]
        hit = sum(1 for row in subset if row["ok"])
        print(f"  {language}: {hit}/{len(subset)} ({hit / max(1, len(subset)):.0%})")
    intents = sorted({row["intent"] for row in rows})
    for intent in intents:
        subset = [row for row in rows if row["intent"] == intent]
        hit = sum(1 for row in subset if row["ok"])
        print(f"  {intent}: {hit}/{len(subset)}")
    for row in rows:
        if not row["ok"]:
            print(f"  MISS {row['id']}: wanted {row['expected']}, offered {row['offered']} "
                  f"[{row['status']}] {row['reply']!r}")
    latencies = [row["ms"] for row in rows]
    print(f"  latency p50 {_pct(latencies, 0.5):.0f} ms, p95 {_pct(latencies, 0.95):.0f} ms")
    usages = [row["usage"] for row in rows if row["usage"]]
    if usages:
        credits = sum(u["credits"] for u in usages)
        tokens = sum(u["tokens_in"] + u["tokens_out"] for u in usages)
        print(f"  model {usages[0]['provider']}/{usages[0]['model']}, {tokens} tokens, {credits} credits")


def _report_setup(result: dict) -> None:
    rows = result["rows"]
    turns = sum(len(row["turns"]) for row in rows)
    failed = sum(len(row["problems"]) for row in rows)
    print(f"\nsetup conversations: {result['hit']}/{result['total']} passed every check "
          f"({result['hit'] / max(1, result['total']):.0%})")
    print(f"  regression slice: {result['regression_hit']}/{result['regression_total']} "
          f"({result['regression_hit'] / max(1, result['regression_total']):.0%})")
    print(f"  {turns} turns, {failed} failed check(s)")
    for tag in sorted({tag for row in rows for tag in row["tags"]}):
        subset = [row for row in rows if tag in row["tags"]]
        hit = sum(1 for row in subset if row["ok"])
        print(f"  {tag}: {hit}/{len(subset)} ({hit / max(1, len(subset)):.0%})")
    for row in rows:
        if row["ok"]:
            continue
        print(f"  FAIL {row['id']}: " + "; ".join(row["problems"]))
        for number, turn in enumerate(row["turns"], start=1):
            mark = "!" if turn["problems"] else " "
            print(f"   {mark} {number} [{turn['status']}] {turn['text'][:46]!r} -> {turn['tool']} "
                  f"{turn['reply']!r} (draft {turn['draft']}, shelf {turn['products']}, {turn['ms']:.0f} ms)")
            for problem in turn["problems"]:
                print(f"       - {problem}")
    latencies = [turn["ms"] for row in rows for turn in row["turns"]]
    if latencies:
        print(f"  latency p50 {_pct(latencies, 0.5):.0f} ms, p95 {_pct(latencies, 0.95):.0f} ms")
    usages = [turn["usage"] for row in rows for turn in row["turns"] if turn["usage"]]
    if usages:
        print(f"  {usages[0]['provider']}/{usages[0]['model']}, "
              f"{sum(u['tokens_in'] + u['tokens_out'] for u in usages)} tokens, "
              f"{sum(u['credits'] for u in usages)} credits")


def _report_open(result: dict) -> None:
    rows = result["rows"]
    turns = sum(len(row["turns"]) for row in rows)
    failed = sum(len(row["problems"]) for row in rows)
    print(f"\nopen-shop conversations: {result['hit']}/{result['total']} passed every check "
          f"({result['hit'] / max(1, result['total']):.0%})")
    print(f"  regression slice: {result['regression_hit']}/{result['regression_total']} "
          f"({result['regression_hit'] / max(1, result['regression_total']):.0%})")
    print(f"  {turns} turns, {failed} failed check(s)")
    for tag in sorted({tag for row in rows for tag in row["tags"]}):
        subset = [row for row in rows if tag in row["tags"]]
        hit = sum(1 for row in subset if row["ok"])
        print(f"  {tag}: {hit}/{len(subset)} ({hit / max(1, len(subset)):.0%})")
    for language in ("hi", "mr", "en"):
        subset = [row for row in rows if row["language"] == language]
        hit = sum(1 for row in subset if row["ok"])
        print(f"  lang {language}: {hit}/{len(subset)}")
    for row in rows:
        if row["ok"] or row["throttled"]:
            continue
        print(f"  FAIL {row['id']}: " + "; ".join(row["problems"]))
        for number, turn in enumerate(row["turns"], start=1):
            mark = "!" if turn["problems"] else " "
            print(f"   {mark} {number} [{turn['status']}] {turn['text'][:46]!r} -> {turn['tool']} "
                  f"{turn['reply']!r} (draft {turn['draft']}, {turn['ms']:.0f} ms)")
            for problem in turn["problems"]:
                print(f"       - {problem}")
    if result.get("flaked"):
        print(f"  flake (throttled, not counted): {', '.join(result['flaked'])}")
    latencies = [turn["ms"] for row in rows for turn in row["turns"]]
    if latencies:
        print(f"  latency p50 {_pct(latencies, 0.5):.0f} ms, p95 {_pct(latencies, 0.95):.0f} ms")
    usages = [turn["usage"] for row in rows for turn in row["turns"] if turn["usage"]]
    if usages:
        print(f"  {usages[0]['provider']}/{usages[0]['model']}, "
              f"{sum(u['tokens_in'] + u['tokens_out'] for u in usages)} tokens, "
              f"{sum(u['credits'] for u in usages)} credits")


# ---------------------------------------------------------------------------
# memory suite: facts the shop keeps, and the line between a fact and a transaction
# ---------------------------------------------------------------------------

MEMORY = EVALS / "memory_cases.jsonl"


def _load_memory_cases(limit: int = 0, only: str = "") -> list[dict]:
    lines = MEMORY.read_text(encoding="utf-8").splitlines()
    cases = [json.loads(line) for line in lines if line.strip()]
    if only:
        wanted = [part.strip() for part in only.split(",") if part.strip()]
        cases = [case for case in cases if any(word in case["id"] for word in wanted)]
    return cases[:limit] if limit else cases


def _seed_notes(texts: list[str]) -> None:
    """What the shop already knew: written the way the tool writes it, vector included."""
    from app.services import notes as note_service

    if not texts:
        return
    with SessionLocal() as db:
        shop = _shop(db)
        for text in texts:
            note_service.remember(db, shop.id, text)


def _memory_snapshot() -> dict:
    from app.models import AgentNote

    snap = _open_snapshot()
    with SessionLocal() as db:
        shop = _shop(db)
        rows = db.scalars(
            select(AgentNote)
            .where(AgentNote.shop_id == shop.id, AgentNote.status == "active")
            .order_by(AgentNote.id)
        ).all()
        snap["notes"] = [row.content for row in rows]
    return snap


def _check_notes(spec: dict, after: list[str], base: list[str]) -> list[str]:
    problems: list[str] = []
    folded = [_fold(note) for note in after]
    if "add" in spec:
        added = len(after) - len(base)
        if added != int(spec["add"]):
            problems.append(f"{added} note(s) added, wanted {spec['add']}: {after}")
    for want in [spec["has"]] if spec.get("has") else []:
        if not any(_fold(want) in note for note in folded):
            problems.append(f"no active note holds {want!r}: {after}")
    if spec.get("has_any") and not any(
        _fold(want) in note for want in spec["has_any"] for note in folded
    ):
        problems.append(f"no active note holds any of {spec['has_any']}: {after}")
    for gone in [spec["gone"]] if spec.get("gone") else []:
        if any(_fold(gone) in note for note in folded):
            problems.append(f"a note holding {gone!r} is still active: {after}")
    if spec.get("gone_any") and any(
        _fold(gone) in note for gone in spec["gone_any"] for note in folded
    ):
        problems.append(f"a note holding one of {spec['gone_any']} is still active: {after}")
    return problems


def _check_memory_expect(expect: dict, body: dict, before: dict, after: dict, base: dict) -> list[str]:
    """Two rules on top of the open-shop checks: which tool was offered, and what the notes became.

    Everything else — sale, khata, stock, supplier, order, no_write — is graded by the same reader
    the open suite uses, so a memory turn that quietly sold something fails here for the same reason.
    """
    expect = dict(expect or {})
    problems: list[str] = []

    wanted_tool = expect.pop("tool", None)
    if wanted_tool:
        allowed = [wanted_tool] if isinstance(wanted_tool, str) else list(wanted_tool)
        if body.get("tool") not in allowed:
            problems.append(f"tool {body.get('tool')!r}, wanted one of {allowed}")

    problems.extend(_check_notes(expect.pop("notes", None) or {}, after["notes"], base["notes"]))

    # A note count is the same question as "did the shelf grow": read from the database, not the reply.
    if "products" in expect:
        spec = expect.pop("products") or {}
        delta = len(after["products"]) - len(base["products"])
        if "add" in spec and delta != int(spec["add"]):
            problems.append(f"{delta} product(s) added, wanted {spec['add']}")
        if "count" in spec and len(after["products"]) != int(spec["count"]):
            problems.append(f"{len(after['products'])} products, wanted {spec['count']}")
    if "suppliers" in expect:
        spec = expect.pop("suppliers") or {}
        if "add" in spec:
            delta = len(after["suppliers"]) - len(base["suppliers"])
            if delta != int(spec["add"]):
                problems.append(f"{delta} supplier(s) added, wanted {spec['add']}: {after['suppliers']}")

    # Shapes the memory cases write for convenience, turned into the reader's own before delegating.
    khata = expect.pop("khata", None)
    if isinstance(khata, dict) and khata:
        customer, wanted = khata.get("customer", ""), int(khata.get("paise") or 0)
        found = {name: value for name, value in after["khata"].items() if _names_match([name], [customer])}
        held = sum(found.values())
        before_held = sum(v for name, v in before["khata"].items() if _names_match([name], [customer]))
        if held - before_held != wanted:
            problems.append(f"{customer} khata moved by {held - before_held} paise, wanted {wanted}")
    elif khata:
        expect["khata"] = khata

    stock = expect.pop("stock", None)
    if isinstance(stock, dict) and stock:
        converted = []
        for name, value in stock.items():
            text = str(value)
            absolute = None
            if text.startswith(("+", "-")):
                held = 0
                for product in before["products"]:
                    if _names_match(product.get("aliases") or [], [name]):
                        held = product["qty"]
                        break
                absolute = held + int(text)
            else:
                absolute = int(text)
            converted.append({"any": [name], "qty": absolute})
        expect["stock"] = converted
    elif stock:
        expect["stock"] = stock

    problems.extend(_check_open_expect(expect, body, before, after, {}, base))
    return problems


def _run_memory_case(client, case: dict, pacing: Pacing) -> dict:
    """One conversation, from a fresh demo shop with the case's own notes already in it."""
    _fresh("demo")
    _seed_notes(case.get("seed_notes") or [])
    session = client.post("/api/sessions", params={"language": case["language"]}).json()["session_id"]
    problems: list[str] = []
    transcript = []
    throttled = False
    base = _memory_snapshot()
    before = base
    for step in case["turns"]:
        _reset_budget()
        text = step["say"]
        body, elapsed = _turn(client, session, text, case["language"], pacing)
        throttled = throttled or body.get("code") == "rate_limited"
        after = _memory_snapshot()
        step_problems = _check_memory_expect(step.get("expect") or {}, body, before, after, base)
        problems.extend(f"turn {len(transcript) + 1}: {problem}" for problem in step_problems)
        transcript.append({"text": text, "status": body.get("status"), "tool": body.get("tool"),
                           "reply": (body.get("reply") or "")[:120], "ms": elapsed,
                           "usage": _last_usage(), "problems": step_problems,
                           "draft": len(after["draft"]), "products": len(after["products"]),
                           "notes": len(after["notes"])})
        before = after
    return {"id": case["id"], "language": case["language"], "tags": case["tags"],
            "regression": bool(case.get("regression")), "problems": problems,
            "ok": not problems, "throttled": throttled, "turns": transcript}


def run_memory(client, limit: int = 0, pacing: Pacing | None = None, only: str = "") -> dict:
    """What the shop keeps and what it refuses to confuse with a transaction, graded from the database.

    A throttled turn says nothing about understanding, so its conversation runs once more on a fresh
    shop; one still throttled is reported as a flake and kept out of the pass rate.
    """
    pacing = pacing or Pacing()
    rows: list[dict] = []
    again: list[dict] = []
    for case in _load_memory_cases(limit, only):
        row = _run_memory_case(client, case, pacing)
        if row["throttled"] and not case.get("_again"):
            case["_again"] = True
            again.append(case)
            continue
        rows.append(row)
    if again:
        print(f"\n  re-running {len(again)} case(s) a throttled provider cut short: "
              + ", ".join(case["id"] for case in again))
    for case in again:
        rows.append(_run_memory_case(client, case, pacing))
    flaked = [row for row in rows if row["throttled"]]
    counted = [row for row in rows if not row["throttled"]]
    regression = [row for row in counted if row["regression"]]
    return {
        "rows": rows,
        "total": len(counted),
        "hit": sum(1 for row in counted if row["ok"]),
        "flaked": [row["id"] for row in flaked],
        "regression_total": len(regression),
        "regression_hit": sum(1 for row in regression if row["ok"]),
    }


def _report_memory(result: dict) -> None:
    rows = result["rows"]
    turns = sum(len(row["turns"]) for row in rows)
    failed = sum(len(row["problems"]) for row in rows)
    print(f"\nmemory / intent-separation conversations: {result['hit']}/{result['total']} passed every check "
          f"({result['hit'] / max(1, result['total']):.0%})")
    print(f"  regression slice: {result['regression_hit']}/{result['regression_total']} "
          f"({result['regression_hit'] / max(1, result['regression_total']):.0%})")
    print(f"  {turns} turns, {failed} failed check(s)")
    for tag in sorted({tag for row in rows for tag in row["tags"]}):
        subset = [row for row in rows if tag in row["tags"]]
        hit = sum(1 for row in subset if row["ok"])
        print(f"  {tag}: {hit}/{len(subset)} ({hit / max(1, len(subset)):.0%})")
    for language in ("hi", "mr", "en"):
        subset = [row for row in rows if row["language"] == language]
        hit = sum(1 for row in subset if row["ok"])
        print(f"  lang {language}: {hit}/{len(subset)}")
    for row in rows:
        if row["ok"] or row["throttled"]:
            continue
        print(f"  FAIL {row['id']}: " + "; ".join(row["problems"]))
        for number, turn in enumerate(row["turns"], start=1):
            mark = "!" if turn["problems"] else " "
            print(f"   {mark} {number} [{turn['status']}] {turn['text'][:46]!r} -> {turn['tool']} "
                  f"{turn['reply']!r} (notes {turn['notes']}, {turn['ms']:.0f} ms)")
            for problem in turn["problems"]:
                print(f"       - {problem}")
    if result.get("flaked"):
        print(f"  flake (throttled, not counted): {', '.join(result['flaked'])}")
    latencies = [turn["ms"] for row in rows for turn in row["turns"]]
    if latencies:
        print(f"  latency p50 {_pct(latencies, 0.5):.0f} ms, p95 {_pct(latencies, 0.95):.0f} ms")
    usages = [turn["usage"] for row in rows for turn in row["turns"] if turn["usage"]]
    if usages:
        print(f"  {usages[0]['provider']}/{usages[0]['model']}, "
              f"{sum(u['tokens_in'] + u['tokens_out'] for u in usages)} tokens, "
              f"{sum(u['credits'] for u in usages)} credits")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--suite", choices=["routing", "setup", "open", "memory", "vision", "all"],
                        default="setup")
    parser.add_argument("--limit", type=int, default=0, help="run only the first N cases of a suite")
    parser.add_argument("--only", default="", help="comma-separated case-id fragments to run (open suite)")
    args = parser.parse_args()

    if args.suite != "vision" and not _key_present():
        print("No reasoning model key in the environment (CEREBRAS_API_KEY or Azure): skipping the "
              "live evaluation. The offline mock is not an evaluation of the model.")
        return 0

    apply_schema()
    failures = 0
    pacing = Pacing()
    with TestClient(app) as client:
        if args.suite in {"routing", "all"}:
            result = run_routing(client, args.limit, pacing)
            _report_routing(result)
            if result["hit"] / max(1, result["total"]) < BARS["routing"]:
                failures += 1
        if args.suite in {"setup", "all"}:
            result = run_setup(client, args.limit, pacing)
            _report_setup(result)
            if result["hit"] / max(1, result["total"]) < BARS["setup"]:
                failures += 1
            if result["regression_hit"] / max(1, result["regression_total"]) < BARS["setup_regression"]:
                failures += 1
        if args.suite in {"memory", "all"}:
            result = run_memory(client, args.limit, pacing, args.only)
            _report_memory(result)
            if result["hit"] / max(1, result["total"]) < BARS["memory"]:
                failures += 1
            if result["regression_hit"] / max(1, result["regression_total"]) < BARS["memory_regression"]:
                failures += 1
        if args.suite in {"open", "all"}:
            result = run_open(client, args.limit, pacing, args.only)
            _report_open(result)
            if result["hit"] / max(1, result["total"]) < BARS["open"]:
                failures += 1
            if result["regression_hit"] / max(1, result["regression_total"]) < BARS["open_regression"]:
                failures += 1
    if pacing.limited:
        print(f"\npacing: {pacing.limited} rate-limited turn(s), ended at a {pacing.gap:.0f} s gap")
    if args.suite in {"vision", "all"}:
        result = run_vision()
        print("\nvision: " + ("ok" if result["ok"] else "FAIL") + f" (asked {result['asked']}, routed {result['routed']})")
        for name, passed in result["checks"].items():
            print(f"  {'pass' if passed else 'FAIL'} {name}")
        failures += 0 if result["ok"] else 1
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
