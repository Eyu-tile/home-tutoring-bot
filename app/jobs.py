"""Work that runs on its own every minute. Each item has its own transaction, so one failure stops nothing else."""

import logging
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import clock
from app.models import Assignment, Invoice, Lesson, Offer, Tutor
from app.services import billing, lessons, requests
from app.services.core import int_setting

log = logging.getLogger(__name__)


async def run(sm: async_sessionmaker[AsyncSession]) -> None:
    now = clock.now()
    async with sm() as s:
        confirm_limit = now - timedelta(hours=await int_setting(s, "confirm_hours"))
        work = [
            (requests.expire_offer, select(Offer.id).where(Offer.status == "pending", Offer.expires_at <= now)),
            (lessons.skip_paused, select(Lesson.id).join(Tutor, Tutor.user_id == Lesson.tutor_id).where(
                Lesson.status == "scheduled", Lesson.starts_at <= now, Tutor.status == "suspended", Lesson.starts_at >= Tutor.suspended_at)),
            (lessons.auto_confirm, select(Lesson.id).where(Lesson.status == "reported", Lesson.reported_at <= confirm_limit)),
            (lessons.chase_form, select(Lesson.id).where(
                Lesson.status == "scheduled", Lesson.ends_at <= now - timedelta(hours=3), Lesson.form_reminders < 2)),
            (billing.renew, select(Assignment.id).where(Assignment.status == "active")),
            (billing.remind_unpaid, select(Invoice.id).where(
                Invoice.status == "unpaid", ~Invoice.reminded, Invoice.due_date <= clock.today())),
        ]
        found = [(fn, list(await s.scalars(query))) for fn, query in work]
    for fn, ids in found:
        for item in ids:
            try:
                async with sm.begin() as s:
                    await fn(s, item)
            except Exception:
                log.exception("%s failed for %s", fn.__name__, item)
