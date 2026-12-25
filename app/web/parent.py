"""The parent dashboard. Every query starts from the signed-in parent."""

from datetime import date

from sqlalchemy import select

from app import clock, formats, i18n
from app.models import (
    LIVE,
    Assignment,
    Child,
    Goal,
    Grade,
    Invoice,
    InvoiceStatus,
    Lesson,
    LessonReport,
    LessonStatus,
    ParentProfile,
    Rating,
    Request,
    RequestStatus,
    Role,
    Subject,
    Topic,
    Tutor,
    TutorStatus,
    TutorSubject,
    User,
)
from app.services import billing, lessons, people, progress, requests
from app.services.core import AppError, int_setting, setting
from app.web.api import Web, get, post

P = Role.PARENT


async def report_view(c: Web, lesson: Lesson, report: LessonReport) -> dict:
    topic = c.r(i18n.names((await c.s.get(Topic, report.topic_id)).names)) if report.topic_id else report.topic_text
    return {
        "attendance": c.t(f"attendance.{report.attendance}"), "topic": topic, "understanding": report.understanding,
        "homework_done": c.t(f"homework.{report.homework_done}") if report.homework_done else None, "homework": report.homework,
        "photo": lesson.id if report.homework_photo else None, "comment": report.comment, **score_view(c, lesson, report),
    }


def score_view(c: Web, lesson: Lesson, report: LessonReport) -> dict:
    if report.score is None:
        return {}
    return {"score": f"{report.score}/{report.max_score}", "percent": round(100 * report.score / report.max_score),
            "starting": report.is_starting, "date": c.r(i18n.short(formats.local(lesson.starts_at).date()))}


