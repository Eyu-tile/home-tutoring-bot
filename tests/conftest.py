import asyncio
import os
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text

os.environ.update(
    DATABASE_URL=os.environ.get("TEST_DATABASE_URL", "postgresql+asyncpg://tutoring:tutoring@localhost:5432/tutoring_test"),
    BOT_TOKEN="1:test", ADMIN_IDS="1", TIMEZONE="Africa/Addis_Ababa",
)

from app import clock  # noqa: E402
from app.db import make_engine, make_sessionmaker  # noqa: E402
from app.models import Area, Base, Grade, Subject  # noqa: E402
from app.services import billing, people, requests  # noqa: E402

SLOTS = [[0, 900, 960], [2, 900, 960]]  # Monday and Wednesday, 15:00 to 16:00
ALL_WEEK = [[d, 420, 1200] for d in range(7)]


def worker_url() -> str:
    """Each parallel test worker (pytest -n) uses its own database."""
    return os.environ["DATABASE_URL"] + os.environ.get("PYTEST_XDIST_WORKER", "").replace("gw", "_")


@pytest.fixture(scope="session", autouse=True)
def database():
    async def create():
        engine = make_engine()
        name = make_engine(worker_url()).url.database
        async with engine.execution_options(isolation_level="AUTOCOMMIT").connect() as c:
            if not await c.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}):
                await c.execute(text(f'CREATE DATABASE "{name}"'))
        await engine.dispose()

    asyncio.run(create())


@pytest.fixture
async def sm():
    engine = make_engine(worker_url())
    assert "test" in engine.url.database, "tests erase their database"
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(Base.metadata.create_all)
    maker = make_sessionmaker(engine)
    async with maker.begin() as s:
        s.add_all([Grade(name_en=f"Grade {n}", name_am=f"{n}ኛ ክፍል", name_om=f"Kutaa {n}", position=n) for n in range(1, 9)])
        s.add_all([Subject(name_en="Mathematics", name_am="ሒሳብ", name_om="Herrega"),
                   Subject(name_en="English", name_am="እንግሊዝኛ", name_om="Afaan Ingiliffaa")])
        s.add_all([Area(name_en="Bole", name_am="ቦሌ", name_om="Boolee"), Area(name_en="Piassa", name_am="ፒያሳ", name_om="Piyaasaa")])
    yield maker
    await engine.dispose()


@pytest.fixture
def time(monkeypatch):
    """Friday 1 January 2027, 09:00 in Addis Ababa. Move it with time.go(days=1)."""

    class Time:
        value = datetime(2027, 1, 1, 6, tzinfo=UTC)

        def go(self, **kw):
            self.value += timedelta(**kw)

        def at(self, value):
            self.value = value

    t = Time()
    monkeypatch.setattr(clock, "now", lambda: t.value)
    return t


class World:
    """Shortcuts for building a situation in a test."""

    def __init__(self, s):
        self.s, self.n = s, 100

    async def user(self, telegram_id=None, start=""):
        self.n += 1
        user = await people.open_user(self.s, telegram_id or self.n, start)
        user.language = "en"
        return user

    async def admin(self):
        return await self.user(1)

    async def parent(self, address="House 5"):
        user = await self.user()
        await people.register_parent(self.s, user, "Hana Tesfaye", "0911234567", 1)
        await self.s.flush()
        if address:
            await people.set_address(self.s, user, address)
        return user

    async def tutor(self, approve=True, **kw):
        user = await self.user()
        await people.register_tutor(self.s, user, **{
            "name": "Dawit Bekele", "phone": "0922345678", "subjects": [1, 2], "grades": [1, 2, 3, 4, 5], "languages": ["am", "en"],
            "areas": [1], "slots": ALL_WEEK, "bio": "Teacher", "photo": "photo",
            "documents": [{"kind": k, "file_id": k, "file_type": "photo"} for k in ("id", "certificate")], **kw})
        if approve:
            await people.review_tutor(self.s, await self.admin(), user.id, True)
        return user

    async def price(self, grade=5, subject=1, birr=300):
        await billing.set_price(self.s, await self.admin(), grade, subject, birr * 100)

    async def request(self, parent, grade=5, slots=SLOTS, subject=1, child=None, name="Sara"):
        child = child or await people.add_child(self.s, parent, name, grade)
        return await requests.create_request(self.s, parent, child_id=child.id, subject_id=subject, language="am",
                                             slots=slots, start_date=clock.today() + timedelta(days=1))

    async def accepted(self, parent, tutor, **kw):
        request = await self.request(parent, **kw)
        offer = await requests.send_offer(self.s, await self.admin(), request.id, tutor.id)
        await requests.answer_offer(self.s, tutor, offer.id, True)
        return request

    async def confirmed(self, parent, tutor, **kw):
        request = await self.accepted(parent, tutor, **kw)
        return await requests.confirm_tutor(self.s, parent, request.id)

    async def invoice(self, assignment):
        from app.models import Invoice

        return await self.s.scalar(select(Invoice).where(Invoice.assignment_id == assignment.id).order_by(Invoice.id.desc()).limit(1))

    async def running(self, parent, tutor, **kw):
        assignment = await self.confirmed(parent, tutor, **kw)
        await billing.mark_paid(self.s, await self.admin(), (await self.invoice(assignment)).id)
        return assignment

    async def lessons(self, assignment):
        from app.models import Lesson

        return (await self.s.scalars(select(Lesson).where(Lesson.assignment_id == assignment.id).order_by(Lesson.starts_at))).all()


@pytest.fixture
async def s(sm, time):
    async with sm() as session:
        yield session


@pytest.fixture
def w(s):
    return World(s)

