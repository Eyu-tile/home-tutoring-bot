"""Tutor approval, money, lists, partners and staff. English only for now."""

import csv
import io
import re
from datetime import timedelta

import segno
from aiogram.types import BufferedInputFile
from sqlalchemy import select

from app import clock, i18n
from app.bot.coordinator import MENU
from app.bot.ctx import Ctx, action, grid, step
from app.bot.info import price_table, profile_text
from app.bot.parent import named_choices
from app.formats import parse_money
from app.models import (
    Area,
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
    User,
)
from app.services import billing, growth, people
from app.services.core import DEFAULTS, AppError, audit, set_setting, setting

A = Role.ADMIN


async def done(c: Ctx, text: str = "", back: tuple[str, str] = MENU) -> None:
    await c.finish()
    await c.say(text or c.t("staff.done"), [[c.btn(*x) for x in dict.fromkeys((back, MENU))]])


# Tutors

@action("ad:tutors", A)
async def tutors(c: Ctx) -> None:
    rows = []
    for tutor in await c.s.scalars(select(Tutor).where(Tutor.status != TutorStatus.REJECTED).order_by(Tutor.submitted_at.desc()).limit(80)):
        icon = {"pending": "🕓", "approved": "✅", "suspended": "⛔"}[tutor.status]
        rows.append((tutor.status != "pending", [(f"{icon} {(await c.s.get(User, tutor.user_id)).name}", f"ad:tutor:{tutor.user_id}")]))
    await c.say(c.t("staff.tutors"), [*[r for _, r in sorted(rows, key=lambda x: x[0])], [c.btn(*MENU)]])


@action("ad:tutor", A)
async def tutor(c: Ctx, tutor_id: int) -> None:
    x = await c.s.get(Tutor, tutor_id)
    if not x:
        raise AppError("error.not_found")
    user = await c.s.get(User, tutor_id)
    rows = [[c.btn("staff.btn.documents", f"ad:docs:{tutor_id}")]]
    if x.status in (TutorStatus.PENDING, TutorStatus.SUSPENDED):
        rows.append([c.btn("staff.btn.approve", f"ad:ok:{tutor_id}")])
    if x.status == TutorStatus.PENDING:
        rows.append([c.btn("staff.btn.reject", f"ad:no:{tutor_id}")])
    if x.status == TutorStatus.APPROVED:
        rows.append([c.btn("staff.btn.suspend", f"ad:stop:{tutor_id}")])
    head = c.t("staff.tutor", name=user.name, phone=user.phone, status=x.status, reason=x.reason or "–", slots=i18n.slots(x.slots))
    await c.say(f"{head}\n\n{await profile_text(c, x)}", [*rows, [c.btn(*MENU)]])


@action("ad:docs", A)
async def documents(c: Ctx, tutor_id: int) -> None:
    x = await c.s.get(Tutor, tutor_id)
    if not x:
        raise AppError("error.not_found")
    audit(c.s, c.user, "documents_viewed", f"tutor:{tutor_id}")
    # Protected: Telegram blocks saving and forwarding of these.
    await c.bot.send_photo(c.chat_id, x.photo, caption="Profile photo", protect_content=True)
    for d in await c.s.scalars(select(TutorDocument).where(TutorDocument.tutor_id == tutor_id).order_by(TutorDocument.id)):
        send = c.bot.send_photo if d.file_type == "photo" else c.bot.send_document
        await send(c.chat_id, d.file_id, caption=d.kind, protect_content=True)
    if x.video:
        await c.bot.send_video(c.chat_id, x.video, protect_content=True)
    await c.say(c.t("staff.documents_end"), [[c.btn("staff.btn.back", f"ad:tutor:{tutor_id}")]])


@action("ad:ok", A)
async def approve(c: Ctx, tutor_id: int) -> None:
    await people.review_tutor(c.s, c.user, tutor_id, True)
    await c.drop_buttons()
    await done(c)


@action("ad:no", A)
async def reject(c: Ctx, tutor_id: int) -> None:
    await c.put(tutor=tutor_id)
    await c.ask("staff.reject", c.t("staff.ask.reject_reason"))


