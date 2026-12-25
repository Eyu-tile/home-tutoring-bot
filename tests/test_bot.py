"""Drives the real dispatcher with fake Telegram updates."""

import html
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.methods import (
    AnswerCallbackQuery,
    EditMessageReplyMarkup,
    EditMessageText,
    GetMe,
    SendMessage,
)
from aiogram.types import Chat, Message, User
from sqlalchemy import select

from app import clock, formats, i18n, jobs
from app.bot import home
from app.bot.outbox import flush
from app.bot.router import make_dispatcher
from app.config import Config
from app.models import Goal, Invoice, Lesson, Rating, Tutor
from app.models import User as Person
from app.services import people

TAG = re.compile(r"</?(b|code)>")


class FakeTelegram(BaseSession):
    def __init__(self):
        super().__init__()
        self.sent, self.number = [], 0

    async def make_request(self, bot, method, timeout=None):
        self.sent.append(method)
        if isinstance(method, GetMe):
            return User(id=1, is_bot=True, first_name="Bot", username="test_bot")
        if isinstance(method, AnswerCallbackQuery):
            return True
        text = getattr(method, "text", None)
        if text:
            assert len(text) <= 4096
            assert "{" not in text, text
            assert not re.search(r"[<>]|&(?!amp;|lt;|gt;)", TAG.sub("", text)), text  # valid Telegram HTML
        markup = getattr(method, "reply_markup", None)
        for row in markup.inline_keyboard if markup else []:
            for button in row:
                assert button.web_app or len(button.callback_data.encode()) <= 64
        self.number += 1
        return Message(message_id=self.number, date=datetime.now(UTC), chat=Chat(id=method.chat_id, type="private"), text=text)

    async def stream_content(self, *a, **kw):
        yield b""

    async def close(self):
        pass


class Phone:
    """One person using the bot."""

    def __init__(self, app, telegram_id):
        self.app, self.id = app, telegram_id

    async def _update(self, **kw):
        self.app.count += 1
        self.mark = len(self.app.telegram.sent)
        await self.app.dp.feed_raw_update(self.app.bot, {"update_id": self.app.count, **kw})

    @property
    def me(self):
        return {"id": self.id, "is_bot": False, "first_name": "Tg"}

    def _message(self, **kw):
        return {"message_id": self.app.count, "date": 1, "chat": {"id": self.id, "type": "private"}, **kw}

    async def say(self, text):
        await self._update(message=self._message(**{"from": self.me}, text=text))

    async def send(self, **kw):
        await self._update(message=self._message(**{"from": self.me}, **kw))

    async def photo(self, name):
        await self.send(photo=[{"file_id": name, "file_unique_id": name, "width": 1, "height": 1}])

    async def tap(self, data):
        bot = {"id": 1, "is_bot": True, "first_name": "Bot"}
        await self._update(callback_query={"id": "1", "from": self.me, "chat_instance": "1", "data": data,
                                           "message": {**self._message(text="x"), "from": bot}})

    def buttons(self):
        """Newest first, so a label finds the current button."""
        out = []
        for m in reversed(self.app.telegram.sent):
            if isinstance(m, SendMessage | EditMessageText | EditMessageReplyMarkup) and m.chat_id == self.id and m.reply_markup:
                out += [(b.text, b.callback_data) for row in m.reply_markup.inline_keyboard for b in row]
        return out

    async def press(self, label):
        for text, data in self.buttons():
            if label in text:
                return await self.tap(data)
        raise AssertionError(f"no button {label!r} in {[t for t, _ in self.buttons()][:15]}")

    def new(self):
        """Text this person received since their last action."""
        return "\n---\n".join(html.unescape(m.text) for m in self.app.telegram.sent[self.mark:]
                              if isinstance(m, SendMessage | EditMessageText) and m.chat_id == self.id)

    def all(self):
        return "\n---\n".join(html.unescape(m.text) for m in self.app.telegram.sent
                              if isinstance(m, SendMessage | EditMessageText) and m.chat_id == self.id)


@pytest.fixture
async def app(sm, time):
    telegram = FakeTelegram()
    bot = Bot("1:test", session=telegram, default=DefaultBotProperties(parse_mode="HTML"))
    return SimpleNamespace(sm=sm, time=time, telegram=telegram, bot=bot, dp=make_dispatcher(sm), count=0)


