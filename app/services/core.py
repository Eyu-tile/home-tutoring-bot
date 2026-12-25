"""Shared by every service: errors, settings, the audit log and the message outbox."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import STAFF, AuditLog, Outbox, Role, Setting, User

DEFAULTS = {
    "sibling_discount_percent": "10",
    "confirm_hours": "48",
    "offer_hours": "24",
    "invoice_lead_days": "7",
    "lesson_minutes": "60",
    "tutor_share_percent": "",  # not set: tutors see their lessons, but no amount
    "payment_instructions": "",
}
# Allowed range of each numeric setting
LIMITS = {
    "sibling_discount_percent": (0, 100),
    "confirm_hours": (1, 240),
    "offer_hours": (1, 168),
    "invoice_lead_days": (1, 20),
    "lesson_minutes": (30, 180),
    "tutor_share_percent": (1, 100),
}


class AppError(Exception):
    """A problem to explain to the person. `key` is a translation key."""

    def __init__(self, key: str, **params):
        super().__init__(key)
        self.key, self.params = key, params


def require(user: User, *roles: str) -> None:
    if user.role not in roles:
        raise AppError("error.not_allowed")


async def setting(s: AsyncSession, key: str) -> str:
    return await s.scalar(select(Setting.value).where(Setting.key == key)) or DEFAULTS[key]


async def int_setting(s: AsyncSession, key: str) -> int:
    return int(await setting(s, key))


async def set_setting(s: AsyncSession, actor: User, key: str, value: str) -> None:
    require(actor, Role.ADMIN)
    if key in LIMITS:
        low, high = LIMITS[key]
        if not value.isascii() or not value.isdigit() or not low <= int(value) <= high:
            raise AppError("staff.error.range", low=low, high=high)
    row = await s.get(Setting, key)
    audit(s, actor, "setting", key, old=row.value if row else DEFAULTS[key], new=value)
    if row:
        row.value = value
    else:
        s.add(Setting(key=key, value=value))


def audit(s: AsyncSession, actor: User | None, action: str, record: str, **details) -> None:
    s.add(AuditLog(user_id=actor.id if actor else None, action=action, record=record, details=details))


def notify(s: AsyncSession, user_id: int, key: str, buttons: list | None = None, photo: str | None = None, **params) -> None:
    """Queue a message. `buttons` is rows of [translation key, callback data]."""
    s.add(Outbox(user_id=user_id, key=key, params=params, buttons=buttons or [], photo=photo))


async def notify_staff(s: AsyncSession, key: str, roles=STAFF, buttons: list | None = None, **params) -> None:
    for user_id in (await s.scalars(select(User.id).where(User.role.in_(roles)))).all():
        notify(s, user_id, key, buttons, **params)
