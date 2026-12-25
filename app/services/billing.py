"""Prices, monthly invoices, the sibling discount and credit."""

import calendar
import csv
import io
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import clock, i18n
from app.config import config
from app.models import (
    LIVE,
    STAFF,
    Assignment,
    AssignmentStatus,
    Child,
    Credit,
    Invoice,
    InvoiceStatus,
    Lesson,
    LessonStatus,
    Price,
    Request,
    RequestStatus,
    Role,
    Subject,
    User,
)
from app.services.core import AppError, audit, int_setting, notify, require, setting


async def current_price(s: AsyncSession, grade_id: int, subject_id: int) -> int | None:
    return await s.scalar(
        select(Price.amount).where(Price.grade_id == grade_id, Price.subject_id == subject_id)
        .order_by(Price.id.desc()).limit(1)
    )


async def set_price(s: AsyncSession, actor: User, grade_id: int, subject_id: int, amount: int) -> None:
    require(actor, Role.ADMIN)
    if amount <= 0:
        raise AppError("staff.error.amount")
    old = await current_price(s, grade_id, subject_id)
    if old != amount:
        s.add(Price(grade_id=grade_id, subject_id=subject_id, amount=amount))
        audit(s, actor, "price", f"grade:{grade_id}/subject:{subject_id}", old=old, new=amount)


def lesson_times(slots: list, start: date, end: date) -> list[tuple[datetime, datetime]]:
    """Every lesson of the weekly plan from start to end, both included, in UTC."""
    out, day = [], start
    while day <= end:
        midnight = datetime(day.year, day.month, day.day, tzinfo=config().tz)
        out += [((midnight + timedelta(minutes=a)).astimezone(UTC), (midnight + timedelta(minutes=b)).astimezone(UTC))
                for d, a, b in slots if d == day.weekday()]
        day += timedelta(days=1)
    return sorted(out)


def month_end(d: date) -> date:
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


async def gets_sibling_discount(s: AsyncSession, assignment: Assignment) -> bool:
    """True when another child of this parent has lessons and costs more per week.

    The child with the highest weekly price pays in full. On a tie, the child added first does.
    """
    weekly: dict[int, int] = {}
    live = await s.scalars(select(Assignment).where(
        Assignment.parent_id == assignment.parent_id, Assignment.status.in_(LIVE)))
    for a in live.all():
        price = await current_price(s, a.grade_id, a.subject_id) or 0
        weekly[a.child_id] = weekly.get(a.child_id, 0) + price * len(a.slots)
    full_price_child = min(weekly, key=lambda c: (-weekly[c], c))
    return assignment.child_id != full_price_child


async def credit_balance(s: AsyncSession, parent_id: int) -> int:
    return await s.scalar(select(func.coalesce(func.sum(Credit.amount), 0)).where(Credit.parent_id == parent_id))


async def create_invoice(s: AsyncSession, assignment: Assignment, start: date) -> Invoice:
    """Invoice the calendar month that holds the first lesson on or after `start`."""
    # One invoice at a time per parent, so credit is never spent twice.
    await s.get(User, assignment.parent_id, with_for_update=True)
    end = month_end(start)
    times = lesson_times(assignment.slots, start, end)
    if not times:
        start = end + timedelta(days=1)
        end = month_end(start)
        times = lesson_times(assignment.slots, start, end)
    price = await current_price(s, assignment.grade_id, assignment.subject_id)
    gross = price * len(times)
    percent = await int_setting(s, "sibling_discount_percent")
    discount = gross * percent // 100 if await gets_sibling_discount(s, assignment) else 0
    net = gross - discount
    credit = min(net, max(0, await credit_balance(s, assignment.parent_id)))
    first_day = times[0][0].astimezone(config().tz).date()
    invoice = Invoice(
        parent_id=assignment.parent_id, assignment_id=assignment.id, period_start=start, period_end=end,
        due_date=max(clock.today(), first_day - timedelta(days=1)), lessons=len(times), unit_price=price,
        discount=discount, credit=credit, total=net - credit, status=InvoiceStatus.UNPAID,
    )
    s.add(invoice)
    await s.flush()
    if credit:
        s.add(Credit(parent_id=assignment.parent_id, amount=-credit, reason="used", invoice_id=invoice.id))
    n = len(times)
    for i, (a, b) in enumerate(times):
        # Split the net amount so that the lessons add up to it exactly.
        value = net * (i + 1) // n - net * i // n
        s.add(Lesson(assignment_id=assignment.id, invoice_id=invoice.id, tutor_id=assignment.tutor_id,
                     parent_id=assignment.parent_id, starts_at=a, ends_at=b, value=value, status=LessonStatus.HELD))
    await s.flush()
    audit(s, None, "invoice_created", f"invoice:{invoice.id}", total=invoice.total)
    if invoice.total == 0:
        await _settle(s, invoice)
    else:
        notify(s, invoice.parent_id, "parent.invoice", **await invoice_text(s, invoice))
    return invoice


