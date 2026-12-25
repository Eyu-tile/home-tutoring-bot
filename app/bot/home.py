"""Main menu, language and settings, for everyone."""

from datetime import timedelta

from sqlalchemy import func, select

from app import clock, i18n
from app.bot.ctx import ACTIONS, Ctx, action, step
from app.config import config
from app.models import (
    OPEN_REQUEST,
    Complaint,
    Invoice,
    ParentProfile,
    Request,
    RequestStatus,
    Role,
    Tutor,
    TutorStatus,
)
from app.services import growth, people
from app.services.core import AppError, audit, notify_staff


async def show(c: Ctx, then: str = "") -> None:
    """`then` is "check" for someone who came for the level check from the public page."""
    user = c.user
    dashboard = [c.btn("btn.dashboard", config().app_url)] if config().app_url else []
    if user.language is None:
        await c.say("🌍 ቋንቋ ይምረጡ · Afaan filadhu · Choose a language",
                    [[(name, f"lang:{code}:{then}" if then else f"lang:{code}")] for code, name in i18n.LANGUAGE_NAMES.items()])
        return
    if then == "check" and await growth.available_checks(c.s):
        return await ACTIONS["lc:start"][0](c)
    b = c.btn
    settings = [b("btn.settings", "set:home")]
    if user.role == Role.PARENT:
        rows = [dashboard, [b("btn.find_tutor", "pa:new")], [b("btn.children", "pa:kids"), b("btn.requests", "pa:reqs")],
                [b("btn.lessons", "pa:lessons"), b("btn.results", "pa:results")],
                [b("btn.invoices", "pa:inv"), b("btn.prices", "in:prices")], await _check_button(c), settings]
        await c.say(c.t("home.parent", name=user.name), rows)
    elif user.role == Role.TUTOR:
        tutor = await c.s.get(Tutor, user.id)
        rows = [settings]
        if tutor.status == TutorStatus.REJECTED:
            rows.insert(0, [b("btn.apply_again", "reg:tutor")])
        elif tutor.status != TutorStatus.PENDING:
            rows = [dashboard, [b("btn.offers", "tu:offers")], [b("btn.lessons", "tu:lessons"), b("btn.my_students", "tu:students")],
                    [b("btn.free_times", "tu:slots")], settings]
        await c.say(c.t(f"home.tutor_{tutor.status}", name=user.name), rows)
    elif user.role in (Role.COORDINATOR, Role.ADMIN):
        await _staff(c, dashboard, settings)
    else:
        rows = [[b("btn.find_tutor", "reg:parent")], [b("btn.see_tutors", "in:tutors"), b("btn.prices", "in:prices")],
                [b("btn.sample_update", "in:sample"), *await _check_button(c)], [b("btn.become_tutor", "reg:tutor")],
                [b("btn.language", "set:lang")]]
        await c.say(c.t("home.new"), rows)


async def _check_button(c: Ctx) -> list:
    return [c.btn("btn.level_check", "lc:start")] if await growth.available_checks(c.s) else []


async def _staff(c: Ctx, dashboard: list, settings: list) -> None:
    async def count(q):
        return await c.s.scalar(q)

    b = c.btn
    waiting = await count(select(func.count()).where(Request.status.in_([RequestStatus.NEW, RequestStatus.IN_REVIEW])))
    overdue = await count(select(func.count()).where(
        Request.status.in_([RequestStatus.NEW, RequestStatus.IN_REVIEW]), Request.created_at < clock.now() - timedelta(days=1)))
    problems = await count(select(func.count()).where(Complaint.resolved_at.is_(None)))
    rows = [dashboard, [b("staff.btn.requests", "co:list", count=waiting), b("staff.btn.problems", "co:cases", count=problems)],
            [b("staff.btn.running", "co:active")]]
    if c.user.role == Role.ADMIN:
        tutors = await count(select(func.count()).where(Tutor.status == TutorStatus.PENDING))
        unpaid = await count(select(func.count()).where(Invoice.status == "unpaid"))
        rows += [[b("staff.btn.tutors", "ad:tutors", count=tutors), b("staff.btn.invoices", "ad:inv", count=unpaid)],
                 [b("staff.btn.prices", "ad:prices"), b("staff.btn.lists", "ad:lists")],
                 [b("staff.btn.partners", "ad:partners"), b("staff.btn.staff", "ad:staff")],
                 [b("staff.btn.lessons_file", "ad:csv"), b("staff.btn.rules", "ad:rules")]]
    await c.say(c.t("staff.home", waiting=waiting, overdue=overdue, problems=problems), [*rows, settings])


@action("home")
async def home(c: Ctx) -> None:
    await show(c)


@action("lang")
async def language(c: Ctx, code: str, then: str = "") -> None:
    people.set_language(c.user, code)
    await c.drop_buttons()
    await show(c, then)


@action("set:lang")
async def choose_language(c: Ctx) -> None:
    await c.say(c.t("settings.language"), [[(name, f"lang:{code}")] for code, name in i18n.LANGUAGE_NAMES.items()])


@action("set:home")
async def settings(c: Ctx) -> None:
    rows = [[c.btn("btn.language", "set:lang")], [c.btn("btn.calendar", "set:cal")]]
    if c.user.role == Role.PARENT:
        rows.append([c.btn("btn.address", "set:address")])
    if c.user.role in (Role.PARENT, Role.TUTOR):
        rows.append([c.btn("btn.delete_data", "set:delete")])
    now = i18n.when(clock.now())
    await c.say(c.t("settings.home", calendar=i18n.word(f"calendar.{c.user.calendar}"), now=now), [*rows, [c.btn("btn.menu", "home")]])


@action("set:cal")
async def calendar(c: Ctx) -> None:
    c.user.calendar = "international" if c.user.calendar == "ethiopian" else "ethiopian"
    await settings(c)


@action("set:address", Role.PARENT)
async def address(c: Ctx) -> None:
    profile = await c.s.get(ParentProfile, c.user.id)
    await c.ask("settings.address", c.t("ask.address", current=profile.address or "–"))


@step("settings.address", "text")
async def save_address(c: Ctx, text: str) -> None:
    await people.set_address(c.s, c.user, text)
    await c.finish()
    await c.say(c.t("saved"), [[c.btn("btn.menu", "home")]])


@action("set:delete", Role.PARENT, Role.TUTOR)
async def delete_data(c: Ctx) -> None:
    await c.ask("settings.delete", c.t("ask.delete"), [[(c.t("btn.yes_delete"), "yes")]])


@step("settings.delete", "choice")
async def confirm_delete(c: Ctx, value: str) -> None:
    """Staff do the deletion, after any running lessons and money are settled."""
    if value != "yes":
        raise AppError("error.old_button")
    running = await c.s.scalar(select(func.count()).where(Request.parent_id == c.user.id, Request.status.in_(OPEN_REQUEST)))
    audit(c.s, c.user, "deletion_asked", f"user:{c.user.id}")
    await notify_staff(c.s, "staff.deletion_asked", [Role.ADMIN], name=c.user.name, id=c.user.id, running=running)
    await c.finish()
    await c.say(c.t("delete.received"), [[c.btn("btn.menu", "home")]])
