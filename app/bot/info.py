"""What anyone can see before registering, and the free level check."""

from datetime import timedelta

from sqlalchemy import select

from app import clock, i18n
from app.bot.ctx import Ctx, action, grid, step
from app.models import (
    Area,
    Grade,
    Question,
    Subject,
    Tutor,
    TutorArea,
    TutorStatus,
    TutorSubject,
    User,
)
from app.services import billing, growth
from app.services.core import AppError


def start_button(c: Ctx) -> list:
    return [c.btn("btn.find_tutor", "reg:parent" if c.user.role is None else "pa:new")]


async def price_table(c: Ctx) -> list[str]:
    lines = []
    grades = await c.s.scalars(select(Grade).where(Grade.active).order_by(Grade.position))
    subjects = (await c.s.scalars(select(Subject).where(Subject.active).order_by(Subject.id))).all()
    for grade in grades.all():
        cells = []
        for subject in subjects:
            price = await billing.current_price(c.s, grade.id, subject.id)
            if price:
                cells.append(f"{c.r(i18n.names(subject.names))} {c.r(i18n.money(price))}")
        if cells:
            lines.append(f"<b>{c.r(i18n.names(grade.names))}</b>: " + ", ".join(cells))
    return lines


@action("in:prices")
async def prices(c: Ctx) -> None:
    lines = await price_table(c)
    text = c.t("prices.title") + "\n\n" + "\n".join(lines) if lines else c.t("prices.none")
    await c.say(text, [start_button(c), [c.btn("btn.menu", "home")]])


async def profile_text(c: Ctx, tutor: Tutor) -> str:
    """What parents may see: first name only, and never a phone number."""
    user = await c.s.get(User, tutor.user_id)
    subjects = await c.s.scalars(select(Subject).where(
        Subject.id.in_(select(TutorSubject.subject_id).where(TutorSubject.tutor_id == tutor.user_id))))
    grades = (await c.s.scalars(select(Grade).where(
        Grade.id.in_(select(TutorSubject.grade_id).where(TutorSubject.tutor_id == tutor.user_id))).order_by(Grade.position))).all()
    areas = await c.s.scalars(select(Area).where(
        Area.id.in_(select(TutorArea.area_id).where(TutorArea.tutor_id == tutor.user_id))))
    return c.t(
        "tutor.profile", name=user.name.split()[0],
        badge=i18n.word("tutor.verified") if tutor.status == TutorStatus.APPROVED else "",
        subjects=i18n.join([i18n.names(x.names) for x in subjects]), grades=i18n.join([i18n.names(x.names) for x in grades]),
        languages=i18n.join([i18n.word(f"lang.{x}") for x in tutor.languages]),
        areas=i18n.join([i18n.names(x.names) for x in areas]), bio=tutor.bio)


@action("in:tutors")
async def tutors(c: Ctx) -> None:
    rows = (await c.s.scalars(select(Tutor).where(Tutor.status == TutorStatus.APPROVED).order_by(Tutor.approved_at).limit(3))).all()
    if not rows:
        return await c.say(c.t("tutors.none"), [start_button(c), [c.btn("btn.menu", "home")]])
    for tutor in rows:
        await c.bot.send_photo(c.chat_id, tutor.photo)
        await c.say(await profile_text(c, tutor))
    await c.say(c.t("tutors.end"), [start_button(c), [c.btn("btn.menu", "home")]])


@action("in:sample")
async def sample(c: Ctx) -> None:
    math = {"en": "Mathematics", "am": "ሒሳብ", "om": "Herrega"}
    w = i18n.word
    lines = [w("lesson.attendance", value=w("attendance.present")), w("lesson.topic", value=w("sample.topic")),
             w("lesson.understanding", value=4), w("lesson.homework_done", value=w("homework.done")),
             w("lesson.homework", value=w("sample.homework")), w("lesson.score", score=16, max=20),
             w("lesson.comment", value=w("sample.comment"))]
    yesterday = clock.now().replace(hour=13, minute=0) - timedelta(days=1)
    text = c.t("parent.lesson_update", child="Sara", subject=i18n.names(math), when=i18n.when(yesterday),
               lines=i18n.join(lines, "\n"), hours=48, grade="", slots="")
    await c.say(c.t("sample.title") + "\n\n" + text, [start_button(c), [c.btn("btn.menu", "home")]])


@action("lc:start")
async def check_start(c: Ctx) -> None:
    pairs = await growth.available_checks(c.s)
    if not pairs:
        raise AppError("error.not_found")
    choices = [(f"{c.r(i18n.names(g.names))}: {c.r(i18n.names(x.names))}", f"{g.id}-{x.id}") for g, x in pairs]
    await c.ask("check.pair", c.t("check.intro"), grid(choices, 1))


@step("check.pair", "choice")
async def check_pair(c: Ctx, value: str) -> None:
    grade, subject = (int(x) for x in value.split("-"))
    await c.put(left=await growth.pick_questions(c.s, grade, subject), answers={})
    await next_question(c)


async def next_question(c: Ctx) -> None:
    d = await c.data()
    q = await c.s.get(Question, d["left"][0])
    lang = i18n.lang_of(c.user)
    options = [(text, str(i)) for i, text in enumerate(q.options[lang])]
    await c.ask("check.answer", c.t("check.question", number=len(d["answers"]) + 1, total=growth.CHECK_LENGTH,
                                    text=i18n.names(q.text)), grid(options, 1))


@step("check.answer", "choice")
async def check_answer(c: Ctx, value: str) -> None:
    d = await c.data()
    first, *left = d["left"]
    answers = {**d["answers"], str(first): int(value)}
    await c.put(left=left, answers=answers)
    if left:
        return await next_question(c)
    result, strong, weak = await growth.finish_check(c.s, c.user, {int(k): v for k, v in answers.items()})
    await c.finish()

    def topics(items):
        return i18n.join([i18n.names(x) for x in items]) if items else "–"

    await c.say(c.t("check.result", score=result.score, total=result.total, strong=topics(strong), weak=topics(weak)),
                [start_button(c), [c.btn("btn.menu", "home")]])
