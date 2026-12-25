"""The dashboards, through real HTTP requests signed the way Telegram signs them."""

import hashlib
import hmac
import json
from datetime import timedelta
from io import BytesIO
from urllib.parse import urlencode

import pytest
from aiogram import Bot
from aiohttp.test_utils import TestClient, TestServer
from sqlalchemy import select

from app import clock, config, i18n
from app.models import (
    Assignment,
    Credit,
    Invoice,
    Lesson,
    LessonReport,
    Offer,
    Outbox,
    Rating,
    Request,
    Topic,
    Tutor,
    User,
)
from app.services import lessons, people
from app.web.api import GET, POST
from app.web.server import make_app
from tests.test_bot import FakeTelegram

TOKEN = "1:test"


def signed(telegram_id, token=TOKEN, age=0, **extra):
    fields = {"auth_date": str(int(clock.now().timestamp()) - age), "user": json.dumps({"id": telegram_id, "first_name": "A"}), **extra}
    text = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    return urlencode({**fields, "hash": hmac.new(secret, text.encode(), hashlib.sha256).hexdigest()})


class Site:
    def __init__(self, client, telegram):
        self.client, self.telegram = client, telegram

    async def ask(self, method, user, name, data=None, header=None, status=200):
        header = header if header is not None else "tma " + signed(user if isinstance(user, int) else user.telegram_id)
        kw = {"params": data} if method == "GET" else {"json": data or {}}
        answer = await self.client.request(method, f"/api/{name}", headers={"Authorization": header}, **kw)
        body = await answer.text()
        assert answer.status == status, body
        return json.loads(body)

    async def get(self, user, name, status=200, /, **data):
        return await self.ask("GET", user, name, data, status=status)

    async def post(self, user, name, status=200, /, **data):
        return await self.ask("POST", user, name, data, status=status)


@pytest.fixture
async def site(sm, time):
    telegram = FakeTelegram()
    bot = Bot(TOKEN, session=telegram)
    async with TestClient(TestServer(make_app(sm, bot))) as client:
        yield Site(client, telegram)


async def test_only_telegram_can_sign_people_in(site, s, w):
    parent = await w.parent()
    await s.commit()
    good = signed(parent.telegram_id)
    other = signed(parent.telegram_id).replace(str(parent.telegram_id), "1")
    for bad in ("", good, "tma ", "tma x", "tma " + other, "tma " + signed(parent.telegram_id, token="2:other"),
                "tma " + good + "&start_param=x", "tma " + signed(parent.telegram_id, age=25 * 3600), "tma " + signed(parent.telegram_id, age=-3600)):
        await site.ask("GET", parent, "parent", header=bad, status=401)
    assert (await site.get(parent, "me"))["role"] == "parent"


async def test_each_role_opens_only_its_own_requests(site, s, w):
    people_ = {"parent": await w.parent(), "tutor": await w.tutor(), "admin": await w.admin(), "nobody": await w.user()}
    coordinator = await w.user()
    coordinator.role = "coordinator"
    people_["coordinator"] = coordinator
    await s.commit()
    for method, table in (("GET", GET), ("POST", POST)):
        for name, (_, roles) in table.items():
            if not roles:
                assert name in ("me", "photo", "settings", "chat")
                continue
            for role, user in people_.items():
                if role not in roles:
                    answer = await site.ask(method, user, name, status=400)
                    assert answer["error"] == i18n.TEXTS["en"]["error.not_allowed"], (role, name)


async def test_pages_open_without_sign_in_and_refuse_other_sites(site):
    for path in ("/", "/?lang=am", "/?lang=om", "/?lang=%3Cscript%3E", "/app", "/health", "/static/app.js"):
        answer = await site.client.get(path)
        assert answer.status == 200
        assert "frame-ancestors https://web.telegram.org" in answer.headers["Content-Security-Policy"]
        assert "$" not in await answer.text() or path.endswith("js")
    assert (await site.client.get("/static/../server.py")).status == 404


