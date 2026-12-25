"""Lesson forms, parent confirmation, problem reports and messages."""

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import clock, i18n
from app.models import (
    LIVE,
    STAFF,
    Assignment,
    Complaint,
    Lesson,
    LessonReport,
    LessonStatus,
    Message,
    Role,
    Topic,
    Tutor,
    TutorStatus,
    User,
)
from app.services import billing, people
from app.services.core import AppError, audit, int_setting, notify, notify_staff, require
from app.services.requests import describe

ATTENDANCE = ("present", "late", "excused", "absent")
HOMEWORK = ("done", "partly", "not_done", "none")


async def _lock(s: AsyncSession, lesson_id: int, user: User) -> Lesson:
    lesson = await s.get(Lesson, lesson_id, with_for_update=True, populate_existing=True)
    if not lesson or user.id not in (lesson.tutor_id, lesson.parent_id):
        raise AppError("error.not_found")
    return lesson


async def lesson_for_form(s: AsyncSession, tutor: User, lesson_id: int) -> Lesson:
    """The lesson, if this tutor can send its form now."""
    require(tutor, Role.TUTOR)
    lesson = await _lock(s, lesson_id, tutor)
    if lesson.status != LessonStatus.SCHEDULED:
        raise AppError("error.already_done")
    if lesson.starts_at > clock.now():
        raise AppError("error.lesson_not_started")
    return lesson


async def needs_starting_score(s: AsyncSession, assignment_id: int) -> bool:
    return not await s.scalar(
        select(LessonReport.lesson_id).join(Lesson, Lesson.id == LessonReport.lesson_id)
        .where(Lesson.assignment_id == assignment_id, LessonReport.is_starting).limit(1))


async def send_form(s: AsyncSession, tutor: User, lesson_id: int, *, attendance: str, **form) -> None:
    lesson = await lesson_for_form(s, tutor, lesson_id)
    if attendance not in ATTENDANCE:
        raise AppError("error.not_found")
    report = LessonReport(lesson_id=lesson.id, attendance=attendance, comment=form.get("comment"))
    assignment = await s.get(Assignment, lesson.assignment_id)
    info = await describe(s, assignment)
    lines = [i18n.word("lesson.attendance", value=i18n.word(f"attendance.{attendance}"))]
    if attendance in ("present", "late"):
        first = await needs_starting_score(s, assignment.id)
        if not (form.get("topic_id") or form.get("topic_text")) or form.get("understanding") not in range(1, 6) \
                or form.get("homework_done") not in HOMEWORK:
            raise AppError("error.form_incomplete")
        score, top = form.get("score"), form.get("max_score")
        if first and score is None:
            raise AppError("error.starting_score")
        if score is not None and not (top and 0 <= score <= top):
            raise AppError("error.score")
        for field in ("topic_id", "topic_text", "understanding", "homework_done", "homework", "homework_photo", "score", "max_score"):
            setattr(report, field, form.get(field))
        report.is_starting = first
        topic = i18n.names((await s.get(Topic, report.topic_id)).names) if report.topic_id else report.topic_text
        lines += [
            i18n.word("lesson.topic", value=topic),
            i18n.word("lesson.understanding", value=report.understanding),
            i18n.word("lesson.homework_done", value=i18n.word(f"homework.{report.homework_done}")),
        ]
        if report.homework or report.homework_photo:
            lines.append(i18n.word("lesson.homework", value=report.homework or i18n.word("lesson.see_photo")))
        if score is not None:
            lines.append(i18n.word("lesson.starting_score" if first else "lesson.score", score=score, max=top))
    if report.comment:
        lines.append(i18n.word("lesson.comment", value=report.comment))
    s.add(report)
    lesson.reported_at = clock.now()
    data = {**info, "when": i18n.when(lesson.starts_at), "lines": i18n.join(lines, "\n")}
    if attendance == "excused":
        # Called off with enough notice: not charged, and the tutor is not paid.
        amount = billing.give_back(s, lesson, "excused")
        notify(s, lesson.parent_id, "parent.lesson_excused", amount=i18n.money(amount), **data)
    else:
        lesson.status = LessonStatus.REPORTED
        notify(
            s, lesson.parent_id, "parent.lesson_update",
            [[["btn.confirm_lesson", f"ls:ok:{lesson.id}"]],
             [["btn.ask", f"msg:{assignment.id}"], ["btn.problem", f"ls:bad:{lesson.id}"]]],
            photo=report.homework_photo, hours=await int_setting(s, "confirm_hours"), **data)
    audit(s, tutor, "lesson_form", f"lesson:{lesson.id}", attendance=attendance)


def _confirm(lesson: Lesson, by: str) -> None:
    lesson.status, lesson.confirmed_at, lesson.confirmed_by = LessonStatus.CONFIRMED, clock.now(), by


async def confirm_lesson(s: AsyncSession, parent: User, lesson_id: int) -> None:
    require(parent, Role.PARENT)
    lesson = await _lock(s, lesson_id, parent)
    if lesson.status != LessonStatus.REPORTED:
        raise AppError("error.already_done")
    _confirm(lesson, "parent")
    audit(s, parent, "lesson_confirmed", f"lesson:{lesson.id}")


