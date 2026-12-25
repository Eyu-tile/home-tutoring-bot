"""Scores, goals and exam dates, ratings, and what a tutor has earned."""

from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app import clock
from app.config import config
from app.models import (
    LIVE,
    Assignment,
    AuditLog,
    Goal,
    Invoice,
    Lesson,
    LessonReport,
    LessonStatus,
    Rating,
    Role,
    Topic,
    User,
)
from app.services import billing
from app.services.core import AppError, audit, notify_staff, require, setting
from app.services.people import own_child
from app.services.requests import describe

READY = 4  # understanding, out of 5, from which a topic counts as ready


async def own_assignment(s: AsyncSession, parent: User, assignment_id: int) -> Assignment:
    require(parent, Role.PARENT)
    a = await s.get(Assignment, assignment_id)
    if not a or a.parent_id != parent.id:
        raise AppError("error.not_found")
    return a


async def courses(s: AsyncSession, parent: User) -> list[Assignment]:
    """The latest assignment of each child in each subject."""
    latest = {}
    for a in await s.scalars(select(Assignment).where(Assignment.parent_id == parent.id).order_by(Assignment.id)):
        latest[a.child_id, a.subject_id] = a
    return list(latest.values())


async def set_goal(s: AsyncSession, parent: User, child_id: int, subject_id: int, target: int | None, exam: date | None) -> None:
    require(parent, Role.PARENT)
    await own_child(s, parent, child_id)
    if not await s.scalar(select(Assignment.id).where(Assignment.child_id == child_id, Assignment.subject_id == subject_id).limit(1)):
        raise AppError("error.not_found")
    if target is not None and not 1 <= target <= 100:
        raise AppError("error.score")
    if exam and not clock.today() <= exam <= clock.today() + timedelta(days=800):
        raise AppError("error.past_date")
    values = {"target": target, "exam_date": exam}
    await s.execute(insert(Goal).values(child_id=child_id, subject_id=subject_id, **values)
                    .on_conflict_do_update(index_elements=["child_id", "subject_id"], set_=values))


async def rate_tutor(s: AsyncSession, parent: User, assignment_id: int, stars: int, text: str | None) -> None:
    """One rating for each assignment. Rating again replaces it. Possible after the first lesson."""
    a = await own_assignment(s, parent, assignment_id)
    if stars not in range(1, 6):
        raise AppError("error.choose_one")
    if not await s.scalar(select(LessonReport.lesson_id).join(Lesson).where(Lesson.assignment_id == a.id).limit(1)):
        raise AppError("error.lesson_not_started")
    values = {"stars": stars, "text": text, "updated_at": clock.now()}
    await s.execute(insert(Rating).values(assignment_id=a.id, tutor_id=a.tutor_id, **values)
                    .on_conflict_do_update(index_elements=["assignment_id"], set_=values))
    audit(s, parent, "tutor_rated", f"assignment:{a.id}", stars=stars)


async def ratings(s: AsyncSession) -> dict[int, tuple[float, int]]:
    """Average and number of ratings of each tutor. For staff."""
    rows = await s.execute(select(Rating.tutor_id, func.avg(Rating.stars), func.count()).group_by(Rating.tutor_id))
    return {tutor: (round(float(average), 1), count) for tutor, average, count in rows}


async def ask_replacement(s: AsyncSession, parent: User, assignment_id: int, text: str) -> None:
    """Tell the coordinators the parent wants another tutor. They decide and make the change."""
    a = await own_assignment(s, parent, assignment_id)
    if a.status not in LIVE:
        raise AppError("error.already_done")
    record = f"assignment:{a.id}"
    if await s.scalar(select(AuditLog.id).where(
            AuditLog.action == "replacement_asked", AuditLog.record == record,
            AuditLog.created_at > func.now() - timedelta(days=1)).limit(1)):
        raise AppError("error.already_done")
    await notify_staff(s, "staff.replacement_asked", buttons=[[["staff.btn.open", f"co:req:{a.request_id}"]]],
                       number=a.request_id, text=text, **await describe(s, a))
    audit(s, parent, "replacement_asked", record, reason=text)


async def reports(s: AsyncSession, child_id: int, subject_id: int, tutor_id: int | None = None) -> list[tuple[Lesson, LessonReport]]:
    """Every lesson form of a child in a subject, oldest first."""
    query = (select(Lesson, LessonReport).join(LessonReport, LessonReport.lesson_id == Lesson.id)
             .join(Assignment, Assignment.id == Lesson.assignment_id)
             .where(Assignment.child_id == child_id, Assignment.subject_id == subject_id).order_by(Lesson.starts_at))
    if tutor_id:
        query = query.where(Lesson.tutor_id == tutor_id)
    return [(a, b) for a, b in await s.execute(query)]


async def topics_ready(s: AsyncSession, a: Assignment, history: list[tuple[Lesson, LessonReport]]) -> tuple[int, int]:
    """Topics whose latest lesson went well, out of all topics of this grade and subject."""
    listed = set(await s.scalars(select(Topic.id).where(
        Topic.subject_id == a.subject_id, Topic.grade_id == a.grade_id, Topic.active)))
    latest = {r.topic_id: r.understanding for _, r in history if r.topic_id in listed}
    return sum(1 for x in latest.values() if x and x >= READY), len(listed)


def month_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime(day.year, day.month, 1, tzinfo=config().tz)
    return start, datetime.combine(billing.month_end(day) + timedelta(days=1), datetime.min.time(), config().tz)


async def earned(s: AsyncSession, tutor: User) -> tuple[int, int | None]:
    """Confirmed lessons this month, and the tutor's share of their full price.

    A sibling discount is the company's gift, so it does not lower the share.
    The amount is None until an admin has set the share.
    """
    start, end = month_bounds(clock.today())
    prices = list(await s.scalars(select(Invoice.unit_price).join(Lesson, Lesson.invoice_id == Invoice.id).where(
        Lesson.tutor_id == tutor.id, Lesson.status == LessonStatus.CONFIRMED, Lesson.starts_at >= start, Lesson.starts_at < end)))
    share = await setting(s, "tutor_share_percent")
    return len(prices), sum(x * int(share) // 100 for x in prices) if share else None