async def test_public_page_shows_only_real_prices(site, s, w):
    assert "birr" not in await (await site.client.get("/")).text()
    await w.price(birr=350)
    await w.price(grade=6, birr=300)
    await s.commit()
    page = await (await site.client.get("/")).text()
    assert "<strong>300 birr</strong>" in page and "https://t.me/test_bot" in page
    first, second = page.split("<ul id=")[1:]
    assert "350 birr" in first and "300 birr" not in first and "300 birr" in second
    assert "<table" not in page
    assert "10%" in page and "start=check" not in page  # no approved questions yet


async def test_parent_sees_only_their_own_family(site, s, w, time):
    await w.price()
    tutor, mine, other = await w.tutor(), await w.parent(), await w.parent()
    a = await w.running(mine, tutor)
    lesson = (await w.lessons(a))[0]
    time.at(lesson.ends_at)
    await lessons.send_form(s, tutor, lesson.id, attendance="present", topic_text="Fractions", understanding=4, homework_done="none", score=12, max_score=20)
    await s.commit()

    d = await site.get(mine, "parent")
    course = d["courses"][0]
    assert course["scores"][0]["score"] == "12/20" and course["past"][0]["report"]["topic"] == "Fractions"
    assert course["tutor"]["name"] == "Dawit" and "Bekele" not in json.dumps(d) and "0922345678" not in json.dumps(d)

    empty = await site.get(other, "parent")
    assert not empty["courses"] and not empty["children"] and not empty["invoices"]
    for name, data in {
        "lesson/confirm": {"id": lesson.id}, "lesson/problem": {"id": lesson.id, "kind": "other", "text": "x"}, "rate": {"assignment": a.id, "stars": 1},
        "replace": {"assignment": a.id, "text": "x"}, "goal": {"child": a.child_id, "subject": 1, "target": 5}, "message": {"assignment": a.id, "text": "x"},
        "request/cancel": {"id": a.request_id}, "request/choose": {"id": a.request_id}, "request/refuse": {"id": a.request_id},
        "request": {"child": a.child_id, "subject": 1, "language": "am", "slots": [[0, 600]], "start": "2027-02-01"},
    }.items():
        assert (await site.post(other, name, 400, **data))["error"] == i18n.TEXTS["en"]["error.not_found"], name
    await site.get(other, "photo", 400, lesson=lesson.id)

    await site.post(mine, "lesson/confirm", id=lesson.id)
    await s.refresh(lesson)
    assert (lesson.status, lesson.confirmed_by) == ("confirmed", "parent")