@step("staff.reject", "text")
async def reject_reason(c: Ctx, text: str) -> None:
    await people.review_tutor(c.s, c.user, (await c.data())["tutor"], False, text)
    await done(c)


@action("ad:stop", A)
async def suspend(c: Ctx, tutor_id: int) -> None:
    await c.put(tutor=tutor_id)
    await c.ask("staff.suspend", c.t("staff.ask.suspend_reason"))


@step("staff.suspend", "text")
async def suspend_reason(c: Ctx, text: str) -> None:
    await people.suspend_tutor(c.s, c.user, (await c.data())["tutor"], text)
    await done(c)


# Invoices and credit

@action("ad:inv", A)
async def invoices(c: Ctx) -> None:
    rows = []
    for x in await c.s.scalars(select(Invoice).where(Invoice.status == InvoiceStatus.UNPAID).order_by(Invoice.due_date).limit(50)):
        late = "⏰ " if x.due_date < clock.today() else ""
        name = (await c.s.get(User, x.parent_id)).name
        rows.append([(f"{late}#{x.id} {name} · {c.r(i18n.money(x.total))}", f"ad:bill:{x.id}")])
    await c.say(c.t("staff.unpaid"), [*rows, [c.btn(*MENU)]])


@action("ad:bill", A)
async def invoice(c: Ctx, invoice_id: int) -> None:
    x = await c.s.get(Invoice, invoice_id)
    if not x:
        raise AppError("error.not_found")
    user = await c.s.get(User, x.parent_id)
    text = c.t("staff.invoice", parent=user.name, phone=user.phone, status=x.status, **await billing.invoice_text(c.s, x))
    rows = [[c.btn("staff.btn.mark_paid", f"ad:paid:{x.id}")]] if x.status == InvoiceStatus.UNPAID else []
    await c.say(text, [*rows, [c.btn("staff.btn.add_credit", f"ad:credit:{user.id}")], [c.btn("staff.btn.back", "ad:inv"), c.btn(*MENU)]])


@action("ad:paid", A)
async def paid(c: Ctx, invoice_id: int) -> None:
    x = await c.s.get(Invoice, invoice_id)
    if not x:
        raise AppError("error.not_found")
    await c.put(invoice=invoice_id)
    await c.ask("staff.paid", c.t("staff.ask.paid", number=x.id, total=i18n.money(x.total)), [[(c.t("staff.btn.yes_paid"), "yes")]])


@step("staff.paid", "choice")
async def paid_confirmed(c: Ctx, _: str) -> None:
    await billing.mark_paid(c.s, c.user, (await c.data())["invoice"])
    await done(c, back=("staff.btn.back", "ad:inv"))


@action("ad:credit", A)
async def credit(c: Ctx, parent_id: int) -> None:
    await c.put(parent=parent_id)
    balance = await billing.credit_balance(c.s, parent_id)
    await c.ask("staff.credit", c.t("staff.ask.credit", balance=i18n.money(balance)))


@step("staff.credit", "text")
async def credit_amount(c: Ctx, text: str) -> None:
    amount, _, reason = text.partition(" ")
    value = parse_money(amount)
    if value is None or not reason.strip():
        raise AppError("staff.error.amount")
    await billing.add_credit(c.s, c.user, (await c.data())["parent"], value, reason.strip())
    await done(c)


@action("ad:csv", A)
async def lessons_file(c: Ctx) -> None:
    this = clock.today().replace(day=1)
    for month in ((this - timedelta(days=1)).replace(day=1), this):
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(["tutor_id", "tutor", "subject", "lesson_id", "start", "parent_paid_birr", "confirmed_by"])
        for row in await billing.lessons_export(c.s, c.user, month):
            # Names come from users; a leading symbol could run as a formula in a spreadsheet.
            writer.writerow([f"'{x}" if isinstance(x, str) and x[:1] in "=+-@" else x for x in row])
        file = BufferedInputFile(out.getvalue().encode("utf-8-sig"), f"lessons-{month:%Y-%m}.csv")
        await c.bot.send_document(c.chat_id, file, caption=f"Confirmed lessons, {month:%Y-%m}")


# Prices

