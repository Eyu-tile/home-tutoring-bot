"""The coordinator dashboard: requests, offers, running lessons and problems. Admins use it too."""

from sqlalchemy import func, select

from app import clock, i18n
from app.models import (
    LIVE,
    STAFF,
    Area,
    Assignment,
    Child,
    Complaint,
    Grade,
    Lesson,
    LessonReport,
    LessonStatus,
    Offer,
    OfferStatus,
    ParentProfile,
    Rating,
    Request,
    RequestStatus,
    Role,
    Subject,
    Tutor,
    TutorArea,
    TutorStatus,
    TutorSubject,
    User,
)
from app.services import lessons, progress, requests
from app.services.core import AppError
from app.web.api import Web, get, post

RUNNING = (RequestStatus.PARENT_CONFIRMED, RequestStatus.ACTIVE)


def minutes_since(value) -> int:
    return int((clock.now() - value).total_seconds() // 60)


async def request_row(c: Web, r: Request) -> dict:
    subject, grade, area = await c.s.get(Subject, r.subject_id), await c.s.get(Grade, r.grade_id), await c.s.get(Area, r.area_id)
    row = {"id": r.id, "status": r.status, "status_text": c.t(f"status.{r.status}"), "subject": subject.name_en, "grade": grade.name_en,
           "area": area.name_en, "slots": c.r(i18n.slots(r.slots)), "minutes": minutes_since(r.created_at)}
    offer = await c.s.scalar(select(Offer).where(Offer.request_id == r.id, Offer.status.in_([OfferStatus.PENDING, OfferStatus.ACCEPTED])))
    if offer:
        row |= {"tutor": (await c.s.get(User, offer.tutor_id)).name, "left": -minutes_since(offer.expires_at)}
    return row


@get("staff", *STAFF)
async def dashboard(c: Web) -> dict:
    items = await c.s.scalars(select(Request).where(Request.status.not_in([RequestStatus.COMPLETED, RequestStatus.CANCELLED]))
                              .order_by(Request.created_at).limit(300))
    problems = await c.s.scalars(select(Complaint).where(Complaint.resolved_at.is_(None))
                                 .order_by(Complaint.is_safety.desc(), Complaint.id).limit(100))
    return {"requests": [await request_row(c, r) for r in items.all()], "problems": [await problem_row(c, x) for x in problems.all()]}


async def tutor_row(c: Web, x: Tutor, ratings: dict) -> dict:
    user = await c.s.get(User, x.user_id)
    subjects = await c.s.scalars(select(Subject.name_en).where(Subject.id.in_(
        select(TutorSubject.subject_id).where(TutorSubject.tutor_id == x.user_id))).order_by(Subject.id))
    areas = await c.s.scalars(select(Area.name_en).where(Area.id.in_(select(TutorArea.area_id).where(TutorArea.tutor_id == x.user_id))))
    students = await c.s.scalar(select(func.count()).where(Assignment.tutor_id == x.user_id, Assignment.status.in_(LIVE)))
    return {"id": x.user_id, "name": user.name, "phone": user.phone, "status": x.status, "subjects": ", ".join(subjects),
            "areas": ", ".join(areas), "students": students, "rating": ratings.get(x.user_id), "free": c.r(i18n.free_times(x.slots))}


@post("staff/open", *STAFF)
async def open_request(c: Web) -> dict:
    """Everything about one request. Opening a new one marks it as being looked at."""
    r = await requests.open_request(c.s, c.user, c.number("id"))
    parent, profile = await c.s.get(User, r.parent_id), await c.s.get(ParentProfile, r.parent_id)
    offers = await c.s.scalars(select(Offer).where(Offer.request_id == r.id).order_by(Offer.id))
    ratings = await progress.ratings(c.s)
    found = await requests.candidates(c.s, r) if r.status == RequestStatus.IN_REVIEW else []
    return {
        **await request_row(c, r), "child": (await c.s.get(Child, r.child_id)).name, "language": c.t(f"lang.{r.language}"),
        "start": c.r(i18n.date(r.start_date)), "budget": c.r(i18n.money(r.budget)) if r.budget else None, "notes": r.notes,
        "parent": parent.name, "phone": parent.phone, "address": profile.address,
        "history": [{"name": (await c.s.get(User, o.tutor_id)).name, "status": o.status} for o in offers.all()],
        "tutors": [await tutor_row(c, x, ratings) for x in found[:30]],
    }


@post("staff/offer", *STAFF)
async def offer(c: Web) -> None:
    await requests.send_offer(c.s, c.user, c.number("id"), c.number("tutor"))


@post("staff/cancel", *STAFF)
async def cancel(c: Web) -> None:
    await requests.cancel_request(c.s, c.user, c.number("id"), c.text("text"))


@post("staff/end", *STAFF)
async def end(c: Web) -> None:
    if not isinstance(c.data.get("replace"), bool):
        raise AppError("error.wrong_answer")
    await requests.end_assignment(c.s, c.user, c.number("id"), c.data["replace"])


async def problem_row(c: Web, x: Complaint) -> dict:
    lesson = await c.s.get(Lesson, x.lesson_id)
    a = await c.s.get(Assignment, lesson.assignment_id)
    parent, tutor = await c.s.get(User, x.parent_id), await c.s.get(User, lesson.tutor_id)
    report = await c.s.get(LessonReport, lesson.id)
    return {
        "id": x.id, "safety": x.is_safety, "text": x.text, "minutes": minutes_since(x.created_at), "when": c.r(i18n.when(lesson.starts_at)),
        "parent": parent.name, "parent_phone": parent.phone, "tutor": tutor.name, "tutor_phone": tutor.phone,
        "attendance": c.t(f"attendance.{report.attendance}") if report else None, "comment": report.comment if report else None,
        "on_hold": lesson.status == LessonStatus.DISPUTED, "request": a.request_id if a.status in LIVE else None,
    }


@post("staff/solve", *STAFF)
async def solve(c: Web) -> None:
    if not isinstance(c.data.get("count"), bool):
        raise AppError("error.wrong_answer")
    await lessons.resolve_problem(c.s, c.user, c.number("id"), c.data["count"])


@get("staff/tutors", *STAFF)
async def tutors(c: Web) -> dict:
    ratings = await progress.ratings(c.s)
    shown = [TutorStatus.APPROVED, TutorStatus.SUSPENDED] + ([TutorStatus.PENDING] if c.user.role == Role.ADMIN else [])
    items = await c.s.scalars(select(Tutor).where(Tutor.status.in_(shown)).order_by(Tutor.submitted_at.desc()).limit(300))
    comments = (await c.s.execute(select(Rating.tutor_id, Rating.stars, Rating.text).where(Rating.text.is_not(None))
                                  .order_by(Rating.updated_at.desc()).limit(200))).all()
    return {"tutors": [{**await tutor_row(c, x, ratings), "comments": [[n, text] for t, n, text in comments if t == x.user_id][:5]}
                       for x in items.all()]}
