"""Everything a parent does."""

import re
from datetime import date, timedelta

from sqlalchemy import select

from app import clock, formats, i18n
from app.bot.ctx import Ctx, action, grid, step
from app.bot.info import profile_text
from app.formats import parse_money
from app.models import (
    LIVE,
    Area,
    Assignment,
    Child,
    Goal,
    Grade,
    Invoice,
    InvoiceStatus,
    Lesson,
    LessonStatus,
    ParentProfile,
    Request,
    RequestStatus,
    Role,
    Subject,
    Tutor,
    User,
)
from app.services import billing, lessons, people, progress, requests
from app.services.core import AppError, int_setting

P = Role.PARENT
CANCELLABLE = ("new", "in_review", "offered", "tutor_accepted", "parent_confirmed")


async def named_choices(c: Ctx, table, order) -> list[tuple[str, int]]:
    rows = (await c.s.scalars(select(table).where(table.active).order_by(order))).all()
    if not rows:
        raise AppError("error.nothing_to_choose")
    return [(c.r(i18n.names(x.names)), x.id) for x in rows]


def language_choices(c: Ctx) -> list:
    return [[(c.t(f"lang.{x}"), x)] for x in i18n.LANGUAGES]


# Registration

@action("reg:parent")
async def register(c: Ctx) -> None:
    if c.user.role == P:
        return await new_request(c)
    if c.user.role is not None:
        raise AppError("error.has_role")
    return await c.ask("parent.name", c.t("ask.name"))


@step("parent.name", "text")
async def got_name(c: Ctx, text: str) -> None:
    await c.put(name=text[:80])
    await c.ask("parent.phone", c.t("ask.phone"))


@step("parent.phone", "text", "contact")
async def got_phone(c: Ctx, text: str) -> None:
    await c.put(phone=people.clean_phone(text))
    await c.ask("parent.area", c.t("ask.area"), grid(await named_choices(c, Area, Area.id)))


@step("parent.area", "choice")
async def got_area(c: Ctx, value: str) -> None:
    await c.put(area=int(value))
    await c.ask("parent.consent", c.t("consent.parent"), [[(c.t("btn.agree"), "yes")]])


@step("parent.consent", "choice")
async def consented(c: Ctx, _: str) -> None:
    d = await c.data()
    await people.register_parent(c.s, c.user, d["name"], d["phone"], d["area"])
    await c.finish()
    await c.say(c.t("parent.welcome", name=d["name"]))
    await add_child(c)


# Children

@action("pa:kids", P)
async def children(c: Ctx) -> None:
    kids = (await c.s.scalars(select(Child).where(Child.parent_id == c.user.id).order_by(Child.id))).all()
    lines = [c.t("children.line", name=k.name, grade=i18n.names((await c.s.get(Grade, k.grade_id)).names)) for k in kids]
    await c.say(c.t("children.title") + "\n" + ("\n".join(lines) or "–"), [[c.btn("btn.add_child", "pa:addkid")], [c.btn("btn.menu", "home")]])


@action("pa:addkid", P)
async def add_child(c: Ctx) -> None:
    await c.ask("child.name", c.t("ask.child_name"))


@step("child.name", "text")
async def child_name(c: Ctx, text: str) -> None:
    await c.put(name=text[:40])
    await c.ask("child.grade", c.t("ask.grade"), grid(await named_choices(c, Grade, Grade.position), 3))


@step("child.grade", "choice")
async def child_grade(c: Ctx, value: str) -> None:
    d = await c.finish()
    await people.add_child(c.s, c.user, d["name"], int(value))
    await c.say(c.t("children.added", name=d["name"]),
                [[c.btn("btn.find_tutor", "pa:new")], [c.btn("btn.add_child", "pa:addkid")], [c.btn("btn.menu", "home")]])


# New request

@action("pa:new", P)
async def new_request(c: Ctx) -> None:
    kids = (await c.s.scalars(select(Child).where(Child.parent_id == c.user.id).order_by(Child.id))).all()
    if not kids:
        return await add_child(c)
    return await c.ask("request.child", c.t("ask.which_child"), [[(c.r(k.name), k.id)] for k in kids])