async def invoice_text(s: AsyncSession, invoice: Invoice) -> dict:
    a = await s.get(Assignment, invoice.assignment_id)
    lines = [i18n.word("invoice.lessons", count=invoice.lessons, price=i18n.money(invoice.unit_price))]
    if invoice.discount:
        lines.append(i18n.word("invoice.discount", amount=i18n.money(invoice.discount)))
    if invoice.credit:
        lines.append(i18n.word("invoice.credit", amount=i18n.money(invoice.credit)))
    return {
        "number": invoice.id, "child": (await s.get(Child, a.child_id)).name,
        "subject": i18n.names((await s.get(Subject, a.subject_id)).names),
        "start": i18n.date(invoice.period_start), "end": i18n.date(invoice.period_end),
        "lines": i18n.join(lines, "\n"), "total": i18n.money(invoice.total), "due": i18n.date(invoice.due_date),
        "how": await setting(s, "payment_instructions") or i18n.word("invoice.how_default"),
    }


async def mark_paid(s: AsyncSession, actor: User, invoice_id: int) -> Invoice:
    require(actor, Role.ADMIN)
    invoice = await s.get(Invoice, invoice_id)
    if not invoice:
        raise AppError("error.not_found")
    await _lock_request(s, invoice.assignment_id)
    await s.refresh(invoice)
    if invoice.status != InvoiceStatus.UNPAID:
        raise AppError("error.already_done")
    audit(s, actor, "invoice_paid", f"invoice:{invoice.id}", total=invoice.total)
    await _settle(s, invoice)
    return invoice


async def _lock_request(s: AsyncSession, assignment_id: int) -> None:
    """Same lock as cancelling or ending, so a payment and a cancellation cannot overlap."""
    assignment = await s.get(Assignment, assignment_id)
    await s.get(Request, assignment.request_id, with_for_update=True, populate_existing=True)
    await s.refresh(assignment)


async def _settle(s: AsyncSession, invoice: Invoice) -> None:
    from app.services.requests import describe

    invoice.status, invoice.paid_at = InvoiceStatus.PAID, clock.now()
    assignment = await s.get(Assignment, invoice.assignment_id)
    lost = 0
    for lesson in await s.scalars(select(Lesson).where(Lesson.invoice_id == invoice.id, Lesson.status == LessonStatus.HELD)):
        if lesson.starts_at <= clock.now():  # passed while the invoice was unpaid
            lost += give_back(s, lesson, "unpaid_time")
        else:
            lesson.status = LessonStatus.SCHEDULED
    info = await describe(s, assignment)
    notify(s, invoice.parent_id, "parent.paid", number=invoice.id)
    if lost:
        notify(s, invoice.parent_id, "parent.credit_added", amount=i18n.money(lost))
    if assignment.status == AssignmentStatus.AWAITING_PAYMENT:
        assignment.status = AssignmentStatus.ACTIVE
        (await s.get(Request, assignment.request_id)).status = RequestStatus.ACTIVE
        notify(s, assignment.tutor_id, "tutor.lessons_start", [[["btn.my_students", "tu:students"]]], **info)
        notify(s, assignment.parent_id, "parent.lessons_start", **info)
    else:
        notify(s, assignment.tutor_id, "tutor.month_paid", start=i18n.date(invoice.period_start), **info)


def give_back(s: AsyncSession, lesson: Lesson, reason: str) -> int:
    """Turn a paid lesson that will not count into credit for the parent."""
    lesson.status = LessonStatus.CREDITED
    if lesson.value:
        s.add(Credit(parent_id=lesson.parent_id, amount=lesson.value, reason=reason,
                     lesson_id=lesson.id, invoice_id=lesson.invoice_id))
    return lesson.value


