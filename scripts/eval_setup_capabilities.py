"""Play the twenty closed-shop setup conversations against a live model and a real shelf photo.

    export AZURE_TEXT_ENDPOINT=https://meghna-ai-in.services.ai.azure.com
    export AZURE_VISION_ENDPOINT=https://meghna-ai-in.services.ai.azure.com
    ../.venv-check/bin/python ../scripts/eval_setup_capabilities.py            # all twenty
    ../.venv-check/bin/python ../scripts/eval_setup_capabilities.py --only c03 # one at a time

Every conversation starts from an empty, closed shop and goes through the same endpoints the app
calls (`/api/sessions`, `/turn`, `/camera`), so what passes here is what the counter runs. Nothing is
graded on wording: a step is checked against the queue's open slot, the tool that ran, the rows in
the database, and whether the shop opened.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

os.environ.setdefault("DATABASE_URL", "postgresql+psycopg2://postgres:postgres@localhost:5432/meghna_eval")
os.environ.setdefault("DEMO_SHOP_SLUG", "meghna-kirana")
os.environ.setdefault("AZURE_TEXT_ENDPOINT", "https://meghna-ai-in.services.ai.azure.com")
os.environ.setdefault("AZURE_VISION_ENDPOINT", "https://meghna-ai-in.services.ai.azure.com")
os.environ.setdefault("REASONING_PROVIDER", "azure")
os.environ.setdefault("LLM_PRIORITY", "azure")
os.environ["CEREBRAS_API_KEY"] = ""  # Azure only: a fallback would hide the answer we are grading

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Product, Sale, Shop  # noqa: E402
from app.seed import load_empty_shop, reset_demo_data  # noqa: E402

EVALS = BACKEND / "evals"
REPORTS = ROOT / "reports"
PHOTO = Path(os.environ.get("SETUP_SHELF_PHOTO", EVALS / "fixtures" / "shelf.jpg"))


def _shop(db) -> Shop:
    return db.scalars(select(Shop).where(Shop.slug == get_settings().demo_shop_slug)).one()


def _fresh(case_id: str) -> str:
    """A shop of its own for each conversation: no deleting the demo shop, so no id races."""
    slug = f"cap-{case_id}"
    settings = get_settings()
    old_slug = settings.demo_shop_slug
    settings.demo_shop_slug = slug
    with SessionLocal() as db:
        existing = db.scalars(select(Shop).where(Shop.slug == slug)).first()
        if existing is not None:
            reset_demo_data(db, slug)
        load_empty_shop(db, slug)
    if old_slug == slug:
        raise RuntimeError("a conversation cannot reuse the shop of the one before it")
    return slug


def _frame() -> bytes:
    """The photo as the phone sends it: 900 px on the long edge, JPEG quality 0.72."""
    from PIL import Image

    image = Image.open(PHOTO).convert("RGB")
    image.thumbnail((900, 900))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=72)
    return buffer.getvalue()


def _blank_frame() -> bytes:
    """A table with nothing on it: soft grey light, no products to read."""
    import random

    from PIL import Image, ImageFilter

    random.seed(7)
    image = Image.new("RGB", (900, 900), (176, 168, 154))
    pixels = image.load()
    for y in range(900):
        for x in range(0, 900, 3):
            shade = 168 + random.randint(-9, 9)
            pixels[x, y] = (shade, shade - 6, shade - 18)
    image = image.filter(ImageFilter.GaussianBlur(6))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=72)
    return buffer.getvalue()


def _snapshot() -> dict:
    from app.agent import slots

    with SessionLocal() as db:
        shop = _shop(db)
        products = [
            {"name": row.name, "quantity": int(row.stock_qty or 0), "unit": row.unit,
             "price_paise": int(row.price_paise or 0)}
            for row in db.scalars(select(Product).where(Product.shop_id == shop.id, Product.is_active.is_(True)))
        ]
        sales = len(db.scalars(select(Sale).where(Sale.shop_id == shop.id)).all())
        customers = len(db.scalars(select(Customer).where(Customer.shop_id == shop.id)).all())
        payload = slots.load(db, shop.id)
        return {
            "products": products,
            "draft": [{"name": item.get("name"), "quantity": item.get("quantity"),
                       "unit": item.get("unit"), "price_paise": item.get("price_paise"),
                       "pack": item.get("pack")} for item in payload.get("items") or []],
            "ask": payload.get("ask"),
            "setup_status": payload.get("status"),
            "shop_open": bool(shop.is_open),
            "sales": sales,
            "customers": customers,
        }


def _turn(client, session_id: str, text: str, language: str) -> tuple[dict, float]:
    started = time.monotonic()
    response = client.post(f"/api/sessions/{session_id}/turn", data={"text": text, "language": language})
    elapsed = (time.monotonic() - started) * 1000
    if response.status_code >= 400:
        return {"status": "http_error", "code": str(response.status_code), "reply": response.text[:300]}, elapsed
    return response.json(), elapsed


def _camera(client, session_id: str, payload: bytes, language: str) -> tuple[dict, float]:
    started = time.monotonic()
    response = client.post(
        f"/api/sessions/{session_id}/camera",
        files={"image": ("frame.jpg", payload, "image/jpeg")},
        data={"purpose": "catalog", "language": language},
    )
    elapsed = (time.monotonic() - started) * 1000
    if response.status_code >= 400:
        return {"status": "http_error", "code": str(response.status_code), "reply": response.text[:300]}, elapsed
    return response.json(), elapsed


def _graded_step(body: dict, snap: dict, expect: dict | None) -> list[str]:
    """Only what the state says: the reply's words are the owner's, the queue is the truth."""
    if not expect:
        return []
    problems: list[str] = []
    if "status" in expect and body.get("status") not in expect["status"]:
        problems.append(f"status {body.get('status')!r} not in {expect['status']}")
    if "tool" in expect and body.get("tool") != expect["tool"]:
        problems.append(f"tool {body.get('tool')!r} != {expect['tool']!r}")
    queued = len(snap["draft"])
    if "items" in expect and queued != expect["items"]:
        problems.append(f"queue {queued} != {expect['items']}")
    if "items_min" in expect and queued < expect["items_min"]:
        problems.append(f"queue {queued} < {expect['items_min']}")
    if "camera" in expect and (body.get("data") or {}).get("camera") != expect["camera"]:
        problems.append(f"camera {(body.get('data') or {}).get('camera')!r} != {expect['camera']!r}")
    if expect.get("sale_written") is False and snap["sales"]:
        problems.append(f"{snap['sales']} sale(s) written on a closed shop")
    if "shop_open" in expect and snap["shop_open"] is not expect["shop_open"]:
        problems.append(f"shop_open {snap['shop_open']} != {expect['shop_open']}")
    if expect.get("single_question"):
        reply = body.get("reply") or ""
        if reply.count("?") > 1 or reply.count("？") > 1:
            problems.append(f"{reply.count('?')} questions in one reply")
    if expect.get("mentions_count"):
        reply = (body.get("reply") or "").lower()
        count = len(snap["products"]) + len(snap["draft"])
        if not any(word in reply for word in _count_words(count)):
            problems.append(f"progress count {count} not spoken")
    return problems


_ONES = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
_ONES_HI = ("शून्य", "एक", "दो", "तीन", "चार", "पाँच", "छह", "सात", "आठ", "नौ", "दस")
_ONES_MR = ("शून्य", "एक", "दोन", "तीन", "चार", "पाच", "सहा", "सात", "आठ", "नऊ", "दहा")
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def _count_words(count: int) -> list[str]:
    words = [str(count), str(count).translate(_DEVANAGARI_DIGITS)]
    if count <= 10:
        words += [_ONES[count], _ONES_HI[count], _ONES_MR[count]]
    return words


def _graded_final(snap: dict, expect: dict) -> list[str]:
    problems: list[str] = []
    if "shop_open" in expect and snap["shop_open"] is not expect["shop_open"]:
        problems.append(f"shop_open {snap['shop_open']} != {expect['shop_open']}")
    count = len(snap["products"])
    if "products" in expect and count != expect["products"]:
        problems.append(f"{count} products != {expect['products']}")
    if "products_min" in expect and count < expect["products_min"]:
        problems.append(f"{count} products < {expect['products_min']}")
    if "sales" in expect and snap["sales"] != expect["sales"]:
        problems.append(f"{snap['sales']} sales != {expect['sales']}")
    if "quantities" in expect:
        got = [item["quantity"] for item in snap["products"]]
        if got != expect["quantities"]:
            problems.append(f"quantities {got} != {expect['quantities']}")
    if "quantities_sorted" in expect:
        got = sorted(item["quantity"] for item in snap["products"])
        if got != sorted(expect["quantities_sorted"]):
            problems.append(f"quantities {got} != {expect['quantities_sorted']}")
    if "product_names_contain" in expect:
        names = " ".join(item["name"].lower() for item in snap["products"])
        for wanted in expect["product_names_contain"]:
            if wanted.lower() not in names:
                problems.append(f"no product named like {wanted!r} (shelf: {names or 'empty'})")
    if "shop_name_contains" in expect:
        with SessionLocal() as db:
            name = (_shop(db).name or "").lower()
        if expect["shop_name_contains"] not in name:
            problems.append(f"shop name {name!r} does not carry {expect['shop_name_contains']!r}")
    if expect.get("alias_recorded"):
        from app.models import ProductAlias

        with SessionLocal() as db:
            shop = _shop(db)
            aliases = [row.alias.lower() for row in db.scalars(select(ProductAlias).where(ProductAlias.shop_id == shop.id))]
        if not aliases:
            problems.append("no alias row written")
    return problems


def run_conversation(client, case: dict, frames: dict) -> dict:
    language = case["language"]
    _fresh(case["id"])
    session = client.post("/api/sessions", params={"language": language}).json()["session_id"]
    turns: list[dict] = []
    problems: list[str] = []
    for index, step in enumerate(case["steps"], start=1):
        photo = step.get("photo")
        if photo:
            body, elapsed = _camera(client, session, frames[photo], language)
            said = f"[photo: {photo}]"
        else:
            body, elapsed = _turn(client, session, step["say"], language)
            said = step["say"]
        snap = _snapshot()
        found = _graded_step(body, snap, step.get("expect"))
        problems.extend(f"turn {index}: {line}" for line in found)
        turns.append({
            "index": index, "said": said, "reply": body.get("reply") or body.get("detail") or "",
            "status": body.get("status"), "tool": body.get("tool"), "code": body.get("code"),
            "camera": (body.get("data") or {}).get("camera"), "ms": int(elapsed),
            "queue": snap["draft"], "ask": snap["ask"], "shop_open": snap["shop_open"],
            "products": len(snap["products"]), "problems": found,
        })
    snap = _snapshot()
    problems.extend(f"final: {line}" for line in _graded_final(snap, case["expect"]))
    return {
        "id": case["id"], "capability": case["capability"], "language": language,
        "ok": not problems, "problems": problems, "turns": turns,
        "final": {"products": snap["products"], "shop_open": snap["shop_open"], "sales": snap["sales"]},
    }


def _report(results: list[dict], path: Path) -> None:
    lines = ["# Closed-shop setup capabilities — live run", "",
             f"Run at {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())} against the live model, "
             "a fresh empty shop per conversation, the app's own turn and camera endpoints.", "",
             "| # | Capability | Lang | Result | Turns | Problems |", "|---|---|---|---|---|---|"]
    for row in results:
        mark = "pass" if row["ok"] else "**FAIL**"
        first = row["problems"][0].replace("|", "/") if row["problems"] else ""
        lines.append(f"| {row['id']} | {row['capability']} | {row['language']} | {mark} | "
                     f"{len(row['turns'])} | {first} |")
    passed = sum(1 for row in results if row["ok"])
    lines += ["", f"**{passed}/{len(results)} conversations pass.**", ""]
    for row in results:
        lines += [f"## {row['id']} — {row['capability']}", "",
                  f"Language: {row['language']} · {'pass' if row['ok'] else 'FAIL'}", ""]
        for turn in row["turns"]:
            lines.append(f"- **{turn['index']}. {turn['said']}**  ({turn['status']}, "
                         f"{turn['tool'] or 'no tool'}, {turn['ms']} ms)")
            lines.append(f"  - said: {turn['reply']}")
            if turn["ask"]:
                lines.append(f"  - open slot: item {turn['ask']['item']} {turn['ask']['field']}")
            if turn["queue"]:
                lines.append("  - queue: " + ", ".join(
                    f"{item['name'] or '?'} x{item['quantity']} @{item['price_paise']}" for item in turn["queue"]))
            if turn["problems"]:
                lines.append("  - **problem:** " + "; ".join(turn["problems"]))
        lines += ["", "Final shelf: " + (", ".join(
            f"{item['name']} x{item['quantity']} @{item['price_paise']}" for item in row["final"]["products"])
            or "empty"), f"Shop open: {row['final']['shop_open']} · sales written: {row['final']['sales']}", ""]
        if row["problems"]:
            lines += ["Open problems:", *[f"- {line}" for line in row["problems"]], ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="", help="comma-separated conversation ids or prefixes")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--merge", action="store_true",
                        help="keep the rows of earlier conversations from the last full run")
    args = parser.parse_args()

    data = json.loads((EVALS / "setup_capabilities.json").read_text(encoding="utf-8"))
    cases = data["conversations"]
    if args.only:
        wanted = [part.strip() for part in args.only.split(",") if part.strip()]
        cases = [case for case in cases if any(case["id"].startswith(part) for part in wanted)]
    if args.limit:
        cases = cases[:args.limit]

    frames = {"shelf": _frame(), "blank": _blank_frame()}
    REPORTS.mkdir(exist_ok=True)
    order = [case["id"] for case in data["conversations"]]
    results = []
    known = (REPORTS / "setup-capabilities.json") if args.merge else None
    if known is not None and known.exists():
        results = [row for row in json.loads(known.read_text(encoding="utf-8"))
                   if row["id"] not in {case["id"] for case in cases}]
    with TestClient(app, raise_server_exceptions=False) as client:
        for case in cases:
            print(f"\n=== {case['id']} ({case['language']}) — {case['capability']}", flush=True)
            result = run_conversation(client, case, frames)
            for turn in result["turns"]:
                print(f"  {turn['index']}. {turn['said'][:60]!r} -> {turn['reply'][:150]!r} "
                      f"[{turn['status']}, {turn['tool']}, {turn['ms']} ms]", flush=True)
            print(f"  {'PASS' if result['ok'] else 'FAIL: ' + '; '.join(result['problems'])}", flush=True)
            results.append(result)
            results.sort(key=lambda row: order.index(row["id"]) if row["id"] in order else len(order))
            _report(results, REPORTS / "setup-capabilities.md")
            (REPORTS / "setup-capabilities.json").write_text(
                json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    passed = sum(1 for row in results if row["ok"])
    print(f"\n{passed}/{len(results)} conversations pass. Report: reports/setup-capabilities.md")
    return 0 if passed == len(results) else 1

if __name__ == "__main__":
    raise SystemExit(main())