@step("request.child", "choice")
async def request_child(c: Ctx, value: str) -> None:
    child = await people.own_child(c.s, c.user, int(value))
    options = []
    for label, subject_id in await named_choices(c, Subject, Subject.id):
        price = await billing.current_price(c.s, child.grade_id, subject_id)
        if price:
            options.append((f"{label} · {c.r(i18n.money(price))}", subject_id))
    if not options:
        raise AppError("error.no_price")
    await c.put(child=child.id)
    await c.ask("request.subject", c.t("ask.subject"), grid(options, 1))


@step("request.subject", "choice")
async def request_subject(c: Ctx, value: str) -> None:
    await c.put(subject=int(value))
    await c.ask("request.language", c.t("ask.teaching_language"), language_choices(c))


@step("request.language", "choice")
async def request_language(c: Ctx, value: str) -> None:
    await c.put(language=value)
    minutes = await int_setting(c.s, "lesson_minutes")
    await c.ask_slots("request.slots", c.t("ask.slots", minutes=minutes), minutes)


@step("request.slots", "slots")
async def request_slots(c: Ctx, _: list) -> None:
    days = [clock.today() + timedelta(days=i) for i in range(1, 15)]
    await c.ask("request.start", c.t("ask.start_date"), grid([(c.r(i18n.date(d)), d.isoformat()) for d in days]))


@step("request.start", "choice")
async def request_start(c: Ctx, value: str) -> None:
    await c.put(start=value)
    await c.ask("request.budget", c.t("ask.budget"), skip=True)


@step("request.budget", "choice", "text")
async def request_budget(c: Ctx, value: str | None) -> None:
    amount = parse_money(value) if value else None
    if value and (amount is None or amount <= 0):
        raise AppError("error.amount")
    await c.put(budget=amount)
    await c.ask("request.notes", c.t("ask.notes"), skip=True)


@step("request.notes", "choice", "text")
async def request_notes(c: Ctx, value: str | None) -> None:
    d = await c.put(notes=value)
    child = await people.own_child(c.s, c.user, d["child"])
    subject = await c.s.get(Subject, d["subject"])
    price = await billing.current_price(c.s, child.grade_id, subject.id)
    await c.ask("request.send", c.t(
        "request.summary", child=child.name, subject=i18n.names(subject.names), language=i18n.word(f"lang.{d['language']}"),
        slots=i18n.slots(d["slots"]), start=i18n.date(date.fromisoformat(d["start"])), price=i18n.money(price),
        month=i18n.money(price * len(d["slots"]) * 4), notes=value or "–",
    ), [[(c.t("btn.send_request"), "yes")]])


@step("request.send", "choice")
async def request_send(c: Ctx, _: str) -> None:
    d = await c.finish()
    await requests.create_request(
        c.s, c.user, child_id=d["child"], subject_id=d["subject"], language=d["language"], slots=d["slots"],
        start_date=date.fromisoformat(d["start"]), budget=d["budget"], notes=d["notes"])
    await c.say(c.t("request.sent"), [[c.btn("btn.requests", "pa:reqs")], [c.btn("btn.menu", "home")]])


# Requests and the proposed tutor

@action("pa:reqs", P)
async def my_requests(c: Ctx) -> None:
    items = (await c.s.scalars(select(Request).where(Request.parent_id == c.user.id).order_by(Request.id.desc()).limit(8))).all()
    if not items:
        return await c.say(c.t("requests.none"), [[c.btn("btn.find_tutor", "pa:new")], [c.btn("btn.menu", "home")]])
    for r in items:
        rows = []
        if r.status == RequestStatus.TUTOR_ACCEPTED:
            rows.append([c.btn("btn.see_tutor", f"pa:tutor:{r.id}")])
        live = await requests.live_assignment(c.s, r.id)
        if live:
            rows.append([c.btn("btn.message_tutor", f"msg:{live.id}")])
        if r.status in CANCELLABLE:
            rows.append([c.btn("btn.cancel_request", f"pa:cancel:{r.id}")])
        await c.say(c.t("requests.line", status=i18n.word(f"status.{r.status}"), **await requests.describe(c.s, r)), rows)
    return await c.say(c.t("requests.end"), [[c.btn("btn.find_tutor", "pa:new"), c.btn("btn.menu", "home")]])


