"""General: shop facts, the day's brief, and the control words every other skill relies on."""

from app.agent.skills import Skill


SKILL = Skill(
    name="general",
    description="Shop facts, the morning brief, and the yes/no/stop control words.",
    tools=frozenset(
        {"get_shop_info", "morning_brief", "help", "confirm", "back_to_idle"}
    ),
    triggers={
        ("hi"): ("सुबह की जानकारी", "ब्रीफ", "दुकान की जानकारी", "मदद", "रद्द", "बंद"),
        ("mr"): ("सकाळची माहिती", "ब्रीफ", "दुकानाची माहिती", "मदत", "रद्द", "बंद"),
        ("en"): ("morning brief", "shop info", "help", "cancel", "stop"),
    },
    body=(
        "confirm and reject are the control words for anything parked — a cart, a draft order, a "
        "catalogue batch, a ledger line. A bare 'haan' belongs to whatever was read back last; if "
        "nothing is parked, ask what it should apply to. back_to_idle ends the current job without "
        "writing anything."
    ),
)
