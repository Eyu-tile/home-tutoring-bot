"""Requests, assignments and problems, for coordinators and admins. English only for now."""

from datetime import timedelta

from sqlalchemy import select

from app import clock, i18n
from app.bot.ctx import Ctx, action, step
from app.models import (
    LIVE,
    STAFF,
    Area,
    Assignment,
    Complaint,
    Lesson,
    LessonReport,
    LessonStatus,
    Offer,
    ParentProfile,
    Request,
    RequestStatus,
    User,
)
from app.services import lessons, requests
from app.services.core import AppError

MENU = ("staff.btn.menu", "home")


def label(c: Ctx, r: Request, info: dict) -> str:
    late = "⏰ " if r.status in ("new", "in_review") and r.created_at < clock.now() - timedelta(days=1) else ""
    return f"{late}#{r.id} {c.r(info['subject'])}, {c.r(info['grade'])} · {c.t('status.' + r.status)}"


async def request_buttons(c: Ctx, statuses: list) -> list:
    items = (await c.s.scalars(select(Request).where(Request.status.in_(statuses)).order_by(Request.id).limit(40))).all()
    return [[(label(c, r, await requests.describe(c.s, r)), f"co:req:{r.id}")] for r in items]


@action("co:list", *STAFF)
async def waiting(c: Ctx) -> None:
    rows = await request_buttons(c, [RequestStatus.NEW, RequestStatus.IN_REVIEW, RequestStatus.OFFERED, RequestStatus.TUTOR_ACCEPTED])
    await c.say(c.t("staff.requests"), [*rows, [c.btn(*MENU)]])


@action("co:active", *STAFF)
async def running(c: Ctx) -> None:
    rows = await request_buttons(c, [RequestStatus.PARENT_CONFIRMED, RequestStatus.ACTIVE])
    await c.say(c.t("staff.running"), [*rows, [c.btn(*MENU)]])


@action("co:req", *STAFF)
async def show(c: Ctx, request_id: int) -> None:
    r = await requests.open_request(c.s, c.user, request_id)
    parent = await c.s.get(User, r.parent_id)
    profile = await c.s.get(ParentProfile, r.parent_id)
    offers = (await c.s.scalars(select(Offer).where(Offer.request_id == r.id).order_by(Offer.id))).all()
    history = [f"{c.r((await c.s.get(User, o.tutor_id)).name)}: {o.status}" for o in offers]
    text = c.t(
        "staff.request", number=r.id, status=i18n.word(f"status.{r.status}"), area=i18n.names((await c.s.get(Area, r.area_id)).names),
        language=i18n.word(f"lang.{r.language}"), start=i18n.date(r.start_date), budget=i18n.money(r.budget) if r.budget else "–",
        notes=r.notes or "–", parent=parent.name, phone=parent.phone, address=profile.address or "–", **await requests.describe(c.s, r))
    rows = []
    if r.status == RequestStatus.IN_REVIEW:
        rows.append([c.btn("staff.btn.find", f"co:cand:{r.id}")])
    if r.status in ("in_review", "offered", "tutor_accepted", "parent_confirmed"):
        rows.append([c.btn("staff.btn.cancel_request", f"co:cancel:{r.id}")])
    if r.status in ("parent_confirmed", "active"):
        rows += [[c.btn("staff.btn.replace", f"co:end:{r.id}:1")]]
    if r.status == "active":
        rows += [[c.btn("staff.btn.end", f"co:end:{r.id}:0")]]
    await c.say(text + "\n" + ("\n".join(history)), [*rows, [c.btn(*MENU)]])


@action("co:cand", *STAFF)
async def candidates(c: Ctx, request_id: int) -> None:
    r = await c.s.get(Request, request_id)
    if not r:
        raise AppError("error.not_found")
    found = await requests.candidates(c.s, r)
    rows = [[(c.t("staff.offer_to", name=(await c.s.get(User, x.user_id)).name), f"co:offer:{r.id}:{x.user_id}")] for x in found[:20]]
    await c.say(c.t("staff.candidates" if rows else "staff.no_candidates", number=r.id), [*rows, [c.btn("staff.btn.back", f"co:req:{r.id}")]])


