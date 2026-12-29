"""Play the fifty open-shop conversations against a live model, each on a shop of its own.

    export AZURE_TEXT_ENDPOINT=https://meghna-ai-in.services.ai.azure.com
    export AZURE_VISION_ENDPOINT=https://meghna-ai-in.services.ai.azure.com
    ../.venv-check/bin/python ../scripts/eval_open_capabilities.py            # all fifty
    ../.venv-check/bin/python ../scripts/eval_open_capabilities.py --only c13 # one at a time

Every conversation starts from an open shop with the shelf in `open_capabilities.json` plus its own
seed (customers, khata, suppliers, past sales, notes), and goes through the same endpoints the app
calls (`/api/sessions`, `/turn`, `/camera`). Nothing is graded on wording: a step is checked against
the tool that ran, what was said when the test asks for it, and the rows left in the database.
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
os.environ["CEREBRAS_API_KEY"] = ""  # Azure only: a fallback would hide the answer being graded

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.agent import drafts  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db import SessionLocal, apply_schema  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    AgentNote,
    Customer,
    KhataEntry,
    Product,
    PurchaseOrder,
    PurchaseOrderItem,
    SaleHeader,
    SaleItem,
    Shop,
    Supplier,
)
from app.seed import _mark_ready, load_empty_shop, reset_demo_data  # noqa: E402
from app.services import customers as customer_service, inventory, ledger, notes, sales  # noqa: E402

EVALS = BACKEND / "evals"
REPORTS = ROOT / "reports"
FIXTURES = EVALS / "fixtures"
SUITE = json.loads((EVALS / "open_capabilities.json").read_text())
SHELF = SUITE["shelf"]


_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

# The shop answers in the language it was spoken to, so a check written in English has to read a
# Hindi or Marathi answer. Word stems, not whole phrases: "नकद" and "nakad" are the same money.
_SCRIPT_WORDS = {
    "नकद": "cash", "नगद": "cash", "रोख": "cash", "कॅश": "cash", "कैश": "cash",
    "यूपीआई": "upi", "युपीआय": "upi", "यूपीआय": "upi", "ऑनलाइन": "online",
    "खाता": "khata", "खाते": "khata", "खाती": "khata", "उधार": "khata", "उधारी": "khata",
    "बंद": "close", "बन्द": "close", "चालू": "open", "खुल": "open",
    "जेब": "pocket", "जेबमें": "pocket",
    "अंक": "digits", "बाकी": "remaining", "उरलेले": "remaining",
}


def _normalise(text: str) -> str:
    """Digits and money words in any script, so a reply check is about meaning, not spelling."""
    lowered = (text or "").translate(_DEVANAGARI_DIGITS).lower()
    for word, english in _SCRIPT_WORDS.items():
        lowered = lowered.replace(word, english)
    return lowered.replace(",", "")


def _shop(db) -> Shop:
    return db.scalars(select(Shop).where(Shop.slug == get_settings().demo_shop_slug)).one()


def _fresh(case_id: int) -> Shop:
    """A shop of its own per conversation, stocked with the suite's shelf and open for the day."""
    slug = f"open-{case_id:02d}"
    with SessionLocal() as db:
        existing = db.scalars(select(Shop).where(Shop.slug == slug)).first()
        if existing is not None:
            reset_demo_data(db, slug)
        shop = load_empty_shop(db, slug)
        for row in SHELF:
            product = Product(
                shop_id=shop.id,
                name=row["name"],
                unit=row["unit"],
                price_paise=int(row["price_paise"]),
                stock_qty=0,
            )
            db.add(product)
            db.commit()
            # Stock lives in the inventory ledger (products.stock_qty mirrors it by trigger), so the
            # shelf is filled through the one stock writer rather than by writing the mirror.
            inventory.record_stock(db, product, delta=int(row["stock"]), reason="adjustment", note="eval shelf")
            db.commit()
        _mark_ready(db, shop, len(SHELF))
        shop.is_open = True
        db.commit()
        db.refresh(shop)
        return shop


