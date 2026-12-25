"""The admin dashboard: money, tutor approval, partners and set-up."""

from datetime import timedelta

import segno
from aiogram.types import BufferedInputFile
from sqlalchemy import distinct, func, select

from app import clock, i18n
from app.formats import parse_money
from app.models import (
    Area,
    Assignment,
    Grade,
    Invoice,
    InvoiceStatus,
    Partner,
    Role,
    Subject,
    Topic,
    Tutor,
    TutorDocument,
    TutorStatus,
    TutorSubject,
    User,
)
from app.services import billing, catalog, growth, people, progress
from app.services.core import DEFAULTS, LIMITS, AppError, audit, set_setting, setting
from app.web.api import Web, get, post
from app.web.staff import tutor_row

A = Role.ADMIN


@get("admin", A)
async def dashboard(c: Web) -> dict:
    async def count(query):
        return await c.s.scalar(query)

    start, end = progress.month_bounds(clock.today())
    unpaid = await c.s.scalars(select(Invoice).where(Invoice.status == InvoiceStatus.UNPAID).order_by(Invoice.due_date, Invoice.id).limit(200))
    pending = await c.s.scalars(select(Tutor).where(Tutor.status == TutorStatus.PENDING).order_by(Tutor.submitted_at).limit(100))
    paid = (await c.s.execute(select(func.count(distinct(Invoice.parent_id)), func.coalesce(func.sum(Invoice.total), 0)).where(
        Invoice.status == InvoiceStatus.PAID, Invoice.paid_at >= start, Invoice.paid_at < end))).one()
    return {
        "children": await count(select(func.count(distinct(Assignment.child_id))).where(Assignment.status == "active")),
        "tutors": await count(select(func.count()).where(Tutor.status == TutorStatus.APPROVED)),
        "families_paid": paid[0], "money_paid": c.r(i18n.money(paid[1])),
        "invoices": [await invoice(c, x) for x in unpaid.all()], "pending": [await application(c, x) for x in pending.all()],
        "funnel": await growth.funnel(c.s, c.user), "share_set": bool(await setting(c.s, "tutor_share_percent")),
    }


async def invoice(c: Web, x: Invoice) -> dict:
    parent = await c.s.get(User, x.parent_id)
    return {"id": x.id, "parent": parent.name, "phone": parent.phone, "parent_id": parent.id, "lessons": x.lessons,
            "total": c.r(i18n.money(x.total)), "due": c.r(i18n.short(x.due_date)), "days": (x.due_date - clock.today()).days}


async def application(c: Web, x: Tutor) -> dict:
    kinds = await c.s.scalars(select(TutorDocument.kind).where(TutorDocument.tutor_id == x.user_id))
    grades = await c.s.scalars(select(Grade.name_en).where(Grade.id.in_(await grade_ids(c, x.user_id))).order_by(Grade.position))
    return {**await tutor_row(c, x, {}), "bio": x.bio, "grades": ", ".join(grades), "documents": len(kinds.all()),
            "languages": ", ".join(c.t(f"lang.{y}") for y in x.languages), "sent": c.r(i18n.when(x.submitted_at))}


async def grade_ids(c: Web, tutor_id: int) -> list[int]:
    return list(await c.s.scalars(select(TutorSubject.grade_id).where(TutorSubject.tutor_id == tutor_id).distinct()))


@post("admin/paid", A)
async def paid(c: Web) -> None:
    await billing.mark_paid(c.s, c.user, c.number("id"))


@post("admin/credit", A)
async def credit(c: Web) -> None:
    amount = parse_money(c.text("amount"))
    if not amount:
        raise AppError("staff.error.amount")
    await billing.add_credit(c.s, c.user, c.number("parent"), amount, c.text("text"))


@post("admin/approve", A)
async def approve(c: Web) -> None:
    await people.review_tutor(c.s, c.user, c.number("id"), True)


@post("admin/reject", A)
async def reject(c: Web) -> None:
    await people.review_tutor(c.s, c.user, c.number("id"), False, c.text("text"))


@post("admin/suspend", A)
async def suspend(c: Web) -> None:
    await people.suspend_tutor(c.s, c.user, c.number("id"), c.text("text"))


@post("admin/documents", A)
async def documents(c: Web) -> None:
    """Sent to the admin's chat, where Telegram blocks saving and forwarding. The page never holds them."""
    x = await c.s.get(Tutor, c.number("id"))
    if not x:
        raise AppError("error.not_found")
    audit(c.s, c.user, "documents_viewed", f"tutor:{x.user_id}")
    name, chat = (await c.s.get(User, x.user_id)).name, c.user.telegram_id
    await c.bot.send_message(chat, c.t("staff.web.documents_of", name=name), parse_mode=None)
    for d in await c.s.scalars(select(TutorDocument).where(TutorDocument.tutor_id == x.user_id).order_by(TutorDocument.id)):
        send = c.bot.send_photo if d.file_type == "photo" else c.bot.send_document
        await send(chat, d.file_id, caption=d.kind, protect_content=True)
    if x.video:
        await c.bot.send_video(chat, x.video, protect_content=True)