async def add_credit(s: AsyncSession, actor: User, parent_id: int, amount: int, reason: str) -> None:
    require(actor, Role.ADMIN)
    parent = await s.get(User, parent_id, with_for_update=True)
    if not parent or parent.role != Role.PARENT:
        raise AppError("error.not_found")
    if amount == 0 or await credit_balance(s, parent_id) + amount < 0:
        raise AppError("staff.error.amount")
    s.add(Credit(parent_id=parent_id, amount=amount, reason=reason))
    audit(s, actor, "credit", f"user:{parent_id}", amount=amount, reason=reason)
    if amount > 0:
        notify(s, parent_id, "parent.credit_added", amount=i18n.money(amount))


async def close_assignment(s: AsyncSession, assignment: Assignment) -> int:
    """Stop future lessons. Returns the credit given for lessons already paid for."""
    credit = 0
    lessons = await s.scalars(
        select(Lesson).where(Lesson.assignment_id == assignment.id, Lesson.status.in_([LessonStatus.HELD, LessonStatus.SCHEDULED]))
        .with_for_update())
    for lesson in lessons.all():
        if lesson.status == LessonStatus.HELD:
            lesson.status = LessonStatus.CANCELLED
        elif lesson.starts_at > clock.now():
            credit += give_back(s, lesson, "assignment_ended")
    unpaid = await s.scalars(select(Invoice).where(
        Invoice.assignment_id == assignment.id, Invoice.status == InvoiceStatus.UNPAID).with_for_update())
    for invoice in unpaid.all():
        invoice.status = InvoiceStatus.VOID
        if invoice.credit:
            s.add(Credit(parent_id=invoice.parent_id, amount=invoice.credit, reason="invoice_void", invoice_id=invoice.id))
    assignment.status, assignment.ended_at = AssignmentStatus.ENDED, clock.now()
    return credit


async def renew(s: AsyncSession, assignment_id: int) -> None:
    """Send next month's invoice shortly before the current month ends."""
    await _lock_request(s, assignment_id)
    a = await s.get(Assignment, assignment_id)
    if a.status != AssignmentStatus.ACTIVE:
        return
    last = await s.scalar(select(Invoice).where(Invoice.assignment_id == a.id, Invoice.status != InvoiceStatus.VOID)
                          .order_by(Invoice.period_end.desc()).limit(1))
    lead = timedelta(days=await int_setting(s, "invoice_lead_days"))
    if last.status == InvoiceStatus.PAID and last.period_end - lead <= clock.today():
        await create_invoice(s, a, max(last.period_end, clock.today()) + timedelta(days=1))


async def remind_unpaid(s: AsyncSession, invoice_id: int) -> None:
    invoice = await s.get(Invoice, invoice_id, with_for_update=True, populate_existing=True)
    if invoice.status == InvoiceStatus.UNPAID and not invoice.reminded and invoice.due_date <= clock.today():
        invoice.reminded = True
        notify(s, invoice.parent_id, "parent.invoice_due", **await invoice_text(s, invoice))


async def lessons_csv(s: AsyncSession, actor: User, month: date) -> tuple[bytes, str]:
    """The export as a file that opens in a spreadsheet, and its name."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["tutor_id", "tutor", "subject", "lesson_id", "start", "parent_paid_birr", "confirmed_by"])
    for row in await lessons_export(s, actor, month):
        # Names come from users; a leading symbol could run as a formula in a spreadsheet.
        writer.writerow([f"'{x}" if isinstance(x, str) and x[:1] in "=+-@" else x for x in row])
    return out.getvalue().encode("utf-8-sig"), f"lessons-{month:%Y-%m}.csv"


async def lessons_export(s: AsyncSession, actor: User, month: date) -> list[list]:
    """Confirmed lessons of a month, for working out tutor pay by hand until phase 4."""
    require(actor, *STAFF)
    tz = config().tz
    start = datetime(month.year, month.month, 1, tzinfo=tz)
    end = datetime.combine(month_end(month) + timedelta(days=1), datetime.min.time(), tz)
    rows = await s.execute(
        select(User.id, User.name, Subject.name_en, Lesson.id, Lesson.starts_at, Lesson.value, Lesson.confirmed_by)
        .join(User, User.id == Lesson.tutor_id).join(Assignment, Assignment.id == Lesson.assignment_id)
        .join(Subject, Subject.id == Assignment.subject_id)
        .where(Lesson.status == LessonStatus.CONFIRMED, Lesson.starts_at >= start, Lesson.starts_at < end)
        .order_by(User.name, Lesson.starts_at))
    return [[r[0], r[1], r[2], r[3], r[4].astimezone(tz).strftime("%Y-%m-%d %H:%M"), f"{r[5] / 100:.2f}", r[6]] for r in rows]
