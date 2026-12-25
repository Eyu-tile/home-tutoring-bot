"""Everything a tutor does."""

import re

from sqlalchemy import select

from app import clock, i18n
from app.bot.ctx import Ctx, action, grid, step
from app.bot.parent import named_choices
from app.models import (
    LIVE,
    Area,
    Assignment,
    AssignmentStatus,
    Grade,
    Lesson,
    LessonStatus,
    Offer,
    OfferStatus,
    ParentProfile,
    Request,
    Role,
    Subject,
    Topic,
    Tutor,
    TutorStatus,
)
from app.services import lessons, people, requests
from app.services.core import AppError

T = Role.TUTOR
MAX_FILE = 20 * 1024 * 1024
MAX_CERTIFICATES = 5


# Application

@action("reg:tutor")
async def apply(c: Ctx) -> None:
    if c.user.role not in (None, T):
        raise AppError("error.has_role")
    tutor = await c.s.get(Tutor, c.user.id)
    if tutor and tutor.status != TutorStatus.REJECTED:
        raise AppError("error.already_applied")
    await c.say(c.t("tutor.apply_intro"))
    await c.ask("tutor.name", c.t("ask.full_name"))


@step("tutor.name", "text")
async def name(c: Ctx, text: str) -> None:
    await c.put(name=text[:80])
    await c.ask("tutor.phone", c.t("ask.phone"))


@step("tutor.phone", "text", "contact")
async def phone(c: Ctx, text: str) -> None:
    await c.put(phone=people.clean_phone(text))
    await c.pick("tutor.subjects", c.t("ask.tutor_subjects"), [(i, x) for x, i in await named_choices(c, Subject, Subject.id)])


@step("tutor.subjects", "pick")
async def subjects(c: Ctx, picked: list) -> None:
    await c.put(subjects=[int(x) for x in picked])
    await c.pick("tutor.grades", c.t("ask.tutor_grades"), [(i, x) for x, i in await named_choices(c, Grade, Grade.position)])


@step("tutor.grades", "pick")
async def grades(c: Ctx, picked: list) -> None:
    await c.put(grades=[int(x) for x in picked])
    await c.pick("tutor.languages", c.t("ask.tutor_languages"), [(x, c.t(f"lang.{x}")) for x in i18n.LANGUAGES])


@step("tutor.languages", "pick")
async def languages(c: Ctx, picked: list) -> None:
    await c.put(languages=picked)
    await c.pick("tutor.areas", c.t("ask.tutor_areas"), [(i, x) for x, i in await named_choices(c, Area, Area.id)])


@step("tutor.areas", "pick")
async def areas(c: Ctx, picked: list) -> None:
    await c.put(areas=[int(x) for x in picked])
    await c.ask_slots("tutor.slots", c.t("ask.tutor_slots"), None)


@step("tutor.slots", "slots")
async def slots(c: Ctx, value: list) -> None:
    await c.put(free=value)
    await c.ask("tutor.bio", c.t("ask.bio"))


@step("tutor.bio", "text")
async def bio(c: Ctx, text: str) -> None:
    await c.put(bio=text)
    await c.ask("tutor.photo", c.t("ask.photo"))


@step("tutor.photo", "photo")
async def photo(c: Ctx, value: dict) -> None:
    await c.put(photo=value["file_id"], documents=[])
    await c.ask("tutor.id", c.t("ask.id_document"))


def _document(kind: str, value: dict) -> dict:
    if value.get("size", 0) > MAX_FILE:
        raise AppError("error.file_size")
    return {"kind": kind, "file_id": value["file_id"], "file_type": value["file_type"]}


@step("tutor.id", "photo", "file")
async def id_document(c: Ctx, value: dict) -> None:
    await c.put(documents=[_document("id", value)])
    await c.ask("tutor.certificate", c.t("ask.certificate"))


@step("tutor.certificate", "photo", "file")
async def certificate(c: Ctx, value: dict) -> None:
    documents = [*(await c.data())["documents"], _document("certificate", value)]
    await c.put(documents=documents)
    if len(documents) > MAX_CERTIFICATES:
        return await ask_video(c)
    return await c.ask("tutor.certificate", c.t("ask.more_certificates"), [[(c.t("btn.done"), "done")]])