async def auto_confirm(s: AsyncSession, lesson_id: int) -> None:
    lesson = await s.get(Lesson, lesson_id, with_for_update=True, populate_existing=True)
    limit = clock.now() - timedelta(hours=await int_setting(s, "confirm_hours"))
    if lesson.status == LessonStatus.REPORTED and lesson.reported_at <= limit:
        _confirm(lesson, "auto")
        audit(s, None, "lesson_confirmed", f"lesson:{lesson.id}")


async def report_problem(s: AsyncSession, parent: User, lesson_id: int, is_safety: bool, text: str) -> Complaint:
    """Goes to staff only, never to the tutor. A safety concern also pauses the tutor's lessons."""
    require(parent, Role.PARENT)
    lesson = await _lock(s, lesson_id, parent)
    if lesson.starts_at > clock.now() and not is_safety:
        raise AppError("error.lesson_not_started")
    complaint = Complaint(lesson_id=lesson.id, parent_id=parent.id, is_safety=is_safety, text=text)
    s.add(complaint)
    await s.flush()
    # A lesson already settled stays settled; the complaint is still looked into.
    if lesson.status in (LessonStatus.REPORTED, LessonStatus.SCHEDULED) and lesson.starts_at <= clock.now():
        lesson.status = LessonStatus.DISPUTED
    if is_safety:
        await people.suspend_tutor(s, None, lesson.tutor_id, f"Safety concern, complaint {complaint.id}")
    await notify_staff(s, "staff.safety_problem" if is_safety else "staff.problem",
                       buttons=[[["staff.btn.open", f"co:case:{complaint.id}"]]], number=complaint.id, text=text)
    audit(s, parent, "problem_reported", f"complaint:{complaint.id}", lesson=lesson.id, safety=is_safety)
    return complaint


async def resolve_problem(s: AsyncSession, staff: User, complaint_id: int, count_lesson: bool) -> None:
    require(staff, *STAFF)
    complaint = await s.get(Complaint, complaint_id, with_for_update=True, populate_existing=True)
    if not complaint or complaint.resolved_at:
        raise AppError("error.already_done")
    lesson = await s.get(Lesson, complaint.lesson_id, with_for_update=True, populate_existing=True)
    complaint.resolution = "counted" if count_lesson else "credited"
    complaint.resolved_by, complaint.resolved_at = staff.id, clock.now()
    key, amount = "parent.problem_closed", 0
    if lesson.status == LessonStatus.DISPUTED:
        if count_lesson:
            _confirm(lesson, "staff")
        else:
            amount, key = billing.give_back(s, lesson, "problem"), "parent.problem_credited"
    else:
        complaint.resolution = "closed"
    notify(s, complaint.parent_id, key, when=i18n.when(lesson.starts_at), amount=i18n.money(amount))
    audit(s, staff, "problem_resolved", f"complaint:{complaint.id}", result=complaint.resolution)


async def skip_paused(s: AsyncSession, lesson_id: int) -> None:
    """Credit a lesson that could not happen because its tutor is suspended."""
    lesson = await s.get(Lesson, lesson_id, with_for_update=True, populate_existing=True)
    tutor = await s.get(Tutor, lesson.tutor_id)
    if (lesson.status == LessonStatus.SCHEDULED and tutor.status == TutorStatus.SUSPENDED
            and tutor.suspended_at <= lesson.starts_at <= clock.now()):
        amount = billing.give_back(s, lesson, "tutor_paused")
        notify(s, lesson.parent_id, "parent.credit_added", amount=i18n.money(amount))


async def chase_form(s: AsyncSession, lesson_id: int) -> None:
    """Remind the tutor after 3 hours, then tell the coordinators after 24."""
    lesson = await s.get(Lesson, lesson_id, with_for_update=True, populate_existing=True)
    if lesson.status != LessonStatus.SCHEDULED:
        return
    late = clock.now() - lesson.ends_at
    info = {**await describe(s, await s.get(Assignment, lesson.assignment_id)), "when": i18n.when(lesson.starts_at)}
    if late >= timedelta(hours=24) and lesson.form_reminders < 2:
        lesson.form_reminders = 2
        await notify_staff(s, "staff.form_missing", [Role.COORDINATOR, Role.ADMIN],
                           name=(await s.get(User, lesson.tutor_id)).name, **info)
    elif late >= timedelta(hours=3) and lesson.form_reminders < 1:
        lesson.form_reminders = 1
        notify(s, lesson.tutor_id, "tutor.form_missing", [[["btn.send_form", f"rp:{lesson.id}"]]], **info)


async def message_target(s: AsyncSession, sender: User, assignment_id: int) -> int:
    a = await s.get(Assignment, assignment_id)
    if not a or sender.id not in (a.parent_id, a.tutor_id):
        raise AppError("error.not_found")
    if a.status not in LIVE:
        raise AppError("error.chat_closed")
    return a.tutor_id if sender.id == a.parent_id else a.parent_id


async def send_message(s: AsyncSession, sender: User, assignment_id: int, text: str) -> None:
    """Pass a message on without showing either side's phone number or username."""
    target = await message_target(s, sender, assignment_id)
    s.add(Message(assignment_id=assignment_id, sender_id=sender.id, text=text))
    info = await describe(s, await s.get(Assignment, assignment_id))
    notify(s, target, "message.from_tutor" if sender.role == Role.TUTOR else "message.from_parent",
           [[["btn.reply", f"msg:{assignment_id}"]]], text=text, language=i18n.word(f"lang.{i18n.lang_of(sender)}"), **info)