@action("ad:prices", A)
async def prices(c: Ctx) -> None:
    await c.say("\n".join(await price_table(c)) or c.t("prices.none"))
    await c.ask("staff.price_subject", c.t("staff.ask.price_subject"), grid(await named_choices(c, Subject, Subject.id)))


@step("staff.price_subject", "choice")
async def price_subject(c: Ctx, value: str) -> None:
    await c.put(subject=int(value))
    await c.ask("staff.price", c.t("staff.ask.price"))


@step("staff.price", "text")
async def price(c: Ctx, text: str) -> None:
    """Lines such as "1-4: 300" or "5: 350"."""
    grades = {x.position: x.id for x in await c.s.scalars(select(Grade).where(Grade.active))}
    subject = (await c.data())["subject"]
    for line in text.splitlines():
        found = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+))?\s*:\s*([\d.,]+)\s*", line)
        amount = parse_money(found[3]) if found else None
        positions = range(int(found[1]), int(found[2] or found[1]) + 1) if found else []
        if not amount or not positions or not set(positions) <= set(grades):
            raise AppError("staff.error.price_line", line=line)
        for position in positions:
            await billing.set_price(c.s, c.user, grades[position], subject, amount)
    await done(c, back=("staff.btn.prices", "ad:prices"))


# Areas, subjects and topics

LISTS = {"area": Area, "subject": Subject, "topic": Topic}


@action("ad:lists", A)
async def lists(c: Ctx) -> None:
    await c.say(c.t("staff.lists"), [[c.btn(f"staff.btn.{x}", f"ad:list:{x}")] for x in LISTS] + [[c.btn("staff.btn.questions", "ad:quiz")], [c.btn(*MENU)]])


@action("ad:list", A)
async def one_list(c: Ctx, kind: str) -> None:
    if kind == "topic":
        return await c.ask("staff.topic_subject", c.t("staff.ask.price_subject"), grid(await named_choices(c, Subject, Subject.id)))
    if kind not in LISTS:
        raise AppError("error.not_found")
    return await show_list(c, kind)


@step("staff.topic_subject", "choice")
async def topic_subject(c: Ctx, value: str) -> None:
    await c.put(subject=int(value))
    await c.ask("staff.topic_grade", c.t("ask.grade"), grid(await named_choices(c, Grade, Grade.position), 3))


@step("staff.topic_grade", "choice")
async def topic_grade(c: Ctx, value: str) -> None:
    d = await c.data()
    await show_list(c, "topic", d["subject"], int(value))


async def show_list(c: Ctx, kind: str, subject: int = 0, grade: int = 0) -> None:
    table = LISTS[kind]
    query = select(table).order_by(table.id).limit(80)
    if kind == "topic":
        query = query.where(Topic.subject_id == subject, Topic.grade_id == grade)
    await c.put(kind=kind, subject=subject, grade=grade)
    rows = [(("" if x.active else "🚫 ") + c.r(i18n.names(x.names)), x.id) for x in await c.s.scalars(query)]
    await c.ask("staff.list", c.t("staff.ask.list_item"), grid(rows))


@step("staff.list", "choice")
async def list_toggle(c: Ctx, value: str) -> None:
    """Hide or show an entry. Nothing is deleted, because old records point at it."""
    d = await c.data()
    item = await c.s.get(LISTS[d["kind"]], int(value))
    item.active = not item.active
    audit(c.s, c.user, "list_toggle", f"{d['kind']}:{item.id}", active=item.active)
    await show_list(c, d["kind"], d["subject"], d["grade"])


@step("staff.list", "text")
async def list_add(c: Ctx, text: str) -> None:
    d = await c.data()
    for line in text.splitlines():
        parts = [x.strip() for x in line.split("|")]
        if len(parts) != 3 or not all(parts):
            raise AppError("staff.error.names", line=line)
        extra = {"subject_id": d["subject"], "grade_id": d["grade"]} if d["kind"] == "topic" else {}
        c.s.add(LISTS[d["kind"]](name_en=parts[0], name_am=parts[1], name_om=parts[2], active=True, **extra))
        audit(c.s, c.user, "list_add", d["kind"], name=parts[0])
    await c.s.flush()
    await show_list(c, d["kind"], d["subject"], d["grade"])