async def apply_as_tutor(p, name="Dawit Bekele"):
    await p.say("/start")
    await p.press("English")
    await p.press("Become a tutor")
    await p.say(name)
    await p.send(contact={"phone_number": "+251922345678", "first_name": "x", "user_id": p.id})
    for label in ("Mathematics", "Done", "Grade 5", "Done", "Amharic", "Done", "Bole", "Done"):
        await p.press(label)
    for label in ("Mon", "7:00 in the morning", "7:00 in the evening", "Wed", "7:00 in the morning", "7:00 in the evening", "Done"):
        await p.press(label)
    await p.say("Ten years <teaching> & tutoring")
    for name in ("face", "id", "certificate"):
        await p.photo(name)
    await p.press("Done")
    await p.press("Skip")
    await p.press("Agree and send")
    assert "Your application was sent" in p.new()


LABELS = {
    "en": ["English", "Find a tutor", "I agree", "Grade 5", "Find a tutor", "Sara", "Mathematics", "Amharic", "Mon", "3:00 in the afternoon",
           "Wed", "3:00 in the afternoon", "Done", "Skip", "Send request", "See the tutor", "Choose this tutor", "Confirm lesson"],
    "am": ["አማርኛ", "አስጠኚ ፈልግ", "እስማማለሁ", "5ኛ ክፍል", "አስጠኚ ፈልግ", "Sara", "ሒሳብ", "አማርኛ", "ሰኞ", "ከሰዓት 9:00",
           "ረቡዕ", "ከሰዓት 9:00", "ጨርሻለሁ", "እለፍ", "ጥያቄውን ላክ", "አስጠኚውን እይ", "ይህን አስጠኚ", "ትምህርቱን አረጋግጥ"],
    "om": ["Afaan Oromoo", "Barsiisaa barbaadi", "Nan waliigala", "Kutaa 5", "Barsiisaa barbaadi", "Sara", "Herrega", "Afaan Amaaraa", "Wiixata",
           "sa'aatii 9:00", "Roobii", "sa'aatii 9:00", "Xumureera", "Irra darbi", "Gaaffii ergi", "Barsiisaa ilaali", "Barsiisaa kana", "Barnoota mirkaneessi"],
}