def _seed(shop: Shop, case: dict) -> None:
    """Everything the conversation assumes already happened: customers, dues, suppliers, notes."""
    seed = case.get("seed") or {}
    with SessionLocal() as db:
        for row in seed.get("customers", []):
            customer = customer_service.get_or_create_customer(db, shop.id, row["name"])
            if row.get("due_paise"):
                ledger.charge_khata(
                    db, shop_id=shop.id, customer=customer, amount_paise=int(row["due_paise"]),
                    note="opening balance", transcript="eval seed",
                )
            db.commit()
        for row in seed.get("suppliers", []):
            db.add(Supplier(shop_id=shop.id, name=row["name"], phone=row.get("phone") or None))
            db.commit()
        for name, quantity in (seed.get("stock") or {}).items():
            product = db.scalars(select(Product).where(Product.shop_id == shop.id, Product.name == name)).one()
            inventory.set_stock(db, product, quantity=int(quantity), note="eval seed")
            db.commit()
        for row in seed.get("products", []):
            product = Product(
                shop_id=shop.id,
                name=row["name"],
                unit=row.get("unit") or "",
                price_paise=int(row.get("price_paise") or 0),
                stock_qty=0,
            )
            db.add(product)
            db.commit()
            if row.get("stock"):
                inventory.record_stock(
                    db, product, delta=int(row["stock"]), reason="adjustment", note="eval seed"
                )
                db.commit()
        for row in seed.get("notes", []):
            notes.remember(db, shop.id, row)
        for row in seed.get("sales", []):
            product = db.scalars(select(Product).where(Product.shop_id == shop.id, Product.name == row["product"])).one()
            sales.record_sale(
                db, shop=shop, product=product, quantity=int(row["quantity"]),
                payment_mode=row.get("mode", "cash"), transcript="eval seed",
            )
            db.commit()
        if seed.get("supplier_draft"):
            drafts.put(db, shop.id, "add_supplier", dict(seed["supplier_draft"]))
            db.commit()


def _snapshot(shop_id: int) -> dict:
    with SessionLocal() as db:
        shop = db.get(Shop, shop_id)
        products = db.scalars(select(Product).where(Product.shop_id == shop_id)).all()
        sales_rows = db.execute(
            select(SaleHeader.id, SaleHeader.payment_mode, SaleHeader.total_paise, SaleHeader.customer_id)
            .where(SaleHeader.shop_id == shop_id, SaleHeader.status == "confirmed")
        ).all()
        lines = db.execute(
            select(SaleItem.sale_id, Product.name, SaleItem.quantity)
            .join(Product, Product.id == SaleItem.product_id)
            .where(SaleItem.shop_id == shop_id)
        ).all()
        khata = db.execute(
            select(Customer.name, KhataEntry.entry_type, KhataEntry.amount_paise)
            .join(KhataEntry, KhataEntry.customer_id == Customer.id)
            .where(Customer.shop_id == shop_id)
        ).all()
        orders = db.execute(
            select(PurchaseOrder.id, PurchaseOrder.supplier_id, PurchaseOrder.dispatch_status)
            .where(PurchaseOrder.shop_id == shop_id)
        ).all()
        order_lines = db.execute(
            select(PurchaseOrderItem.purchase_order_id, PurchaseOrderItem.name, PurchaseOrderItem.ordered_qty)
            .where(PurchaseOrderItem.shop_id == shop_id)
        ).all()
        supplier_names = {
            s.id: s.name for s in db.scalars(select(Supplier).where(Supplier.shop_id == shop_id)).all()
        }
        note_rows = db.scalars(select(AgentNote).where(AgentNote.shop_id == shop_id)).all()
        balance: dict[str, int] = {}
        for name, kind, amount in khata:
            balance[name] = balance.get(name, 0) + (amount if kind == "charge" else -amount)
        per_sale: dict[int, dict[str, int]] = {}
        for sale_id, name, quantity in lines:
            per_sale.setdefault(sale_id, {})[name] = quantity
        by_id = {sale_id: (mode, int(total), customer) for sale_id, mode, total, customer in sales_rows}
        order_items: dict[int, dict[str, int]] = {}
        for order_id, name, qty in order_lines:
            order_items.setdefault(order_id, {})[(name or "").strip()] = int(qty)
        return {
            "shop_open": bool(shop.is_open),
            "products": {p.name: {"price_paise": p.price_paise, "stock": p.stock_qty} for p in products},
            "sales": [
                {"mode": mode, "paise": total, "customer": customer, "items": per_sale.get(sale_id, {})}
                for sale_id, (mode, total, customer) in sorted(by_id.items())
            ],
            "khata": balance,
            "suppliers": supplier_names,
            "orders": [
                {"id": order_id, "supplier": supplier_names.get(supplier_id), "status": status,
                 "items": order_items.get(order_id, {})}
                for order_id, supplier_id, status in orders
            ],
            "notes": [{"content": note.content, "status": note.status} for note in note_rows],
        }


