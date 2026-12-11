"""Live probe (not shipped): a supplier card photo read by the real Azure vision call, then "haan"."""

import sys
from pathlib import Path

from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.config import get_settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Supplier  # noqa: E402
from app.orchestrator.orchestrator import Orchestrator  # noqa: E402
from app.orchestrator.session_manager import SessionStore  # noqa: E402
from app.providers.mock import MockReasoningProvider  # noqa: E402
from app.services import shops  # noqa: E402

settings = get_settings()
db = SessionLocal()
shop = shops.get_by_slug(db, settings.demo_shop_slug)
store = SessionStore()
session = store.create(db, shop_id=shop.id, language="hi")
orch = Orchestrator(reasoning=MockReasoningProvider(), settings=settings)

image = Path("/tmp/supplier-card.png").read_bytes()
first = orch.handle_camera(
    db=db, shop=shop, session=session, purpose="supplier_card", image=image, mime_type="image/png"
)
print("1.", first.status, "|", first.tool, "|", first.reply)
store.save(db, session)
session = store.get(db, session.id)

answered = orch.handle_turn(db=db, shop=shop, session=session, transcript="haan")
print("2.", answered.status, "|", answered.tool, "|", answered.reply)

row = db.scalars(select(Supplier).where(Supplier.name.ilike("%verma%"))).first()
print("saved:", None if row is None else (row.name, row.phone, row.whatsapp_phone))
db.close()