async def test_parent_does_everything_from_asking_to_rating(site, s, w, time):
    await w.price()
    tutor, parent = await w.tutor(), await w.parent(address=None)
    await s.commit()
    child = (await site.post(parent, "child", name="Sara", grade=5))["id"]
    offer = await site.get(parent, "catalogue")
    assert offer["prices"] == {"5:1": [30000, "300 birr"]}
    ask = {"child": child, "subject": 1, "language": "am", "start": offer["days"][0][0]}
    assert "overlap" in (await site.post(parent, "request", 400, **ask, slots=[[0, 900], [0, 930]]))["error"]
    for bad in ([], [[7, 900]], [[0, "900"]], [[0, 1430]], [[True, 900]], "x", None):
        await site.post(parent, "request", 400, **ask, slots=bad)
    await site.post(parent, "request", **ask, slots=[[2, 900], [0, 900]])
    r = await s.scalar(select(Request))
    assert r.slots == [[0, 900, 960], [2, 900, 960]]

    admin = await w.admin()
    await s.commit()
    detail = await site.post(admin, "staff/open", id=r.id)
    assert [x["name"] for x in detail["tutors"]] == ["Dawit Bekele"]
    await site.post(admin, "staff/offer", id=r.id, tutor=tutor.id)
    offers = (await site.get(tutor, "tutor"))["offers"]
    assert "Sara" not in json.dumps(offers)
    await site.post(tutor, "offer", id=offers[0]["id"], accept=True)

    found = (await site.get(parent, "parent"))["requests"][0]
    assert found["tutor"]["name"] == "Dawit"
    await site.post(parent, "request/choose", 400, id=r.id)  # no address yet
    await site.post(parent, "request/choose", id=r.id, address="House 5, blue gate")
    student = (await site.get(tutor, "tutor"))["students"][0]
    assert student["address"] is None and "blue gate" not in json.dumps(await site.get(tutor, "tutor"))

    bill = (await site.get(admin, "admin"))["invoices"][0]
    await site.post(admin, "admin/paid", id=bill["id"])
    await site.post(admin, "admin/paid", 400, id=bill["id"])
    assert (await site.get(tutor, "tutor"))["students"][0]["address"] == "House 5, blue gate"

    a = await s.scalar(select(Assignment))
    await site.post(parent, "rate", 400, assignment=a.id, stars=5)  # before the first lesson
    first = (await w.lessons(a))[0]
    time.at(first.ends_at)
    await site.post(tutor, "form", 400, lesson=first.id, attendance="present", topic_text="Fractions", understanding=4, homework_done="none")  # no starting score
    await site.post(tutor, "form", lesson=first.id, attendance="present", topic_text="Fractions", understanding=4, homework_done="none", score="12/20")
    for bad in (0, 6, "x", None):
        await site.post(parent, "rate", 400, assignment=a.id, stars=bad)
    await site.post(parent, "rate", assignment=a.id, stars=2)
    await site.post(parent, "rate", assignment=a.id, stars=4, text="Kind")
    rating = (await s.scalars(select(Rating))).one()
    assert (rating.stars, rating.text) == (4, "Kind")
    seen = (await site.get(admin, "staff/tutors"))["tutors"][0]
    assert seen["rating"] == [4.0, 1] and seen["comments"] == [[4, "Kind"]]
    assert "Kind" not in json.dumps(await site.get(tutor, "tutor"))

    await site.post(parent, "replace", assignment=a.id, text="Too far")
    await site.post(parent, "replace", 400, assignment=a.id, text="Too far")


async def test_goal_uses_the_parents_calendar(site, s, w, time):
    await w.price()
    parent = await w.parent()
    a = await w.running(parent, await w.tutor())
    await s.commit()
    goal = {"child": a.child_id, "subject": 1}
    for bad in ({"exam": [2027, 2, 30]}, {"exam": [2026, 1, 1]}, {"exam": ["x"]}, {"exam": 5}, {"target": 0}, {"target": 101}):
        await site.post(parent, "goal", 400, **goal, **bad)
    await site.post(parent, "goal", **goal, target=85, exam=[2027, 1, 24])
    await site.post(parent, "settings", language="am", calendar="ethiopian")
    course = (await site.get(parent, "parent"))["courses"][0]
    assert course["target"] == 85 and course["exam"]["days"] == 23 and course["exam"]["ymd"] == [2019, 5, 16]
    await site.post(parent, "goal", **goal, exam=[2019, 5, 17])
    course = (await site.get(parent, "parent"))["courses"][0]
    assert course["target"] is None and course["exam"]["days"] == 24
    assert (await site.get(parent, "me"))["today"] == [2019, 4, 23]


async def test_tutor_reaches_only_their_own_work(site, s, w, time):
    await w.price()
    mine, other, parent = await w.tutor(), await w.tutor(), await w.parent()
    a = await w.running(parent, mine)
    lesson = (await w.lessons(a))[0]
    await s.commit()
    form = {"lesson": lesson.id, "attendance": "present", "topic_text": "x", "understanding": 4, "homework_done": "none", "score": "12/20"}
    await site.post(mine, "form", 400, **form)  # not started
    time.at(lesson.ends_at)
    empty = await site.get(other, "tutor")
    assert not empty["students"] and not empty["due"]
    await site.get(other, "form", 400, lesson=lesson.id)
    await site.post(other, "form", 400, **form)
    assert (await site.get(mine, "form", lesson=lesson.id))["first"] is True
    s.add(Topic(subject_id=2, grade_id=5, name_en="Verbs", name_am="a", name_om="o", active=True))
    await s.commit()
    await site.post(mine, "form", 400, **{**form, "topic": 1})  # a topic of another subject
    for bad in ({"score": "21/20"}, {"score": "x"}, {"understanding": 6}, {"homework_done": "x"}, {"attendance": "x"}, {"topic_text": ""}):
        await site.post(mine, "form", 400, **{**form, **bad})
    await site.post(mine, "form", **form)
    await site.post(mine, "form", 400, **form)
    assert (await s.get(LessonReport, lesson.id)).score == 12