@action("ad:quiz", A)
async def quiz(c: Ctx) -> None:
    await c.ask("staff.quiz", c.t("staff.ask.questions", count=growth.CHECK_LENGTH))


@step("staff.quiz", "file")
async def quiz_file(c: Ctx, value: dict) -> None:
    if value["size"] > 2 * 1024 * 1024:
        raise AppError("error.file_size")
    raw = (await c.bot.download(value["file_id"])).read()
    count = await growth.import_questions(c.s, c.user, raw)
    await done(c, c.t("staff.questions_added", count=count))


# Rules

@action("ad:rules", A)
async def rules(c: Ctx) -> None:
    rows = [[(f"{c.t('staff.rule.' + k)}: {(await setting(c.s, k))[:20] or '–'}", k)] for k in DEFAULTS]
    await c.ask("staff.rule", c.t("staff.rules"), rows)


@step("staff.rule", "choice")
async def rule(c: Ctx, key: str) -> None:
    if key not in DEFAULTS:
        raise AppError("error.not_found")
    await c.put(rule=key)
    await c.ask("staff.rule_value", c.t("staff.ask.rule", name=i18n.word(f"staff.rule.{key}"), value=await setting(c.s, key) or "–"))


@step("staff.rule_value", "text")
async def rule_value(c: Ctx, text: str) -> None:
    await set_setting(c.s, c.user, (await c.data())["rule"], text)
    await done(c, back=("staff.btn.rules", "ad:rules"))


# Partners and results

async def link(c: Ctx, code: str) -> str:
    return f"https://t.me/{(await c.bot.me()).username}?start={code}"


@action("ad:partners", A)
async def partners(c: Ctx) -> None:
    items = await c.s.scalars(select(Partner).order_by(Partner.id.desc()).limit(50))
    rows = [[(x.name, f"ad:partner:{x.id}")] for x in items]
    await c.say(c.t("staff.partners", **await growth.funnel(c.s, c.user)), [[c.btn("staff.btn.add_partner", "ad:addpart")], *rows, [c.btn(*MENU)]])


@action("ad:addpart", A)
async def add_partner(c: Ctx) -> None:
    await c.ask("staff.partner", c.t("staff.ask.partner"))


@step("staff.partner", "text")
async def partner_name(c: Ctx, text: str) -> None:
    new = await growth.create_partner(c.s, c.user, text[:80])
    await c.finish()
    await partner(c, new.id)


@action("ad:partner", A)
async def partner(c: Ctx, partner_id: int) -> None:
    x = await c.s.get(Partner, partner_id)
    if not x:
        raise AppError("error.not_found")
    url = await link(c, x.code)
    out = io.BytesIO()
    segno.make(url, error="m").save(out, kind="png", scale=12, border=4)
    await c.bot.send_photo(c.chat_id, BufferedInputFile(out.getvalue(), f"{x.code}.png"))
    await c.say(c.t("staff.partner", name=x.name, link=url, **await growth.funnel(c.s, c.user, x.id)), [[c.btn("staff.btn.partners", "ad:partners"), c.btn(*MENU)]])


# Staff

@action("ad:staff", A)
async def staff(c: Ctx) -> None:
    people_ = (await c.s.scalars(select(User).where(User.role == Role.COORDINATOR))).all()
    rows = [[c.btn("staff.btn.remove", f"ad:fire:{x.id}", name=x.name or f"ID {x.telegram_id}")] for x in people_]
    await c.say(c.t("staff.staff", count=len(people_)),
                [[c.btn("staff.btn.invite_coordinator", "ad:invite:coordinator")], [c.btn("staff.btn.invite_admin", "ad:invite:admin")], *rows, [c.btn(*MENU)]])


@action("ad:invite", A)
async def invite(c: Ctx, role: str) -> None:
    code = await people.create_invite(c.s, c.user, role)
    await c.say(c.t("staff.invite", role=role, link=await link(c, code)), [[c.btn("staff.btn.staff", "ad:staff"), c.btn(*MENU)]])


@action("ad:fire", A)
async def fire(c: Ctx, user_id: int) -> None:
    await people.remove_coordinator(c.s, c.user, user_id)
    await done(c, back=("staff.btn.staff", "ad:staff"))