async def lesson_view(c: Web, lesson: Lesson, subject: str) -> dict:
    report = await c.s.get(LessonReport, lesson.id)
    return {
        "id": lesson.id, "day": c.day(lesson.starts_at), "time": c.time(lesson.starts_at), "digits": c.digits(lesson.starts_at),
        "minutes": int((lesson.ends_at - lesson.starts_at).total_seconds() // 60), "subject": subject, "status": lesson.status,
        "started": lesson.starts_at <= clock.now(), "assignment": lesson.assignment_id,
        "report": await report_view(c, lesson, report) if report else None,
    }


async def tutor_view(c: Web, tutor: Tutor) -> dict:
    """What parents may see: first name only, and never a phone number."""
    user = await c.s.get(User, tutor.user_id)

    async def names(table, column):
        rows = await c.s.scalars(select(table).where(table.id.in_(
            select(column).where(TutorSubject.tutor_id == tutor.user_id))).order_by(table.id))
        return ", ".join(c.r(i18n.names(x.names)) for x in rows)

    return {"id": tutor.user_id, "name": user.name.split()[0], "checked": tutor.status == TutorStatus.APPROVED,
            "paused": tutor.status == TutorStatus.SUSPENDED, "bio": tutor.bio, "subjects": await names(Subject, TutorSubject.subject_id),
            "grades": await names(Grade, TutorSubject.grade_id), "languages": ", ".join(c.t(f"lang.{x}") for x in tutor.languages)}


async def course_view(c: Web, a: Assignment) -> dict:
    """One subject of one child, across every tutor they have had for it."""
    subject = c.r(i18n.names((await c.s.get(Subject, a.subject_id)).names))
    history = await progress.reports(c.s, a.child_id, a.subject_id)
    ready, topics = await progress.topics_ready(c.s, a, history)
    goal = await c.s.get(Goal, (a.child_id, a.subject_id))
    exam = goal.exam_date if goal and goal.exam_date and goal.exam_date >= clock.today() else None
    rating = await c.s.get(Rating, a.id)
    mine = select(Lesson).join(Assignment, Assignment.id == Lesson.assignment_id).where(
        Assignment.child_id == a.child_id, Assignment.subject_id == a.subject_id)
    upcoming = await c.s.scalars(mine.where(Lesson.status == LessonStatus.SCHEDULED, Lesson.ends_at > clock.now())
                                 .order_by(Lesson.starts_at).limit(6))
    past = await c.s.scalars(mine.where(Lesson.starts_at <= clock.now(), Lesson.status.not_in([LessonStatus.HELD, LessonStatus.CANCELLED]))
                             .order_by(Lesson.starts_at.desc()).limit(20))
    return {
        "assignment": a.id, "child": a.child_id, "subject_id": a.subject_id, "subject": subject, "live": a.status in LIVE,
        "slots": c.r(i18n.slots(a.slots)), "tutor": await tutor_view(c, await c.s.get(Tutor, a.tutor_id)),
        "scores": [score_view(c, x, r) for x, r in history if r.score is not None], "target": goal.target if goal else None,
        "exam": {"days": (exam - clock.today()).days, "date": c.r(i18n.date(exam)), "ymd": ymd(c, exam)} if exam else None,
        "ready": ready, "topics": topics, "rating": {"stars": rating.stars, "text": rating.text} if rating else None,
        "upcoming": [await lesson_view(c, x, subject) for x in upcoming.all()],
        "past": [await lesson_view(c, x, subject) for x in past.all() if x.ends_at <= clock.now() or x.status != LessonStatus.SCHEDULED],
    }


def ymd(c: Web, value: date) -> list[int]:
    return list(formats.to_ethiopian(value)) if c.user.calendar == "ethiopian" else [value.year, value.month, value.day]


async def request_view(c: Web, r: Request) -> dict:
    offer = await requests.accepted_offer(c.s, r.id) if r.status == RequestStatus.TUTOR_ACCEPTED else None
    return {
        "id": r.id, "child": r.child_id, "subject": c.r(i18n.names((await c.s.get(Subject, r.subject_id)).names)),
        "status": c.t(f"status.{r.status}"), "slots": c.r(i18n.slots(r.slots)), "waiting_payment": r.status == RequestStatus.PARENT_CONFIRMED,
        "price": c.r(i18n.money(await billing.current_price(c.s, r.grade_id, r.subject_id) or 0)),
        "tutor": await tutor_view(c, await c.s.get(Tutor, offer.tutor_id)) if offer else None,
    }


async def invoice_view(c: Web, x: Invoice) -> dict:
    a = await c.s.get(Assignment, x.assignment_id)
    lines = [c.t("invoice.lessons", count=x.lessons, price=i18n.money(x.unit_price))]
    lines += [c.t(f"invoice.{k}", amount=i18n.money(v)) for k, v in (("discount", x.discount), ("credit", x.credit)) if v]
    return {
        "id": x.id, "child": (await c.s.get(Child, a.child_id)).name, "subject": c.r(i18n.names((await c.s.get(Subject, a.subject_id)).names)),
        "period": f"{c.r(i18n.short(x.period_start))} – {c.r(i18n.short(x.period_end))}", "lines": lines, "total": c.r(i18n.money(x.total)),
        "paid": x.status == InvoiceStatus.PAID, "due": c.r(i18n.date(x.due_date)), "late": x.due_date < clock.today(),
    }


@get("parent", P)
async def dashboard(c: Web) -> dict:
    children = (await c.s.scalars(select(Child).where(Child.parent_id == c.user.id).order_by(Child.id))).all()
    latest: dict[tuple[int, int], Assignment] = {}
    for a in await c.s.scalars(select(Assignment).where(Assignment.parent_id == c.user.id).order_by(Assignment.id)):
        latest[a.child_id, a.subject_id] = a
    # A finished subject stays while it has something to show.
    courses = [x for x in [await course_view(c, a) for a in latest.values()] if x["live"] or x["past"]]
    open_requests = await c.s.scalars(select(Request).where(
        Request.parent_id == c.user.id, Request.status.not_in([RequestStatus.ACTIVE, RequestStatus.COMPLETED, RequestStatus.CANCELLED]))
        .order_by(Request.id))
    invoices = await c.s.scalars(select(Invoice).where(Invoice.parent_id == c.user.id, Invoice.status != InvoiceStatus.VOID)
                                 .order_by(Invoice.id.desc()).limit(24))
    credit = await billing.credit_balance(c.s, c.user.id)
    return {
        "children": [{"id": x.id, "name": x.name, "grade": c.r(i18n.names((await c.s.get(Grade, x.grade_id)).names))} for x in children],
        "courses": courses, "requests": [await request_view(c, r) for r in open_requests.all()],
        "invoices": [await invoice_view(c, x) for x in invoices.all()], "credit": c.r(i18n.money(credit)) if credit else None,
        "how": await setting(c.s, "payment_instructions") or c.t("invoice.how_default"),
        "has_address": bool((await c.s.get(ParentProfile, c.user.id)).address), "hours": await int_setting(c.s, "confirm_hours"),
    }


@post("child", P)
async def add_child(c: Web) -> dict:
    return {"id": (await people.add_child(c.s, c.user, c.text("name", limit=40), c.number("grade"))).id}


@post("request", P)
async def new_request(c: Web) -> None:
    try:
        start = date.fromisoformat(c.text("start"))
    except ValueError as e:
        raise AppError("error.wrong_answer") from e
    await requests.create_request(
        c.s, c.user, child_id=c.number("child"), subject_id=c.number("subject"), language=c.text("language"), start_date=start,
        slots=c.slots("slots", await int_setting(c.s, "lesson_minutes")), notes=c.text("notes", required=False))


@post("request/cancel", P)
async def cancel_request(c: Web) -> None:
    await requests.cancel_request(c.s, c.user, c.number("id"), "parent")


@post("request/choose", P)
async def choose_tutor(c: Web) -> None:
    if c.text("address", required=False):
        await people.set_address(c.s, c.user, c.text("address"))
    await requests.confirm_tutor(c.s, c.user, c.number("id"))


@post("request/refuse", P)
async def refuse_tutor(c: Web) -> None:
    await requests.refuse_tutor(c.s, c.user, c.number("id"))


@post("lesson/confirm", P)
async def confirm(c: Web) -> None:
    await lessons.confirm_lesson(c.s, c.user, c.number("id"))


@post("lesson/problem", P)
async def problem(c: Web) -> None:
    if c.data.get("kind") not in ("safety", "other"):
        raise AppError("error.choose_one")
    await lessons.report_problem(c.s, c.user, c.number("id"), c.data["kind"] == "safety", c.text("text"))


@post("goal", P)
async def goal(c: Web) -> None:
    exam = c.data.get("exam")
    if exam:
        try:
            year, month, day = (int(x) for x in exam)
            exam = formats.from_ethiopian(year, month, day) if c.user.calendar == "ethiopian" else date(year, month, day)
        except (ValueError, TypeError, OverflowError) as e:
            raise AppError("web.error.date") from e
    await progress.set_goal(c.s, c.user, c.number("child"), c.number("subject"), c.number("target", required=False), exam or None)


@post("rate", P)
async def rate(c: Web) -> None:
    await progress.rate_tutor(c.s, c.user, c.number("assignment"), c.number("stars"), c.text("text", required=False))


@post("replace", P)
async def replace(c: Web) -> None:
    await progress.ask_replacement(c.s, c.user, c.number("assignment"), c.text("text"))