@step("tutor.certificate", "choice")
async def certificates_done(c: Ctx, _: str) -> None:
    await ask_video(c)


async def ask_video(c: Ctx) -> None:
    await c.ask("tutor.video", c.t("ask.video"), skip=True)


@step("tutor.video", "video", "choice")
async def video(c: Ctx, value: str | None) -> None:
    await c.put(video=value)
    await c.ask("tutor.consent", c.t("consent.tutor"), [[(c.t("btn.agree_send"), "yes")]])


@step("tutor.consent", "choice")
async def submit(c: Ctx, _: str) -> None:
    d = await c.data()
    await people.register_tutor(
        c.s, c.user, name=d["name"], phone=d["phone"], subjects=d["subjects"], grades=d["grades"], languages=d["languages"],
        areas=d["areas"], slots=d["free"], bio=d["bio"], photo=d["photo"], documents=d["documents"], video=d["video"])
    await c.finish()
    await c.say(c.t("tutor.applied"), [[c.btn("btn.menu", "home")]])


@action("tu:slots", T)
async def edit_slots(c: Ctx) -> None:
    await c.ask_slots("tutor.new_slots", c.t("ask.tutor_slots"), None)


@step("tutor.new_slots", "slots")
async def save_slots(c: Ctx, value: list) -> None:
    await people.set_tutor_slots(c.s, c.user, value)
    await c.finish()
    await c.say(c.t("saved"), [[c.btn("btn.menu", "home")]])


# Offers

@action("tu:offers", T)
async def offers(c: Ctx) -> None:
    items = (await c.s.scalars(select(Offer).where(
        Offer.tutor_id == c.user.id, Offer.status == OfferStatus.PENDING, Offer.expires_at > clock.now()))).all()
    if not items:
        return await c.say(c.t("offers.none"), [[c.btn("btn.menu", "home")]])
    for offer in items:
        r = await c.s.get(Request, offer.request_id)
        info = await requests.describe(c.s, r)
        del info["child"]
        await c.say(
            c.t("tutor.offer", area=i18n.names((await c.s.get(Area, r.area_id)).names), language=i18n.word(f"lang.{r.language}"),
                start=i18n.date(r.start_date), expires=i18n.when(offer.expires_at), **info),
            [[c.btn("btn.accept", f"tu:yes:{offer.id}"), c.btn("btn.decline", f"tu:no:{offer.id}")]])
    return None


@action("tu:yes", T)
async def accept(c: Ctx, offer_id: int) -> None:
    await requests.answer_offer(c.s, c.user, offer_id, True)
    await c.drop_buttons()
    await c.say(c.t("offers.accepted"))


@action("tu:no", T)
async def decline(c: Ctx, offer_id: int) -> None:
    await requests.answer_offer(c.s, c.user, offer_id, False)
    await c.drop_buttons()
    await c.say(c.t("offers.declined"))


# Students and lessons

@action("tu:students", T)
async def students(c: Ctx) -> None:
    approved = (await c.s.get(Tutor, c.user.id)).status == TutorStatus.APPROVED
    items = (await c.s.scalars(select(Assignment).where(Assignment.tutor_id == c.user.id, Assignment.status.in_(LIVE)))).all()
    for a in items:
        # The address appears only while lessons are paid for and the tutor is in good standing.
        released = approved and a.status == AssignmentStatus.ACTIVE
        address = (await c.s.get(ParentProfile, a.parent_id)).address if released else i18n.word("students.address_hidden")
        await c.say(c.t("students.line", address=address, **await requests.describe(c.s, a)), [[c.btn("btn.message_parent", f"msg:{a.id}")]])
    if not items:
        await c.say(c.t("students.none"), [[c.btn("btn.menu", "home")]])


@action("tu:lessons", T)
async def my_lessons(c: Ctx) -> None:
    due = await c.s.scalars(select(Lesson).where(
        Lesson.tutor_id == c.user.id, Lesson.status == LessonStatus.SCHEDULED, Lesson.starts_at <= clock.now())
        .order_by(Lesson.starts_at).limit(10))
    for x in due.all():
        info = await requests.describe(c.s, await c.s.get(Assignment, x.assignment_id))
        await c.say(c.t("lessons.form_due", when=i18n.when(x.starts_at), **info), [[c.btn("btn.send_form", f"rp:{x.id}")]])
    lines = []
    for x in await people.next_lessons(c.s, c.user):
        info = await requests.describe(c.s, await c.s.get(Assignment, x.assignment_id))
        lines.append(c.t("lessons.line", when=i18n.when(x.starts_at), child=info["child"], subject=info["subject"]))
    await c.say(c.t("lessons.upcoming") + "\n" + ("\n".join(lines) or "–"), [[c.btn("btn.menu", "home")]])