async def _mine(c: Ctx, request_id: int) -> Request:
    request = await c.s.get(Request, request_id)
    if not request or request.parent_id != c.user.id:
        raise AppError("error.not_found")
    return request


@action("pa:tutor", P)
async def see_tutor(c: Ctx, request_id: int) -> None:
    request = await _mine(c, request_id)
    if request.status != RequestStatus.TUTOR_ACCEPTED:
        raise AppError("error.already_done")
    offer = await requests.accepted_offer(c.s, request.id)
    tutor = await c.s.get(Tutor, offer.tutor_id)
    await c.bot.send_photo(c.chat_id, tutor.photo)
    if tutor.video:
        await c.bot.send_video(c.chat_id, tutor.video)
    await c.say(await profile_text(c, tutor), [[c.btn("btn.choose_tutor", f"pa:yes:{request.id}")], [c.btn("btn.another_tutor", f"pa:no:{request.id}")]])


@action("pa:yes", P)
async def choose_tutor(c: Ctx, request_id: int) -> None:
    await _mine(c, request_id)
    if not (await c.s.get(ParentProfile, c.user.id)).address:
        await c.put(request=request_id)
        return await c.ask("choose.address", c.t("ask.address_first"))
    await requests.confirm_tutor(c.s, c.user, request_id)
    await c.drop_buttons()
    return await c.say(c.t("request.confirmed"))


@step("choose.address", "text")
async def choose_address(c: Ctx, text: str) -> None:
    await people.set_address(c.s, c.user, text)
    await requests.confirm_tutor(c.s, c.user, (await c.data())["request"])
    await c.finish()
    await c.say(c.t("request.confirmed"))


@action("pa:no", P)
async def another_tutor(c: Ctx, request_id: int) -> None:
    await requests.refuse_tutor(c.s, c.user, request_id)
    await c.drop_buttons()
    await c.say(c.t("request.searching_again"), [[c.btn("btn.menu", "home")]])


@action("pa:cancel", P)
async def cancel(c: Ctx, request_id: int) -> None:
    request = await _mine(c, request_id)
    await c.put(request=request.id)
    await c.ask("request.cancel", c.t("ask.cancel_request", **await requests.describe(c.s, request)), [[(c.t("btn.yes_cancel"), "yes")]])


@step("request.cancel", "choice")
async def cancel_confirmed(c: Ctx, _: str) -> None:
    d = await c.finish()
    await requests.cancel_request(c.s, c.user, d["request"], "parent")
    await c.say(c.t("request.cancelled"), [[c.btn("btn.menu", "home")]])


# Lessons

@action("pa:lessons", P)
async def my_lessons(c: Ctx) -> None:
    upcoming = await people.next_lessons(c.s, c.user)
    lines = []
    for x in upcoming:
        info = await requests.describe(c.s, await _assignment(c, x))
        lines.append(c.t("lessons.line", when=i18n.when(x.starts_at), child=info["child"], subject=info["subject"]))
    await c.say(c.t("lessons.upcoming") + "\n" + ("\n".join(lines) or "–"), [[c.btn("btn.menu", "home")]])
    past = await c.s.scalars(select(Lesson).where(
        Lesson.parent_id == c.user.id, Lesson.starts_at <= clock.now(),
        Lesson.status.not_in([LessonStatus.HELD, LessonStatus.CANCELLED])).order_by(Lesson.starts_at.desc()).limit(5))
    for x in past.all():
        info = await requests.describe(c.s, await _assignment(c, x))
        rows = [[c.btn("btn.confirm_lesson", f"ls:ok:{x.id}")]] if x.status == LessonStatus.REPORTED else []
        rows.append([c.btn("btn.problem", f"ls:bad:{x.id}")])
        await c.say(c.t("lessons.past", when=i18n.when(x.starts_at), child=info["child"], subject=info["subject"],
                        status=i18n.word(f"lesson_status.{x.status}")), rows)


async def _assignment(c: Ctx, lesson: Lesson) -> Assignment:
    return await c.s.get(Assignment, lesson.assignment_id)


