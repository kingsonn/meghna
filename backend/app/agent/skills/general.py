"""General: shop facts, the day's brief, and the control words every other skill relies on."""

from app.agent.skills import Skill


SKILL = Skill(
    name="general",
    description="Shop facts, the brief, the counter itself, and the control words.",
    tools=frozenset(
        {"get_shop_info", "morning_brief", "help", "confirm", "reject", "back_to_idle", "open_shop", "close_shop"}
    ),
    triggers={
        ("hi"): ("सुबह की जानकारी", "ब्रीफ", "दुकान की जानकारी", "मदद", "रद्द", "बंद", "दुकान खोलो", "दुकान बंद"),
        ("mr"): ("सकाळची माहिती", "ब्रीफ", "दुकानाची माहिती", "मदत", "रद्द", "बंद", "दुकान उघडा", "दुकान बंद"),
        ("en"): ("morning brief", "shop info", "help", "cancel", "stop", "open the shop", "close the shop"),
    },
    body=(
        "confirm and reject are the control words for anything parked — a cart, a draft order, a "
        "catalogue batch, a ledger line. A bare 'haan' belongs to whatever was read back last; if "
        "nothing is parked, ask what it should apply to. open_shop and close_shop are the counter "
        "itself: closing is read back first and says what is still unfinished; a closed shop refuses "
        "sales until it is opened again. back_to_idle ends the current job without writing anything."
    ),
)
