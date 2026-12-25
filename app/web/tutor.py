"""The tutor dashboard and the lesson form. Every query starts from the signed-in tutor."""

import re

from sqlalchemy import func, select

from app import clock, i18n
from app.models import (
    LIVE,
    Area,
    Assignment,
    AssignmentStatus,
    Child,
    Grade,
    Lesson,
    LessonStatus,
    Offer,
    OfferStatus,
    ParentProfile,
    Request,
    Role,
    Subject,
    Tutor,
    TutorStatus,
)
from app.services import lessons, people, progress, requests
from app.services.core import AppError, int_setting
from app.web.account import topics
from app.web.api import Web, get, post
from app.web.parent import report_view, score_view

T = Role.TUTOR


async def course(c: Web, a: Assignment, approved: bool) -> dict:
    subject, grade = await c.s.get(Subject, a.subject_id), await c.s.get(Grade, a.grade_id)
    # The address appears only while lessons are paid for and the tutor is in good standing.
    released = approved and a.status == AssignmentStatus.ACTIVE
    history = await progress.reports(c.s, a.child_id, a.subject_id, c.user.id)
    attended = [x for x in history if x[1].understanding]
    return {
        "assignment": a.id, "child": (await c.s.get(Child, a.child_id)).name, "grade": c.r(i18n.names(grade.names)),
        "subject": c.r(i18n.names(subject.names)), "slots": c.r(i18n.slots(a.slots)), "live": a.status in LIVE,
        "address": (await c.s.get(ParentProfile, a.parent_id)).address if released else None, "paid": a.status == AssignmentStatus.ACTIVE,
        "scores": [score_view(c, x, r) for x, r in history if r.score is not None],
        "last": await report_view(c, *attended[-1]) if attended else None,
    }


def lesson(c: Web, x: Lesson, courses: dict) -> dict:
    return {"id": x.id, "day": c.day(x.starts_at), "time": c.time(x.starts_at), "digits": c.digits(x.starts_at),
            "status": x.status, "started": x.starts_at <= clock.now(), **courses[x.assignment_id]}


@get("tutor", T)
async def dashboard(c: Web) -> dict:
    tutor = await c.s.get(Tutor, c.user.id)
    approved = tutor.status == TutorStatus.APPROVED
    mine = select(Lesson).where(Lesson.tutor_id == c.user.id)
    due = (await c.s.scalars(mine.where(Lesson.status == LessonStatus.SCHEDULED, Lesson.ends_at <= clock.now())
                             .order_by(Lesson.starts_at).limit(20))).all()
    coming = (await c.s.scalars(mine.where(Lesson.status == LessonStatus.SCHEDULED, Lesson.ends_at > clock.now())
                                .order_by(Lesson.starts_at).limit(20))).all()
    start, end = progress.month_bounds(clock.today())
    in_month = mine.where(Lesson.starts_at >= start, Lesson.starts_at < end)
    done = (await c.s.scalars(in_month.where(Lesson.status.in_([LessonStatus.REPORTED, LessonStatus.CONFIRMED, LessonStatus.DISPUTED]))
                              .order_by(Lesson.starts_at.desc()))).all()
    planned = await c.s.scalar(select(func.count()).select_from(in_month.where(
        Lesson.status.in_([LessonStatus.SCHEDULED, LessonStatus.REPORTED, LessonStatus.CONFIRMED, LessonStatus.DISPUTED])).subquery()))
    courses = {a.id: await course(c, a, approved)
               for a in await c.s.scalars(select(Assignment).where(Assignment.tutor_id == c.user.id).order_by(Assignment.id))}
    count, amount = await progress.earned(c.s, c.user)
    offers = await c.s.scalars(select(Offer).where(
        Offer.tutor_id == c.user.id, Offer.status == OfferStatus.PENDING, Offer.expires_at > clock.now()).order_by(Offer.expires_at))
    return {
        "status": tutor.status, "date": c.r(i18n.date(clock.today())), "slots": tutor.slots, "hours": await int_setting(c.s, "confirm_hours"),
        "due": [lesson(c, x, courses) for x in due], "today": [lesson(c, x, courses) for x in coming if c.day(x.starts_at) == c.t("web.today")],
        "coming": [lesson(c, x, courses) for x in coming if c.day(x.starts_at) != c.t("web.today")],
        "month": {"confirmed": count, "planned": planned, "waiting": sum(x.status == LessonStatus.REPORTED for x in done),
                  "on_hold": sum(x.status == LessonStatus.DISPUTED for x in done), "lessons": [lesson(c, x, courses) for x in done]},
        "earned": None if amount is None else c.r(i18n.money(amount)),
        "students": [x for x in courses.values() if x["live"]], "offers": [await offer_view(c, x) for x in offers.all()],
    }


async def offer_view(c: Web, offer: Offer) -> dict:
    """The general area only: no child's name and no address before the parent has paid."""
    r = await c.s.get(Request, offer.request_id)
    return {
        "id": offer.id, "subject": c.r(i18n.names((await c.s.get(Subject, r.subject_id)).names)),
        "grade": c.r(i18n.names((await c.s.get(Grade, r.grade_id)).names)), "area": c.r(i18n.names((await c.s.get(Area, r.area_id)).names)),
        "language": c.t(f"lang.{r.language}"), "slots": c.r(i18n.slots(r.slots)), "start": c.r(i18n.date(r.start_date)),
        "answer_by": f"{c.day(offer.expires_at)}, {c.time(offer.expires_at)}",
    }


@post("offer", T)
async def answer(c: Web) -> None:
    if not isinstance(c.data.get("accept"), bool):
        raise AppError("error.wrong_answer")
    await requests.answer_offer(c.s, c.user, c.number("id"), c.data["accept"])


@post("free-times", T)
async def free_times(c: Web) -> None:
    await people.set_tutor_slots(c.s, c.user, c.slots("slots"))


@get("form", T)
async def form(c: Web) -> dict:
    x = await lessons.lesson_for_form(c.s, c.user, c.number("lesson"))
    a = await c.s.get(Assignment, x.assignment_id)
    approved = (await c.s.get(Tutor, c.user.id)).status == TutorStatus.APPROVED
    return {**lesson(c, x, {a.id: await course(c, a, approved)}), "topics": await topics(c, a), "hours": await int_setting(c.s, "confirm_hours"),
            "first": await lessons.needs_starting_score(c.s, a.id)}


@post("form", T)
async def send(c: Web) -> None:
    lesson_id, attendance = c.number("lesson"), c.text("attendance")
    fields = {}
    if attendance in ("present", "late"):
        found = re.fullmatch(r"(\d{1,4})\s*/\s*(\d{1,4})", c.text("score", required=False) or "")
        if c.text("score", required=False) and not found:
            raise AppError("error.score")
        x = await lessons.lesson_for_form(c.s, c.user, lesson_id)
        topic = c.number("topic", required=False)
        if topic and topic not in [y["id"] for y in await topics(c, await c.s.get(Assignment, x.assignment_id))]:
            raise AppError("error.not_found")
        fields = {
            "topic_id": topic, "topic_text": None if topic else c.text("topic_text", limit=200),
            "understanding": c.number("understanding"), "homework_done": c.text("homework_done"), "homework": c.text("homework", required=False),
            "score": int(found[1]) if found else None, "max_score": int(found[2]) if found else None,
        }
    await lessons.send_form(c.s, c.user, lesson_id, attendance=attendance, comment=c.text("comment", required=False), **fields)