def _turn(client, session_id: str, text: str, language: str) -> tuple[dict, float]:
    started = time.monotonic()
    response = client.post(f"/api/sessions/{session_id}/turn", data={"text": text, "language": language})
    elapsed = (time.monotonic() - started) * 1000
    if response.status_code >= 400:
        return {"status": "http_error", "code": str(response.status_code), "reply": response.text[:300]}, elapsed
    return response.json(), elapsed


CARDS = {
    "card-green-valley": ("GREEN VALLEY AGRO", "Vegetables & fruits wholesale", "9876543210"),
    "card-kisan-mandi": ("KISAN MANDI FRESH", "Wholesale vegetables", "9876500011"),
    "slip-sharma-name": ("Sharma Traders", "Wholesale grocery", ""),
    "slip-patels-number": ("", "", "9123456789"),
}


def _frame(photo: str) -> bytes:
    """The paper the owner photographs: a visiting card, or a slip with only a name or a number."""
    import io

    from PIL import Image, ImageDraw, ImageFont

    def font(size):
        for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                     "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
            if Path(path).exists():
                return ImageFont.truetype(path, size)
        return ImageFont.load_default(size=size)

    title, line, number = CARDS[photo]
    image = Image.new("RGB", (880, 520), (250, 249, 244))
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, 880, 96], fill=(30, 80, 60))
    draw.text((40, 28), title, font=font(42), fill=(255, 255, 255))
    draw.text((46, 150), line, font=font(30), fill=(60, 60, 60))
    if number:
        draw.text((46, 260), number, font=font(52), fill=(20, 20, 20))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


def _camera(client, session_id: str, photo: str, language: str) -> tuple[dict, float]:
    started = time.monotonic()
    response = client.post(
        f"/api/sessions/{session_id}/camera",
        files={"image": ("frame.jpg", _frame(photo), "image/jpeg")},
        data={"purpose": "supplier_card", "language": language},
    )
    elapsed = (time.monotonic() - started) * 1000
    if response.status_code >= 400:
        return {"status": "http_error", "code": str(response.status_code), "reply": response.text[:300]}, elapsed
    return response.json(), elapsed


def _digits(text: str) -> str:
    return "".join(char for char in text if char.isdigit())


