"""The supplier's side of a sent order, simulated.

There is no WhatsApp channel yet, so every sent purchase order gets a reply a little later, chosen
deterministically from the order id: six in ten confirm exactly what was asked, three send one line
short, one asks a higher price. The reply is plain data — the back office compares it with the order
and only asks the owner when something differs.
"""

from __future__ import annotations

KINDS = (
    "accept",
    "accept",
    "accept",
    "accept",
    "accept",
    "accept",
    "partial",
    "partial",
    "partial",
    "price_change",
)


def kind_for(po_id: int) -> str:
    return KINDS[po_id % len(KINDS)]


def _pick(lines: list[dict], field: str) -> int | None:
    """Index of the line a simulation should touch: the biggest by `field` (ties go to the first)."""
    if not lines:
        return None
    return max(range(len(lines)), key=lambda index: (int(lines[index][field]), -index))


def simulate(po_id: int, lines: list[dict]) -> dict:
    """`lines` carry product_id, product_name, ordered_qty, unit_cost_paise."""
    kind = kind_for(po_id)
    short_index = _pick(lines, "ordered_qty") if kind == "partial" else None
    dearer_index = _pick(lines, "unit_cost_paise") if kind == "price_change" else None
    replied: list[dict] = []
    for index, line in enumerate(lines):
        ordered = int(line["ordered_qty"])
        cost = int(line["unit_cost_paise"])
        received = ordered
        new_cost = cost
        if index == short_index:
            received = max(1, ordered - 1)
        if index == dearer_index:
            new_cost = cost + 100
        replied.append(
            {
                "product_id": int(line["product_id"]),
                "product_name": line["product_name"],
                "ordered_qty": ordered,
                "received_qty": received,
                "unit_cost_paise": new_cost,
                "original_cost_paise": cost,
            }
        )
    return {"kind": kind, "lines": replied}


def changed(reply: dict) -> list[dict]:
    """The lines where the supplier did not agree to exactly what was ordered."""
    return [
        line
        for line in reply.get("lines", [])
        if line["received_qty"] != line["ordered_qty"] or line["unit_cost_paise"] != line["original_cost_paise"]
    ]