@action("ls:ok", P)
async def confirm_lesson(c: Ctx, lesson_id: int) -> None:
    await lessons.confirm_lesson(c.s, c.user, lesson_id)
    await c.drop_buttons()
    await c.say(c.t("lesson.confirmed"))


@action("ls:bad", P)
async def problem(c: Ctx, lesson_id: int) -> None:
    await c.put(lesson=lesson_id)
    await c.ask("problem.kind", c.t("ask.problem_kind"),
                [[(c.t("problem.other"), "other")], [(c.t("problem.safety"), "safety")]])


@step("problem.kind", "choice")
async def problem_kind(c: Ctx, value: str) -> None:
    await c.put(safety=value == "safety")
    await c.ask("problem.text", c.t("ask.problem_safety" if value == "safety" else "ask.problem"))


@step("problem.text", "text")
async def problem_text(c: Ctx, text: str) -> None:
    d = await c.data()
    await lessons.report_problem(c.s, c.user, d["lesson"], d["safety"], text)
    await c.finish()
    await c.say(c.t("problem.received"), [[c.btn("btn.menu", "home")]])


# Results, goal, rating, and asking for another tutor

@action("pa:results", P)
async def results(c: Ctx) -> None:
    shown = 0
    for a in await progress.courses(c.s, c.user):
        history = await progress.reports(c.s, a.child_id, a.subject_id)
        live = a.status in LIVE
        if not (live or history):
            continue
        shown += 1
        info = await requests.describe(c.s, a)
        name = (await c.s.get(User, a.tutor_id)).name.split()[0]
        scores = [(x, r) for x, r in history if r.score is not None]
        lines = [c.t("results.title", child=info["child"], subject=info["subject"]), c.t("results.tutor", name=name), ""]
        lines += [c.t("results.score", date=i18n.short(formats.local(x.starts_at).date()), score=f"{r.score}/{r.max_score}",
                      percent=round(100 * r.score / r.max_score)) for x, r in scores[-6:]] or [c.t("web.no_scores")]
        goal = await c.s.get(Goal, (a.child_id, a.subject_id))
        ready, topics = await progress.topics_ready(c.s, a, history)
        extra = []
        if goal and goal.target:
            extra.append(c.t("results.goal", percent=goal.target))
        if goal and goal.exam_date and goal.exam_date >= clock.today():
            extra.append(c.t("results.exam", date=i18n.date(goal.exam_date), days=(goal.exam_date - clock.today()).days))
        if topics:
            extra.append(c.t("results.topics", ready=ready, topics=topics))
        rows = [[c.btn("btn.set_goal", f"pa:goal:{a.id}")]]
        if history:
            rows.append([c.btn("btn.rate_tutor", f"pa:rate:{a.id}", name=name)])
        if live:
            rows.append([c.btn("btn.message_tutor", f"msg:{a.id}")])
            rows.append([c.btn("btn.another_tutor", f"pa:swap:{a.id}")])
        await c.say("\n".join([*lines, *([""] if extra else []), *extra]), rows)
    if shown:
        await c.say(c.t("requests.end"), [[c.btn("btn.menu", "home")]])
    else:
        await c.say(c.t("results.none"), [[c.btn("btn.find_tutor", "pa:new")], [c.btn("btn.menu", "home")]])


@action("pa:goal", P)
async def goal(c: Ctx, assignment_id: int) -> None:
    a = await progress.own_assignment(c.s, c.user, assignment_id)
    await c.put(child=a.child_id, subject=a.subject_id)
    await c.ask("goal.target", c.t("ask.goal"), grid([(f"{x}%", x) for x in (60, 70, 80, 90, 100)], 3), skip=True)


@step("goal.target", "choice", "text")
async def goal_target(c: Ctx, value: str | None) -> None:
    number = (value or "").strip().rstrip("%").strip()
    if value is not None and not (number.isdecimal() and 1 <= int(number) <= 100):
        raise AppError("error.goal")
    await c.put(target=int(number) if number else None)
    today = clock.today()
    example = formats.to_ethiopian(today) if c.user.calendar == "ethiopian" else (today.year, today.month, today.day)
    await c.ask("goal.exam", c.t("ask.exam_date", example="/".join(str(x) for x in reversed(example))), skip=True)