@pytest.mark.parametrize("lang", ["en", "am", "om"])
async def test_full_flow_from_link_to_confirmed_lesson(app, lang):
    admin, tutor, parent = Phone(app, 1), Phone(app, 50), Phone(app, 60)
    label = iter(LABELS[lang])

    async def press_next():
        await parent.press(next(label))

    # Admin sets a price and creates a partner link.
    await admin.say("/start")
    await admin.press("English")
    await admin.press("Prices")
    await admin.press("Mathematics")
    await admin.say("1-4: 200\n5: 300")
    assert "Done" in admin.new()
    await admin.press("Menu")
    await admin.press("Partners")
    await admin.press("Add partner")
    await admin.say("Bole School")
    code = re.search(r"start=(\S+)", admin.new())[1]

    await apply_as_tutor(tutor)
    assert "New tutor application" in admin.all()
    await admin.press("Review")
    await admin.press("Documents")
    await admin.press("Back")
    await admin.press("Approve")
    assert "You are approved" in tutor.all()

    # The parent arrives from the partner link and asks for a tutor.
    await parent.say(f"/start {code}")
    await press_next()  # language
    await press_next()  # find a tutor
    await parent.say("Hana Tesfaye")
    await parent.say("0911 234 567")
    await parent.press("Bole" if lang == "en" else {"am": "ቦሌ", "om": "Boolee"}[lang])
    await press_next()  # consent
    await parent.say("Sara")
    for _ in range(10):  # grade, find a tutor, child, subject, language, Monday, time, Wednesday, time, done
        await press_next()
    await parent.press(parent.buttons()[0][0])  # first date offered
    skip = next(label)
    await parent.press(skip)  # budget
    await parent.press(skip)  # notes
    await press_next()  # send

    # The coordinator offers it, the tutor accepts.
    await admin.press("Open")
    await admin.press("Find tutors")
    await admin.press("Offer to Dawit")
    assert "Bole" in tutor.all() and "Sara" not in tutor.all()
    await tutor.press("Accept")

    await press_next()  # see the tutor
    assert "Dawit" in parent.new() and "Bekele" not in parent.new() and "922345678" not in parent.new()
    await press_next()  # choose
    await parent.say("House 5, blue gate")
    assert "2,400" in parent.new()
    await tutor.say("/menu")
    await tutor.press("My students")
    assert "blue gate" not in tutor.all()

    # Payment releases the address.
    await admin.say("/menu")
    await admin.press("Unpaid (1)")
    await admin.press("Hana Tesfaye")
    await admin.press("Mark as paid")
    await admin.press("money received")
    await tutor.press("My students")
    assert "House 5, blue gate" in tutor.new()

    # The lesson takes place, the tutor sends the form, the parent confirms.
    async with app.sm() as s:
        lesson = await s.scalar(select(Lesson).order_by(Lesson.starts_at).limit(1))
    app.time.at(lesson.ends_at)
    await tutor.say("/menu")
    await tutor.press("Lessons")
    await tutor.press("Send lesson form")
    await tutor.press("Present")
    await tutor.say("Fractions <1/2>")
    await tutor.press("4")
    await tutor.press("None was set")
    await tutor.photo("page")
    await tutor.say("30/20")
    assert "16/20" in tutor.new()
    await tutor.say("12/20")
    await tutor.press("Skip")
    assert "Fractions <1/2>" in parent.all() and "12/20" in parent.all()
    await press_next()  # confirm

    async with app.sm() as s:
        assert (await s.get(Lesson, lesson.id)).status == "confirmed"
        assert (await s.scalar(select(Invoice))).status == "paid"
        assert (await s.scalar(select(Person).where(Person.telegram_id == 60))).language == lang
    await admin.say("/menu")
    await admin.press("Partners")
    await admin.press("Bole School")
    assert re.findall(r"(Opened|Registered|Requested a tutor|Paid): (\d)", admin.new()) == [
        ("Opened", "1"), ("Registered", "1"), ("Requested a tutor", "1"), ("Paid", "1")]
    # Results, goal, rating and another tutor work in the chat as well.
    await parent.tap("pa:results")
    assert "12/20" in parent.new() and "Dawit" in parent.new() and "Bekele" not in parent.new()
    await parent.tap("pa:goal:1")
    await parent.say("120")
    await parent.say("85%")
    await parent.say("40/40/2020")
    async with app.sm() as s:
        assert not await s.scalar(select(Goal))
    exam = clock.today() + timedelta(days=20)
    if lang != "en":
        exam = formats.to_ethiopian(exam)
    else:
        exam = (exam.year, exam.month, exam.day)
    await parent.say("/".join(str(x) for x in reversed(exam)))
    await parent.tap("pa:goal:1")
    await parent.press("90%")
    await parent.press(skip)  # keeps the exam date
    await parent.tap("pa:results")
    assert "90%" in parent.new() and "20" in parent.new()
    await parent.tap("pa:rate:1")
    await parent.press("⭐⭐⭐⭐⭐")
    await parent.say("Kind")
    await parent.tap("pa:swap:1")
    await parent.say("Sara")
    assert "asks for another tutor" in admin.all()
    async with app.sm() as s:
        saved = await s.scalar(select(Goal))
        assert (saved.target, saved.exam_date) == (90, clock.today() + timedelta(days=20))
        assert (await s.scalar(select(Rating))).stars == 5

    # The parent never got a message in the wrong language.
    if lang != "en":
        assert not re.search(r"\b(the|lesson|your|tutor)\b", parent.all(), re.I)


async def test_every_menu_button_opens(app):
    """No screen a role can reach from its menu crashes."""
    admin, tutor, parent = Phone(app, 1), Phone(app, 50), Phone(app, 60)
    await admin.say("/start")
    await admin.press("English")
    await apply_as_tutor(tutor)
    async with app.sm.begin() as s:
        (await s.scalar(select(Tutor))).status = "approved"
    await parent.say("/start")
    await parent.press("English")
    await parent.press("Find a tutor")
    for text in ("Hana", "0911234567"):
        await parent.say(text)
    await parent.press("Bole")
    await parent.press("I agree")
    await parent.say("Sara")
    await parent.press("Grade 5")
    for person in (admin, tutor, parent):
        queue, seen = ["home"], set()
        while queue:
            data = queue.pop()
            kind = data.split(":")[0]
            if data in seen or kind in ("ch", "pk", "sl", "lang") or data.startswith(("ad:stop", "set:cal", "ad:fire")):
                continue
            seen.add(data)
            await person.tap(data)
            assert "Something went wrong" not in person.new(), data
            queue += [d for _, d in person.buttons() if d not in seen]
        assert len(seen) > 5