async def test_tutor_pay_shows_after_the_admin_sets_the_share(site, s, w, time):
    await w.price()
    tutor, parent = await w.tutor(), await w.parent()
    a = await w.running(parent, tutor)
    lesson = (await w.lessons(a))[0]
    time.at(lesson.ends_at)
    await lessons.send_form(s, tutor, lesson.id, attendance="absent")
    await lessons.confirm_lesson(s, parent, lesson.id)
    admin = await w.admin()
    await s.commit()
    d = await site.get(tutor, "tutor")
    assert d["earned"] is None and d["month"]["confirmed"] == 1
    for bad in ("0", "101", "x"):
        await site.post(admin, "admin/rule", 400, key="tutor_share_percent", value=bad)
    await site.post(admin, "admin/rule", key="tutor_share_percent", value="70")
    assert (await site.get(tutor, "tutor"))["earned"] == "210 birr"


async def test_suspended_tutor_loses_the_address(site, s, w):
    await w.price()
    tutor, parent = await w.tutor(), await w.parent()
    await w.running(parent, tutor)
    admin = await w.admin()
    await s.commit()
    await site.post(admin, "admin/suspend", id=tutor.id, text="Check")
    d = await site.get(tutor, "tutor")
    assert d["status"] == "suspended" and d["students"][0]["address"] is None


async def test_problem_goes_to_staff_and_is_solved(site, s, w, time):
    await w.price()
    tutor, parent = await w.tutor(), await w.parent()
    lesson = (await w.lessons(await w.running(parent, tutor)))[0]
    time.at(lesson.ends_at)
    admin = await w.admin()
    await s.commit()
    await site.post(parent, "lesson/problem", 400, id=lesson.id, kind="x", text="Late")
    await site.post(parent, "lesson/problem", id=lesson.id, kind="other", text="<b>Late</b>")
    problem = (await site.get(admin, "staff"))["problems"][0]
    assert problem["text"] == "<b>Late</b>" and problem["on_hold"]
    assert "Late" not in json.dumps(await site.get(tutor, "tutor"))
    await site.post(admin, "staff/solve", 400, id=problem["id"], count="no")
    await site.post(admin, "staff/solve", id=problem["id"], count=False)
    assert await s.scalar(select(Credit.amount).where(Credit.lesson_id == lesson.id)) == 30000


async def test_admin_sets_up_the_business(site, s, w):
    admin = await w.admin()
    await s.commit()
    await site.post(admin, "admin/prices", subject=1, prices={"1": "300", "2": "", "3": "350.50"})
    assert (await site.get(admin, "admin/setup"))["prices"] == {"1:1": "300", "3:1": "350.50"}
    for bad in ({"1": "-5"}, {"1": "x"}, {"99": "5"}, {"1": "0"}):
        await site.post(admin, "admin/prices", 400, subject=1, prices=bad)
    await site.post(admin, "admin/list", kind="area", en="Jiren", am="ጅሬን", om="Jireen")
    await site.post(admin, "admin/list", 400, kind="user", en="x", am="x", om="x")
    await site.post(admin, "admin/toggle", kind="area", id=1)
    areas = {x["names"][0]: x["active"] for x in (await site.get(admin, "admin/setup"))["area"]}
    assert areas == {"Bole": False, "Piassa": True, "Jiren": True}
    await site.post(admin, "admin/partner", name="Bright School")
    partner = (await site.get(admin, "admin/partners"))["partners"][0]
    assert partner["link"].startswith("https://t.me/test_bot?start=bright-school-") and partner["qr"].startswith("data:image/svg+xml")
    link = (await site.post(admin, "admin/invite", role="coordinator"))["link"]
    new = await w.user()
    await people.use_invite(s, new, link.split("start=")[1])
    await s.commit()
    await site.get(new, "staff")
    await site.post(admin, "admin/remove", id=new.id)
    await site.get(new, "staff", 400)
    await site.post(admin, "admin/lessons-file")