@post("admin/lessons-file", A)
async def lessons_file(c: Web) -> None:
    this = clock.today().replace(day=1)
    for month in ((this - timedelta(days=1)).replace(day=1), this):
        await c.bot.send_document(c.user.telegram_id, BufferedInputFile(*await billing.lessons_csv(c.s, c.user, month)))


# Partners

async def start_link(c: Web, code: str) -> str:
    return f"https://t.me/{(await c.bot.me()).username}?start={code}"


@get("admin/partners", A)
async def partners(c: Web) -> dict:
    items = (await c.s.scalars(select(Partner).order_by(Partner.id.desc()).limit(100))).all()
    return {"funnel": await growth.funnel(c.s, c.user), "partners": [await partner(c, x) for x in items]}


async def partner(c: Web, x: Partner) -> dict:
    link = await start_link(c, x.code)
    return {"id": x.id, "name": x.name, "link": link, "qr": segno.make(link, error="m").svg_data_uri(scale=4, border=4),
            "funnel": await growth.funnel(c.s, c.user, x.id)}


@post("admin/partner", A)
async def add_partner(c: Web) -> None:
    await growth.create_partner(c.s, c.user, c.text("name", limit=80))


# Set-up

@get("admin/setup", A)
async def setup(c: Web) -> dict:
    grades = (await c.s.scalars(select(Grade).where(Grade.active).order_by(Grade.position))).all()
    subjects = (await c.s.scalars(select(Subject).order_by(Subject.id))).all()
    prices = {}
    for subject in subjects:
        for grade in grades:
            amount = await billing.current_price(c.s, grade.id, subject.id)
            if amount:
                prices[f"{grade.id}:{subject.id}"] = f"{amount / 100:.2f}".removesuffix(".00")

    def entries(items):
        return [{"id": x.id, "active": x.active, "names": [x.name_en, x.name_am, x.name_om]} for x in items]

    return {
        "grades": [{"id": x.id, "name": x.name_en} for x in grades], "prices": prices,
        "subject": entries(subjects), "area": entries(await c.s.scalars(select(Area).order_by(Area.id))),
        "topic": [{**e, "subject": x.subject_id, "grade": x.grade_id}
                  for x in await c.s.scalars(select(Topic).order_by(Topic.id)) for e in entries([x])],
        "rules": [{"key": k, "value": await setting(c.s, k), "limits": LIMITS.get(k)} for k in DEFAULTS],
        "team": [{"id": x.id, "name": x.name or f"ID {x.telegram_id}"}
                 for x in await c.s.scalars(select(User).where(User.role == Role.COORDINATOR).order_by(User.id))],
    }


@post("admin/prices", A)
async def prices(c: Web) -> None:
    """{subject, prices: {grade: birr}}. An empty box leaves the price as it is."""
    subject, rows = await c.s.get(Subject, c.number("subject")), c.data.get("prices")
    grades = {str(x) for x in await c.s.scalars(select(Grade.id))}
    if not subject or not isinstance(rows, dict) or not set(rows) <= grades:
        raise AppError("error.not_found")
    for grade, value in rows.items():
        if str(value).strip():
            amount = parse_money(str(value))
            if not amount or amount < 0:
                raise AppError("staff.error.amount")
            await billing.set_price(c.s, c.user, int(grade), subject.id, amount)


@post("admin/rule", A)
async def rule(c: Web) -> None:
    if c.data.get("key") not in DEFAULTS:
        raise AppError("error.not_found")
    await set_setting(c.s, c.user, c.data["key"], c.text("value"))


@post("admin/list", A)
async def add_entry(c: Web) -> None:
    names = [c.text(k, limit=80) for k in ("en", "am", "om")]
    await catalog.add(c.s, c.user, c.text("kind"), names, c.number("subject", required=False) or 0, c.number("grade", required=False) or 0)


@post("admin/toggle", A)
async def toggle(c: Web) -> None:
    await catalog.toggle(c.s, c.user, c.text("kind"), c.number("id"))


@post("admin/invite", A)
async def invite(c: Web) -> dict:
    return {"link": await start_link(c, await people.create_invite(c.s, c.user, c.text("role")))}


@post("admin/remove", A)
async def remove(c: Web) -> None:
    await people.remove_coordinator(c.s, c.user, c.number("id"))