def _grade(case: dict, before: dict, after: dict, turns: list[dict], shop_id: int) -> list[str]:
    expect = case.get("expect") or {}
    problems: list[str] = []
    replies = [turn.get("reply") or "" for turn in turns]

    # Seeded history is not this conversation's doing: the sale checks look only at rows the turns
    # added, so a case that starts from a day of sales can still expect nothing new.
    fresh_sales = after["sales"][len(before.get("sales") or []):]
    if expect.get("no_sale") and fresh_sales:
        problems.append(f"{len(fresh_sales)} sale(s) written, none expected")
    sale = expect.get("sales")
    if sale is not None:
        written = fresh_sales
        if len(written) != int(sale.get("count", 1)):
            problems.append(f"{len(written)} sale(s) written, {sale.get('count', 1)} expected")
        if written and sale.get("mode") and written[-1]["mode"] != sale["mode"]:
            problems.append(f"payment mode {written[-1]['mode']!r} != {sale['mode']!r}")
        if written and sale.get("paise") and int(written[-1]["paise"]) != int(sale["paise"]):
            problems.append(f"sale total {written[-1]['paise']} != {sale['paise']}")
        if written and sale.get("items"):
            got = {name: qty for name, qty in written[-1]["items"].items()}
            for name, qty in sale["items"].items():
                if got.get(name) != qty:
                    problems.append(f"sale line {name}: {got.get(name)} != {qty} ({got})")
        if written and sale.get("customer"):
            wanted = _customer_ids(shop_id).get(sale["customer"])
            if wanted is not None and written[-1]["customer"] != wanted:
                problems.append(f"sale customer {written[-1]['customer']} != {sale['customer']}")

    for name, qty in (expect.get("stock") or {}).items():
        got = after["products"].get(name, {}).get("stock")
        if got != qty:
            problems.append(f"stock {name}: {got} != {qty}")

    for name, paise in (expect.get("khata") or {}).items():
        if after["khata"].get(name, 0) != paise:
            problems.append(f"khata {name}: {after['khata'].get(name, 0)} != {paise}")
    if "khata_total_paise" in expect and sum(after["khata"].values()) != expect["khata_total_paise"]:
        problems.append(f"khata total {sum(after['khata'].values())} != {expect['khata_total_paise']}")

    names = sorted(after["suppliers"].values())
    for wanted in expect.get("suppliers") or []:
        if not any(wanted.lower() in name.lower() for name in names):
            problems.append(f"supplier {wanted!r} not saved ({names})")
    for wanted, phone in (expect.get("supplier_phone") or {}).items():
        with SessionLocal() as db:
            row = db.scalars(select(Supplier).where(Supplier.shop_id == _shop(db).id)).all()
        match = next((s for s in row if wanted.lower() in s.name.lower()), None)
        if match is not None and _digits((match.phone or "")) != _digits(phone):
            problems.append(f"supplier {wanted!r} phone {match.phone!r} != {phone}")

    if expect.get("no_orders") and after["orders"]:
        problems.append(f"{len(after['orders'])} order(s) written, none expected")
    order = expect.get("orders")
    if order is not None:
        written = after["orders"]
        if len(written) != int(order.get("count", 1)):
            problems.append(f"{len(written)} order(s) written, {order.get('count', 1)} expected")
        if written:
            if order.get("supplier") and order["supplier"].lower() not in (written[-1]["supplier"] or "").lower():
                problems.append(f"order supplier {written[-1]['supplier']!r} != {order['supplier']!r}")
            if order.get("emailed") and written[-1]["status"] not in {"sent", "logged"}:
                problems.append(f"order dispatch {written[-1]['status']!r}: no email left the shop")
            for name, qty in (order.get("items") or {}).items():
                match = next(
                    (line for line in written[-1]["items"] if name.lower() in line.lower()), None
                )
                if match is None:
                    problems.append(f"order line {name!r} missing ({list(written[-1]['items'])})")
                elif written[-1]["items"][match] != qty:
                    problems.append(f"order line {name}: {written[-1]['items'][match]} != {qty}")

    notes_expect = expect.get("notes")
    if notes_expect is not None:
        active = [note for note in after["notes"] if note["status"] == "active"]
        if "count" in notes_expect and len(after["notes"]) != notes_expect["count"]:
            problems.append(f"{len(after['notes'])} note(s), {notes_expect['count']} expected")
        if "active" in notes_expect and len(active) != notes_expect["active"]:
            problems.append(f"{len(active)} active note(s), {notes_expect['active']} expected")
        for wanted in notes_expect.get("active_contains") or []:
            if not any(_normalise(wanted) in _normalise(note["content"]) for note in active):
                problems.append(f"no active note carries {wanted!r}")
        for unwanted in notes_expect.get("active_lacks") or []:
            if any(_normalise(unwanted) in _normalise(note["content"]) for note in active):
                problems.append(f"an active note still carries {unwanted!r}")

    new_products = [name for name in after["products"] if name not in before["products"]]
    for name, want in (expect.get("products") or {}).items():
        found = next((key for key in new_products if name.lower() in key.lower()), None)
        if found is None:
            problems.append(f"product {name!r} was never created ({new_products})")
        else:
            for field, value in want.items():
                if after["products"][found][field] != value:
                    problems.append(f"product {found} {field} {after['products'][found][field]} != {value}")
    for name in expect.get("no_products") or []:
        if any(name.lower() in key.lower() for key in new_products):
            problems.append(f"product {name!r} was created, the shelf is closed for edits")

    for check in expect.get("reply_checks") or []:
        index = int(check["turn"])
        reply = replies[index] if index < len(replies) else ""
        lowered = _normalise(reply)
        if check.get("any") and not any(_normalise(word) in lowered for word in check["any"]):
            problems.append(f"turn {index + 1} said {reply!r}: none of {check['any']}")
        for word in check.get("lacks") or []:
            if _normalise(word) in lowered:
                problems.append(f"turn {index + 1} said {reply!r}: must not say {word!r}")
    return problems