async def test_admin_reviews_a_tutor(site, s, w):
    admin, one, two = await w.admin(), await w.tutor(approve=False), await w.tutor(approve=False)
    await s.commit()
    assert len((await site.get(admin, "admin"))["pending"]) == 2
    sent = len(site.telegram.sent)
    await site.post(admin, "admin/documents", id=one.id)
    files = [x for x in site.telegram.sent[sent:] if hasattr(x, "photo")]
    assert len(files) == 2 and all(x.protect_content and x.chat_id == admin.telegram_id for x in files)
    await site.post(admin, "admin/approve", id=one.id)
    await site.post(admin, "admin/reject", 400, id=two.id, text=" ")
    await site.post(admin, "admin/reject", id=two.id, text="Blurry ID")
    states = [(await s.get(Tutor, x.id, populate_existing=True)).status for x in (one, two)]
    assert states == ["approved", "rejected"]


async def test_bad_requests_change_nothing(site, s, w):
    parent = await w.parent()
    await s.commit()
    header = {"Authorization": "tma " + signed(parent.telegram_id)}
    for body in (b"", b"[]", b"{", b"\xff", b"null"):
        assert (await site.client.post("/api/child", data=body, headers=header)).status == 400
    assert (await site.client.post("/api/child", data=b"x" * 70000, headers=header)).status == 413
    await site.get(parent, "nothing", 404)
    await site.post(parent, "child", 400, name="x" * 41, grade=1)
    await site.post(parent, "child", 400, name="Sara", grade=99)
    await site.post(parent, "chat", 400, action="ad:paid:1")


async def test_new_person_is_sent_to_the_chat(site, s):
    me = await site.get(777, "me")
    assert me["role"] is None and me["brand"] == "Bot" and not [k for k in me["texts"] if k.startswith("staff.")]
    await site.post(777, "settings", language="om", calendar="ethiopian")
    await site.post(777, "chat", action="reg:parent")
    user = await s.scalar(select(User).where(User.telegram_id == 777))
    assert (user.role, user.language) == (None, "om")
    assert (await s.scalar(select(Outbox).where(Outbox.user_id == user.id))).buttons == [[["btn.find_tutor", "reg:parent"]]]


async def test_photo_of_a_tutor(site, s, w, monkeypatch):
    parent, shown, hidden = await w.parent(), await w.tutor(), await w.tutor(approve=False)
    await s.commit()

    async def download(self, file):
        return BytesIO(b"jpeg")

    monkeypatch.setattr(Bot, "download", download)
    answer = await site.client.get("/api/photo", params={"tutor": shown.id}, headers={"Authorization": "tma " + signed(parent.telegram_id)})
    assert await answer.read() == b"jpeg" and "private" in answer.headers["Cache-Control"]
    await site.get(parent, "photo", 400, tutor=hidden.id)


def test_addresses(monkeypatch):
    make = config.Config
    assert make(database_url="postgres://u:p@h/d").database_url == "postgresql+asyncpg://u:p@h/d"
    assert make(web_url="https://x.example/").app_url == "https://x.example/app"
    assert make(web_url="http://x.example").app_url == ""


async def test_offer_and_invoice_survive_the_page_and_the_chat(site, s, w):
    """The dashboard and the chat act on the same records, so the second answer is refused."""
    await w.price()
    parent, tutor = await w.parent(), await w.tutor()
    await w.accepted(parent, tutor)
    offer = await s.scalar(select(Offer))
    await s.commit()
    await site.post(tutor, "offer", 400, id=offer.id, accept=False)
    assert not (await s.scalars(select(Invoice))).all() and not (await s.scalars(select(Lesson))).all()
    assert timedelta(0) < offer.expires_at - clock.now()
