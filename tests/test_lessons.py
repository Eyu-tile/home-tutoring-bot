import pytest
from sqlalchemy import select
from test_flow import fails
from test_money import FORM

from app import jobs
from app.models import LessonReport, Outbox, Tutor
from app.services import billing, lessons


@pytest.fixture
async def first(s, w, time):
    """A running assignment, just after its first lesson."""
    await w.price()
    parent, tutor = await w.parent(), await w.tutor()
    a = await w.running(parent, tutor)
    lesson = (await w.lessons(a))[0]
    time.at(lesson.ends_at)
    return parent, tutor, lesson


async def test_form_reaches_the_parent_and_is_confirmed(s, first):
    parent, tutor, lesson = first
    await lessons.send_form(s, tutor, lesson.id, **FORM)
    update = await s.scalar(select(Outbox).where(Outbox.user_id == parent.id, Outbox.key == "parent.lesson_update"))
    assert "Fractions" in str(update.params)
    assert (await s.get(LessonReport, lesson.id)).is_starting
    await fails("error.already_done", lessons.send_form(s, tutor, lesson.id, **FORM))
    await lessons.confirm_lesson(s, parent, lesson.id)
    assert (lesson.status, lesson.confirmed_by) == ("confirmed", "parent")
    await fails("error.already_done", lessons.confirm_lesson(s, parent, lesson.id))


async def test_form_rules(s, w, first):
    _, tutor, lesson = first
    await fails("error.starting_score", lessons.send_form(s, tutor, lesson.id, **{**FORM, "score": None, "max_score": None}))
    await fails("error.form_incomplete", lessons.send_form(s, tutor, lesson.id, **{**FORM, "understanding": 9}))
    await fails("error.score", lessons.send_form(s, tutor, lesson.id, **{**FORM, "score": 30}))
    await fails("error.not_found", lessons.send_form(s, await w.tutor(), lesson.id, **FORM))


async def test_future_lesson_has_no_form(s, w, first):
    from app.models import Assignment

    _, tutor, lesson = first
    second = (await w.lessons(await s.get(Assignment, lesson.assignment_id)))[1]
    await fails("error.lesson_not_started", lessons.send_form(s, tutor, second.id, **FORM))


async def test_silence_confirms_after_48_hours(s, sm, first, time):
    _, tutor, lesson = first
    await lessons.send_form(s, tutor, lesson.id, **FORM)
    await s.commit()
    time.go(hours=47)
    await jobs.run(sm)
    await s.refresh(lesson)
    assert lesson.status == "reported"
    time.go(hours=1)
    await jobs.run(sm)
    await s.refresh(lesson)
    assert (lesson.status, lesson.confirmed_by) == ("confirmed", "auto")


async def test_reported_problem_stays_on_hold(s, sm, w, first, time):
    parent, tutor, lesson = first
    await lessons.send_form(s, tutor, lesson.id, **FORM)
    complaint = await lessons.report_problem(s, parent, lesson.id, False, "Left early")
    await s.commit()
    time.go(days=5)
    await jobs.run(sm)
    await s.refresh(lesson)
    assert lesson.status == "disputed"
    assert not await s.scalar(select(Outbox).where(Outbox.user_id == tutor.id, Outbox.params["text"].astext == "Left early"))
    await lessons.resolve_problem(s, await w.admin(), complaint.id, False)
    assert lesson.status == "credited" and await billing.credit_balance(s, parent.id) == 30000
    await fails("error.already_done", lessons.resolve_problem(s, await w.admin(), complaint.id, True))


async def test_no_show_can_be_reported_without_a_form(s, w, first):
    parent, _, lesson = first
    complaint = await lessons.report_problem(s, parent, lesson.id, False, "Nobody came")
    await lessons.resolve_problem(s, await w.admin(), complaint.id, False)
    assert await billing.credit_balance(s, parent.id) == 30000


async def test_safety_concern_pauses_the_tutor(s, sm, w, first, time):
    parent, tutor, lesson = first
    await lessons.report_problem(s, parent, lesson.id, True, "I am worried")
    assert (await s.get(Tutor, tutor.id)).status == "suspended"
    await s.commit()
    time.go(days=2, hours=1)  # the Wednesday lesson passes while paused
    await jobs.run(sm)
    assert await billing.credit_balance(s, parent.id) == 30000


async def test_excused_lesson_is_not_charged(s, first):
    parent, tutor, lesson = first
    await lessons.send_form(s, tutor, lesson.id, attendance="excused")
    assert lesson.status == "credited" and await billing.credit_balance(s, parent.id) == 30000


async def test_absence_is_charged_and_starting_score_still_waits(s, first):
    _, tutor, lesson = first
    await lessons.send_form(s, tutor, lesson.id, attendance="absent")
    assert lesson.status == "reported"
    assert await lessons.needs_starting_score(s, lesson.assignment_id)


async def test_missing_form_is_chased_once_per_step(s, sm, first, time):
    _, tutor, _ = first
    await s.commit()

    async def sent(key):
        return len((await s.scalars(select(Outbox).where(Outbox.key == key))).all())

    time.go(hours=3)
    await jobs.run(sm)
    await jobs.run(sm)
    assert (await sent("tutor.form_missing"), await sent("staff.form_missing")) == (1, 0)
    time.go(hours=21)
    await jobs.run(sm)
    await jobs.run(sm)
    assert (await sent("tutor.form_missing"), await sent("staff.form_missing")) == (1, 1)


async def test_messages_pass_through_the_bot(s, w, first):
    parent, tutor, lesson = first
    await lessons.send_message(s, parent, lesson.assignment_id, "Which page?")
    note = await s.scalar(select(Outbox).where(Outbox.key == "message.from_parent"))
    assert note.user_id == tutor.id and parent.phone not in str(note.params)
    await fails("error.not_found", lessons.send_message(s, await w.parent(), lesson.assignment_id, "hi"))


async def test_pay_file_has_only_confirmed_lessons(s, w, first):
    parent, tutor, lesson = first
    admin = await w.admin()
    await lessons.send_form(s, tutor, lesson.id, **FORM)
    assert await billing.lessons_export(s, admin, lesson.starts_at.date()) == []
    await lessons.confirm_lesson(s, parent, lesson.id)
    rows = await billing.lessons_export(s, admin, lesson.starts_at.date())
    assert [(r[1], r[4], r[5]) for r in rows] == [("Dawit Bekele", "2027-01-04 15:00", "300.00")]