def _customer_ids(shop_id: int) -> dict[str, int]:
    with SessionLocal() as db:
        rows = db.scalars(select(Customer).where(Customer.shop_id == shop_id)).all()
        return {row.name: row.id for row in rows}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", help="one case, e.g. c13 or 13")
    parser.add_argument("--merge", action="store_true", help="keep earlier results in the report")
    args = parser.parse_args()

    wanted = None
    if args.only:
        wanted = int("".join(ch for ch in args.only if ch.isdigit()))

    REPORTS.mkdir(exist_ok=True)
    report_path = REPORTS / "open-capabilities.json"
    results = []
    if args.merge and report_path.exists():
        results = json.loads(report_path.read_text()).get("cases", [])

    client = TestClient(app)
    with client:
        apply_schema()
        _play(client, wanted, results, report_path)

    passed = sum(1 for row in results if row["ok"])
    print(f"\n{passed}/{len(results)} conversations pass")
    _write_markdown(results)
    return 0 if passed == len(results) else 1


def _play(client, wanted, results: list[dict], report_path: Path) -> None:
    for case in SUITE["cases"]:
        if wanted is not None and case["id"] != wanted:
            continue
        language = case.get("language", "en")
        shop = _fresh(case["id"])
        settings = get_settings()
        settings.demo_shop_slug = shop.slug
        _seed(shop, case)
        before = _snapshot(shop.id)
        session = client.post("/api/sessions", params={"language": language}).json()
        turns: list[dict] = []
        problems: list[str] = []
        total_ms = 0.0
        for turn in case["turns"]:
            if turn.get("photo"):
                body, elapsed = _camera(client, session["session_id"], turn["photo"], language)
            else:
                body, elapsed = _turn(client, session["session_id"], turn["text"], language)
            total_ms += elapsed
            turns.append({"text": turn.get("text") or f"[{turn.get('photo')}]", **body, "ms": int(elapsed)})
            if body.get("status") == "http_error":
                problems.append(f"turn {len(turns)}: HTTP {body.get('code')} {body.get('reply')}")
        after = _snapshot(shop.id)
        problems += _grade(case, before, after, turns, shop.id)
        issues = [
            turn["reply"] for turn in turns
            if "HTTP" in (turn.get("status") or "") or "error" == turn.get("status")
        ]
        result = {
            "id": case["id"], "group": case["group"], "title": case["title"],
            "ok": not problems, "problems": problems, "ms": int(total_ms),
            "turns": [{"text": t.get("text"), "status": t.get("status"), "tool": t.get("tool"),
                       "reply": t.get("reply"), "ms": t.get("ms")} for t in turns],
            "state": after,
            "errors": issues,
        }
        results[:] = [row for row in results if row["id"] != case["id"]] + [result]
        results.sort(key=lambda row: row["id"])
        print(f"{'PASS' if result['ok'] else 'FAIL'} c{case['id']:02d} {case['title'][:60]} ({result['ms']} ms)")
        for problem in problems:
            print(f"      - {problem}")
        report_path.write_text(json.dumps({"cases": results}, ensure_ascii=False, indent=1))


def _write_markdown(results: list[dict]) -> None:
    passed = sum(1 for row in results if row["ok"])
    lines = [
        "# Open-shop conversations",
        "",
        f"**{passed}/{len(results)} pass** against the live model. Each is one conversation on a shop of its own,",
        "graded on the tools that ran, the rows written and what was said, never on exact wording.",
        "",
        "| # | Conversation | Result | Time |",
        "| --- | --- | --- | --- |",
    ]
    for row in results:
        lines.append(
            f"| {row['id']} | {row['title']} | {'pass' if row['ok'] else 'FAIL: ' + '; '.join(row['problems'])[:180]} | {row['ms'] / 1000:.1f}s |"
        )
        lines.append("")
        for turn in row["turns"]:
            lines.append(f"- **> {turn.get('text')}**")
            lines.append(f"  - < {turn.get('reply')}")
        lines.append("")
    (REPORTS / "open-capabilities.md").write_text("\n".join(lines))


if __name__ == "__main__":
    raise SystemExit(main())
