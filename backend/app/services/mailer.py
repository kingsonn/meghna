"""Mail leaving the shop: one purchase order, one email.

The supplier channel used to be WhatsApp. It is email now: every order goes to the one address the
deployment is configured with, because a supplier order is a business document and the owner wants
all of them in one place. The transport is deliberately thin — `send_order_email` either hands the
message to the configured SMTP server or writes the whole message to the log, so an order is never
lost because a host has no mail credentials yet.

Nothing here decides whether an order may leave; that is the agent's confirmed `send_order`.
"""

import logging
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from app.config import Settings, get_settings
from app.models import PurchaseOrder, Shop, Supplier

logger = logging.getLogger(__name__)

# What `send_order_email` reports. "logged" is a real outcome: the order left the shop's workflow and
# the exact message is in the log, but no SMTP host is configured to carry it.
SENT = "sent"
LOGGED = "logged"
FAILED = "failed"


@dataclass(frozen=True)
class OrderEmail:
    to: str
    subject: str
    body: str

    def message(self, *, sender: str) -> EmailMessage:
        mail = EmailMessage()
        mail["To"] = self.to
        mail["From"] = sender
        mail["Subject"] = self.subject
        mail["Date"] = formatdate(localtime=True)
        mail["Message-ID"] = make_msgid(domain="meghna.local")
        mail.set_content(self.body)
        return mail


def _quantity(value: int, unit: str) -> str:
    return f"{value} {unit}".strip() if unit else str(value)


def compose_order_email(
    *, shop: Shop, supplier: Supplier, order: PurchaseOrder, lines: list[dict], to: str
) -> OrderEmail:
    """The whole order, as the supplier reads it: who, what, how much, and what it costs."""
    body_lines = [
        f"{index}. {line['name']} - {_quantity(int(line['qty']), line.get('unit') or '')}"
        for index, line in enumerate(lines, start=1)
    ]
    total = (
        f"Estimated total: Rs {order.total_paise / 100:,.2f}"
        if order.total_paise
        else "Please confirm the rate with the bill."
    )
    body = "\n".join(
        [
            f"Namaste {supplier.name},",
            "",
            f"Purchase order #{order.id} from {shop.name}.",
            "",
            *body_lines,
            "",
            total,
            "Please send the goods to the shop at the earliest.",
            "",
            "Dhanyavaad,",
            shop.name,
        ]
    )
    subject = f"Purchase order #{order.id} - {shop.name}"
    return OrderEmail(to=to, subject=subject, body=body)


def send_order_email(
    *, shop: Shop, supplier: Supplier, order: PurchaseOrder, lines: list[dict], settings: Settings | None = None
) -> str:
    """Deliver one order email. Returns "sent", "logged" (no SMTP host yet) or "failed"."""
    settings = settings or get_settings()
    email = compose_order_email(
        shop=shop, supplier=supplier, order=order, lines=lines, to=settings.supplier_order_email
    )
    if not settings.smtp_host or not settings.supplier_order_email:
        # Deliberately loud: with no SMTP host this line is the only evidence the order exists, and
        # it names exactly what the deployment is missing so the gap is one setting, not a mystery.
        logger.info(
            "order email not sent (SMTP_HOST/SUPPLIER_ORDER_EMAIL unset): order=%s supplier=%s to=%s subject=%s\n%s",
            order.id,
            supplier.name,
            email.to or "(unset)",
            email.subject,
            email.body,
        )
        return LOGGED
    message = email.message(sender=settings.smtp_from or settings.smtp_username or "orders@meghna.local")
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=settings.smtp_timeout_seconds) as smtp:
            if settings.smtp_starttls:
                smtp.starttls()
            if settings.smtp_username:
                smtp.login(settings.smtp_username, settings.smtp_password)
            smtp.send_message(message)
    except (smtplib.SMTPException, OSError) as exc:
        logger.warning("order email failed: order=%s to=%s error=%s", order.id, email.to, exc)
        return FAILED
    logger.info("order email sent: order=%s supplier=%s to=%s", order.id, supplier.name, email.to)
    return SENT