# Lesson form: mostly buttons, so it takes under a minute

@action("rp", T)
async def form(c: Ctx, lesson_id: int) -> None:
    await lessons.lesson_for_form(c.s, c.user, lesson_id)
    await c.put(lesson=lesson_id)
    await c.ask("form.attendance", c.t("form.attendance"), [[(c.t(f"attendance.{x}"), x)] for x in lessons.ATTENDANCE])


@step("form.attendance", "choice")
async def attendance(c: Ctx, value: str) -> None:
    d = await c.put(attendance=value)
    if value in ("excused", "absent"):
        return await ask_comment(c)
    lesson = await c.s.get(Lesson, d["lesson"])
    a = await c.s.get(Assignment, lesson.assignment_id)
    topics = (await c.s.scalars(select(Topic).where(
        Topic.subject_id == a.subject_id, Topic.grade_id == a.grade_id, Topic.active).order_by(Topic.id).limit(60))).all()
    text = c.t("form.topic_pick" if topics else "form.topic_type")
    return await c.ask("form.topic", text, grid([(c.r(i18n.names(x.names)), x.id) for x in topics]))


async def ask_understanding(c: Ctx) -> None:
    await c.ask("form.understanding", c.t("form.understanding"), [[(str(i), i) for i in range(1, 6)]])


@step("form.topic", "choice")
async def topic(c: Ctx, value: str) -> None:
    await c.put(topic_id=int(value))
    await ask_understanding(c)


@step("form.topic", "text")
async def topic_text(c: Ctx, value: str) -> None:
    await c.put(topic_text=value[:200])
    await ask_understanding(c)


@step("form.understanding", "choice")
async def understanding(c: Ctx, value: str) -> None:
    await c.put(understanding=int(value))
    await c.ask("form.homework_done", c.t("form.homework_done"), [[(c.t(f"homework.{x}"), x)] for x in lessons.HOMEWORK])


@step("form.homework_done", "choice")
async def homework_done(c: Ctx, value: str) -> None:
    await c.put(homework_done=value)
    await c.ask("form.homework", c.t("form.homework"), skip=True)


@step("form.homework", "choice", "text")
async def homework(c: Ctx, value: str | None) -> None:
    await c.put(homework=value)
    await ask_score(c)


@step("form.homework", "photo")
async def homework_photo(c: Ctx, value: dict) -> None:
    await c.put(homework_photo=value["file_id"], homework=value.get("caption"))
    await ask_score(c)


async def ask_score(c: Ctx) -> None:
    lesson = await c.s.get(Lesson, (await c.data())["lesson"])
    first = await lessons.needs_starting_score(c.s, lesson.assignment_id)
    await c.put(first=first)
    await c.ask("form.score", c.t("form.starting_score" if first else "form.score"), skip=not first)


@step("form.score", "choice", "text")
async def score(c: Ctx, value: str | None) -> None:
    if value:
        found = re.fullmatch(r"(\d{1,4})\s*/\s*(\d{1,4})", value)
        if not found or not int(found[2]) or int(found[1]) > int(found[2]):
            raise AppError("error.score")
        await c.put(score=int(found[1]), max_score=int(found[2]))
    await ask_comment(c)


async def ask_comment(c: Ctx) -> None:
    await c.ask("form.comment", c.t("form.comment"), skip=True)


@step("form.comment", "choice", "text")
async def comment(c: Ctx, value: str | None) -> None:
    d = await c.data()
    fields = ("topic_id", "topic_text", "understanding", "homework_done", "homework", "homework_photo", "score", "max_score")
    await lessons.send_form(c.s, c.user, d["lesson"], attendance=d["attendance"], comment=value, **{k: d.get(k) for k in fields})
    await c.finish()
    await c.say(c.t("form.sent"), [[c.btn("btn.lessons", "tu:lessons"), c.btn("btn.menu", "home")]])
