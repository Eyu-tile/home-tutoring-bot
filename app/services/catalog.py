"""Areas, subjects and topics: lists the admin keeps, with a name in each language."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Area, Grade, Role, Subject, Topic, User
from app.services.core import AppError, audit, require

LISTS = {"area": Area, "subject": Subject, "topic": Topic}


async def add(s: AsyncSession, actor: User, kind: str, names: list[str], subject_id: int = 0, grade_id: int = 0) -> None:
    """`names` is English, Amharic, Afaan Oromo."""
    require(actor, Role.ADMIN)
    if kind not in LISTS:
        raise AppError("error.not_found")
    extra = {}
    if kind == "topic":
        if not await s.get(Subject, subject_id) or not await s.get(Grade, grade_id):
            raise AppError("error.not_found")
        extra = {"subject_id": subject_id, "grade_id": grade_id}
    s.add(LISTS[kind](name_en=names[0], name_am=names[1], name_om=names[2], active=True, **extra))
    audit(s, actor, "list_add", kind, name=names[0])
    await s.flush()


async def toggle(s: AsyncSession, actor: User, kind: str, item_id: int) -> None:
    """Hide or show an entry. Nothing is deleted, because old records point at it."""
    require(actor, Role.ADMIN)
    item = await s.get(LISTS[kind], item_id) if kind in LISTS else None
    if not item:
        raise AppError("error.not_found")
    item.active = not item.active
    audit(s, actor, "list_toggle", f"{kind}:{item.id}", active=item.active)