async def test_roles_and_old_buttons(app):
    parent = Phone(app, 60)
    await parent.say("/start")
    await parent.press("English")
    for data in ("ad:ok:1", "co:req:1", "ad:inv", "pa:kids", "tu:students", "rp:1"):
        await parent.tap(data)
        assert "You cannot do this" in parent.new(), data
    for data in ("nonsense", "ch:1:yes", "pk:9:1", "sl:3:0", "ad:"):
        await parent.tap(data)
        assert "earlier step" in parent.new(), data
    await parent.press("Find a tutor")
    await parent.say("Hana")
    await parent.send(contact={"phone_number": "0911234567", "first_name": "x", "user_id": 999})
    assert "your own contact" in parent.new()
    await parent.say("not a phone")
    assert "does not look like a phone" in parent.new()
    await parent.say("0911234567")
    assert "Which area" in parent.new()


async def test_staff_invite_link(app):
    admin, coordinator = Phone(app, 1), Phone(app, 70)
    await admin.say("/start")
    await admin.press("English")
    await admin.press("👥 Staff")
    await admin.press("Invite a coordinator")
    code = re.search(r"start=(\S+)", admin.new())[1]
    assert len(code) <= 64
    await coordinator.say(f"/start {code}")
    await coordinator.press("English")
    assert "Team menu" in coordinator.new() and "Prices" not in str(coordinator.buttons())


async def test_queued_message_waits_for_the_next_run(app):
    """A notification written by a scheduled job is sent, and only once."""
    from app.services.core import notify

    phone = Phone(app, 60)
    await phone.say("/start")
    async with app.sm.begin() as s:
        notify(s, (await s.scalar(select(Person))).id, "tutor.approved")
    await jobs.run(app.sm)
    await flush(app.bot, app.sm)
    await flush(app.bot, app.sm)
    assert phone.all().count("You are approved") == 1


async def test_level_check(app):
    import json

    from app.services import growth, people

    options = {x: ["1", "2", "3"] for x in i18n.LANGUAGES}
    question = {"subject": "Mathematics", "grade": 5, "text": dict.fromkeys(i18n.LANGUAGES, "1 + 1 < 3?"), "options": options, "correct": 1}
    topics = [dict.fromkeys(i18n.LANGUAGES, t) for t in ("Adding", "Fractions")]
    file = {"approved_by": "Teacher", "questions": [{**question, "topic": topics[i % 2]} for i in range(8)]}
    async with app.sm.begin() as s:
        admin = await people.open_user(s, 1)
        assert await growth.import_questions(s, admin, json.dumps(file).encode()) == 8
        file["questions"][0]["correct"] = 7
        with pytest.raises(Exception, match="staff.error.questions"):
            await growth.import_questions(s, admin, json.dumps(file).encode())
    child = Phone(app, 60)
    await child.say("/start")
    await child.press("English")
    await child.press("Free level check")
    await child.press("Grade 5: Mathematics")
    for _ in range(8):
        await child.press("2")
    assert "Result: 8 of 8" in child.new() and "Find a tutor" in str(child.buttons()[:2])

    # The public page links straight to the check, also for someone who must pick a language first.
    visitor = Phone(app, 71)
    await visitor.say("/start check")
    await visitor.press("English")
    assert "Grade 5: Mathematics" in str(visitor.buttons())


async def test_dashboard_button_needs_an_address(app, monkeypatch):
    parent = Phone(app, 60)
    await parent.say("/start")
    await parent.press("English")
    assert not any("dashboard" in text for text, _ in parent.buttons())
    async with app.sm.begin() as s:
        user = await s.scalar(select(Person).where(Person.telegram_id == 60))
        await people.register_parent(s, user, "Hana", "0911234567", 1)
    monkeypatch.setattr(home, "config", lambda: Config(web_url="https://x.example"))
    await parent.say("/start")
    button = app.telegram.sent[-1].reply_markup.inline_keyboard[0][0]
    assert (button.text, button.web_app.url) == ("📊 Open dashboard", "https://x.example/app")