@step("goal.exam", "choice", "text")
async def goal_exam(c: Ctx, value: str | None) -> None:
    exam = None
    if value is not None:
        parts = re.fullmatch(r"\s*(\d{1,2})[./\- ](\d{1,2})[./\- ](\d{4})\s*", value)
        try:
            exam = formats.from_calendar(c.user.calendar, int(parts[3]), int(parts[2]), int(parts[1]))
        except (TypeError, ValueError, OverflowError) as e:
            raise AppError("web.error.date") from e
    d = await c.data()
    # Skipping a question keeps what was there.
    old = await c.s.get(Goal, (d["child"], d["subject"]))
    kept = old.exam_date if old and old.exam_date and old.exam_date >= clock.today() else None
    await progress.set_goal(c.s, c.user, d["child"], d["subject"], d["target"] or (old.target if old else None), exam or kept)
    await c.finish()
    await c.say(c.t("web.saved"), [[c.btn("btn.results", "pa:results")], [c.btn("btn.menu", "home")]])


@action("pa:rate", P)
async def rate(c: Ctx, assignment_id: int) -> None:
    a = await progress.own_assignment(c.s, c.user, assignment_id)
    await c.put(assignment=a.id)
    await c.ask("rate.stars", c.t("ask.stars"), [[("⭐" * n, n)] for n in range(5, 0, -1)])


@step("rate.stars", "choice")
async def rate_stars(c: Ctx, value: str) -> None:
    await c.put(stars=int(value))
    await c.ask("rate.text", c.t("ask.rate_text"), skip=True)


@step("rate.text", "choice", "text")
async def rate_text(c: Ctx, value: str | None) -> None:
    d = await c.data()
    await progress.rate_tutor(c.s, c.user, d["assignment"], d["stars"], value)
    await c.finish()
    await c.say(c.t("rate.thanks"), [[c.btn("btn.menu", "home")]])


@action("pa:swap", P)
async def swap(c: Ctx, assignment_id: int) -> None:
    a = await progress.own_assignment(c.s, c.user, assignment_id)
    await c.put(assignment=a.id)
    await c.ask("swap.text", c.t("ask.replace") + "\n\n" + c.t("web.replace_text"))


@step("swap.text", "text")
async def swap_text(c: Ctx, text: str) -> None:
    await progress.ask_replacement(c.s, c.user, (await c.data())["assignment"], text)
    await c.finish()
    await c.say(c.t("replace.received"), [[c.btn("btn.menu", "home")]])


# Invoices

@action("pa:inv", P)
async def invoices(c: Ctx) -> None:
    items = (await c.s.scalars(select(Invoice).where(Invoice.parent_id == c.user.id, Invoice.status != InvoiceStatus.VOID)
                               .order_by(Invoice.id.desc()).limit(6))).all()
    for x in items:
        if x.status == InvoiceStatus.UNPAID:
            await c.say(c.t("parent.invoice", **await billing.invoice_text(c.s, x)))
    paid = [c.t("invoices.paid_line", number=x.id, start=i18n.date(x.period_start), total=i18n.money(x.total))
            for x in items if x.status == InvoiceStatus.PAID]
    credit = await billing.credit_balance(c.s, c.user.id)
    await c.say(c.t("invoices.summary", credit=i18n.money(credit)) + "\n" + ("\n".join(paid) or "–"), [[c.btn("btn.menu", "home")]])


# Messages between a parent and a tutor (both use these)

@action("msg", P, Role.TUTOR)
async def message(c: Ctx, assignment_id: int) -> None:
    await lessons.message_target(c.s, c.user, assignment_id)
    await c.put(assignment=assignment_id)
    await c.ask("message.text", c.t("ask.message"))


@step("message.text", "text")
async def send_message(c: Ctx, text: str) -> None:
    await lessons.send_message(c.s, c.user, (await c.data())["assignment"], text)
    await c.finish()
    await c.say(c.t("message.sent"), [[c.btn("btn.menu", "home")]])


