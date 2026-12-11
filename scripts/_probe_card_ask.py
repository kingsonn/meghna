"""Live probe (not shipped): does the planner ask for the card when the owner offers one?"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.config import get_settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.orchestrator.orchestrator import Orchestrator  # noqa: E402
from app.orchestrator.session_manager import SessionStore  # noqa: E402
from app.routing.router import RoutedReasoningProvider  # noqa: E402
from app.services import shops  # noqa: E402

settings = get_settings()
db = SessionLocal()
shop = shops.get_by_slug(db, settings.demo_shop_slug)
store = SessionStore()
session = store.create(db, shop_id=shop.id, language="hi")
orch = Orchestrator(reasoning=RoutedReasoningProvider(settings), settings=settings)
answer = orch.handle_turn(db=db, shop=shop, session=session, transcript="supplier ka visiting card dikhata hoon")
print(answer.status, "|", answer.tool, "|", answer.camera, "|", answer.reply)