@action("co:offer", *STAFF)
async def offer(c: Ctx, request_id: int, tutor_id: int) -> None:
    await requests.send_offer(c.s, c.user, request_id, tutor_id)
    await c.drop_buttons()
    await c.say(c.t("staff.offer_sent"), [[c.btn("staff.btn.requests_plain", "co:list"), c.btn(*MENU)]])


@action("co:cancel", *STAFF)
async def cancel(c: Ctx, request_id: int) -> None:
    await c.put(request=request_id)
    await c.ask("staff.cancel", c.t("staff.ask.cancel_reason", number=request_id))


@step("staff.cancel", "text")
async def cancel_reason(c: Ctx, text: str) -> None:
    await requests.cancel_request(c.s, c.user, (await c.data())["request"], text)
    await c.finish()
    await c.say(c.t("staff.done"), [[c.btn(*MENU)]])


@action("co:end", *STAFF)
async def end(c: Ctx, request_id: int, replace: int) -> None:
    await c.put(request=request_id, replace=bool(replace))
    await c.ask("staff.end", c.t("staff.ask.replace" if replace else "staff.ask.end", number=request_id), [[(c.t("staff.btn.yes"), "yes")]])


@step("staff.end", "choice")
async def end_confirmed(c: Ctx, _: str) -> None:
    d = await c.finish()
    await requests.end_assignment(c.s, c.user, d["request"], d["replace"])
    await c.say(c.t("staff.done"), [[c.btn("staff.btn.open", f"co:req:{d['request']}"), c.btn(*MENU)]])


# Problems

@action("co:cases", *STAFF)
async def cases(c: Ctx) -> None:
    items = (await c.s.scalars(select(Complaint).where(Complaint.resolved_at.is_(None))
                               .order_by(Complaint.is_safety.desc(), Complaint.id).limit(40))).all()
    rows = [[(f"{'🚨 ' if x.is_safety else ''}#{x.id} {x.text[:35]}", f"co:case:{x.id}")] for x in items]
    await c.say(c.t("staff.problems"), [*rows, [c.btn(*MENU)]])


@action("co:case", *STAFF)
async def case(c: Ctx, complaint_id: int) -> None:
    x = await c.s.get(Complaint, complaint_id)
    if not x:
        raise AppError("error.not_found")
    lesson = await c.s.get(Lesson, x.lesson_id)
    parent, tutor = await c.s.get(User, x.parent_id), await c.s.get(User, lesson.tutor_id)
    report = await c.s.get(LessonReport, lesson.id)
    a = await c.s.get(Assignment, lesson.assignment_id)
    rows = []
    if not x.resolved_at:
        if lesson.status == LessonStatus.DISPUTED:
            rows = [[c.btn("staff.btn.count", f"co:solve:{x.id}:1")], [c.btn("staff.btn.credit", f"co:solve:{x.id}:0")]]
        else:
            rows = [[c.btn("staff.btn.close_case", f"co:solve:{x.id}:1")]]
    if a.status in LIVE:
        rows.append([c.btn("staff.btn.open_request", f"co:req:{a.request_id}")])
    await c.say(c.t(
        "staff.case", number=x.id, kind="🚨 Safety" if x.is_safety else "Problem", text=x.text, parent=parent.name, parent_phone=parent.phone,
        tutor=tutor.name, tutor_phone=tutor.phone, when=i18n.when(lesson.starts_at), attendance=report.attendance if report else "no form",
        comment=(report.comment if report else None) or "–", state=x.resolution or "open"), [*rows, [c.btn(*MENU)]])


@action("co:solve", *STAFF)
async def solve(c: Ctx, complaint_id: int, count: int) -> None:
    await lessons.resolve_problem(c.s, c.user, complaint_id, bool(count))
    await c.drop_buttons()
    await c.say(c.t("staff.done"), [[c.btn("staff.btn.problems_plain", "co:cases"), c.btn(*MENU)]])


