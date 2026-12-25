"""What every signed-in person can ask for: who they are, texts, photos and their settings."""

import re
from datetime import timedelta

from aiohttp import web
from sqlalchemy import select

from app import clock, formats, i18n
from app.models import (
    STAFF,
    Assignment,
    Child,
    Grade,
    Lesson,
    LessonReport,
    ParentProfile,
    Price,
    Role,
    Subject,
    Topic,
    Tutor,
    TutorStatus,
)
from app.services import billing, lessons, people
from app.services.core import AppError, int_setting, notify
from app.web.api import Web, get, post

# Texts the page needs. The rest of the bot's texts stay on the server.
PREFIXES = ("web", "btn", "attendance", "homework", "lesson_status", "status", "lang", "problem", "calendar")
P, T = Role.PARENT, Role.TUTOR
# Steps that need the chat, such as sharing a contact or sending files
IN_CHAT = {"reg:parent": "btn.find_tutor", "reg:tutor": "btn.become_tutor", "home": "btn.menu"}


@get("me")
async def me(c: Web) -> dict:
    lang = i18n.lang_of(c.user)
    prefixes = (*PREFIXES, "staff") if c.user.role in STAFF else PREFIXES
    keys = [k for k in i18n.TEXTS["en"] if k.split(".")[0] in prefixes]
    months = formats.ETHIOPIAN_MONTHS if c.user.calendar == "ethiopian" else formats.MONTHS
    today = clock.today()
    return {
        "brand": (await c.bot.me()).first_name, "role": c.user.role, "name": c.user.name, "lang": lang, "calendar": c.user.calendar,
        "bot": (await c.bot.me()).username,
        "texts": {k: re.sub(r"</?\w+>", "", i18n.TEXTS[lang].get(k) or i18n.TEXTS["en"][k]) for k in keys},
        "languages": i18n.LANGUAGE_NAMES, "weekdays": formats.WEEKDAYS[lang], "months": months[lang],
        "today": formats.to_ethiopian(today) if c.user.calendar == "ethiopian" else [today.year, today.month, today.day],
        "clock": [[m, c.r(i18n.clock(m))] for m in range(7 * 60, 20 * 60 + 1, 30)],
        "address": (await c.s.get(ParentProfile, c.user.id)).address if c.user.role == P else None,
    }


@post("settings")
async def settings(c: Web) -> None:
    people.set_language(c.user, c.text("language"))
    if c.data.get("calendar") not in ("ethiopian", "international"):
        raise AppError("error.wrong_answer")
    c.user.calendar = c.data["calendar"]
    if c.user.role == P and c.text("address", required=False):
        await people.set_address(c.s, c.user, c.text("address"))


@post("chat")
async def continue_in_chat(c: Web) -> None:
    """Send the button for a step that has to happen in the chat."""
    action = c.data.get("action")
    if action not in IN_CHAT:
        raise AppError("error.not_found")
    notify(c.s, c.user.id, "web.continue", [[[IN_CHAT[action], action]]])


@post("message", P, T)
async def message(c: Web) -> None:
    await lessons.send_message(c.s, c.user, c.number("assignment"), c.text("text"))


async def photo_file(c: Web) -> str:
    if c.data.get("lesson"):
        lesson = await c.s.get(Lesson, c.number("lesson"))
        report = await c.s.get(LessonReport, lesson.id) if lesson else None
        if not report or c.user.id not in (lesson.parent_id, lesson.tutor_id) or not report.homework_photo:
            raise AppError("error.not_found")
        return report.homework_photo
    tutor = await c.s.get(Tutor, c.number("tutor"))
    # Anyone may see approved tutors; staff also see the others.
    known = tutor and (tutor.status == TutorStatus.APPROVED or c.user.role in STAFF or await c.s.scalar(
        select(Assignment.id).where(Assignment.tutor_id == tutor.user_id, Assignment.parent_id == c.user.id).limit(1)))
    if not known:
        raise AppError("error.not_found")
    return tutor.photo


@get("photo")
async def photo(c: Web) -> web.Response:
    raw = (await c.bot.download(await photo_file(c))).read()
    return web.Response(body=raw, content_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


async def named(c: Web, table, *where) -> list[dict]:
    order = table.position if table is Grade else table.id
    rows = await c.s.scalars(select(table).where(table.active, *where).order_by(order))
    return [{"id": x.id, "name": c.r(i18n.names(x.names))} for x in rows]


async def topics(c: Web, a: Assignment) -> list[dict]:
    return await named(c, Topic, Topic.subject_id == a.subject_id, Topic.grade_id == a.grade_id)


@get("catalogue", P)
async def catalogue(c: Web) -> dict:
    """What a parent can ask for, with the price of one lesson."""
    prices = {}
    for grade, subject in (await c.s.execute(select(Price.grade_id, Price.subject_id).distinct())).all():
        amount = await billing.current_price(c.s, grade, subject)
        prices[f"{grade}:{subject}"] = [amount, c.r(i18n.money(amount))]
    children = await c.s.scalars(select(Child).where(Child.parent_id == c.user.id).order_by(Child.id))
    days = [clock.today() + timedelta(days=i) for i in range(1, 15)]
    return {
        "children": [{"id": x.id, "name": x.name, "grade": x.grade_id} for x in children], "grades": await named(c, Grade),
        "subjects": await named(c, Subject), "prices": prices, "minutes": await int_setting(c.s, "lesson_minutes"),
        "days": [[d.isoformat(), c.r(i18n.date(d))] for d in days],
    }
