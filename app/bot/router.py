"""Connects Telegram updates to actions and steps."""

import contextlib
import html
import logging
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any

from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, Message, Update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import i18n
from app.bot import admin, coordinator, home, info, parent, tutor  # noqa: F401  (registers the screens)
from app.bot.ctx import ACTIONS, FORM, MAX_TEXT, STEPS, Ctx, grid, keyboard
from app.bot.outbox import flush
from app.bot.storage import PostgresStorage
from app.services import people
from app.services.core import AppError

log = logging.getLogger(__name__)
router = Router()


class Session(BaseMiddleware):
    """One transaction per update: everything is saved, or nothing is."""

    def __init__(self, sm: async_sessionmaker[AsyncSession]):
        self.sm = sm

    async def __call__(self, handler: Callable[..., Awaitable[Any]], event: Update, data: dict) -> Any:
        tg_user, chat, bot = data.get("event_from_user"), data.get("event_chat"), data["bot"]
        if not tg_user or tg_user.is_bot or not chat or chat.type != ChatType.PRIVATE:
            return None
        message, callback = event.message, event.callback_query
        text = (message.text or "") if message else ""
        start = text.partition(" ")[2].strip()[:64] if text.startswith("/start ") else ""
        async with self.sm() as s:
            user = await people.open_user(s, tg_user.id, start)
            await s.commit()
            reader = SimpleNamespace(language=user.language, calendar=user.calendar)
            data["c"] = Ctx(bot, s, user, data["state"], chat.id, message, callback)
            alert = None
            try:
                await handler(event, data)
                await s.commit()
            except AppError as e:
                await s.rollback()
                alert = i18n.t(reader, e.key, **e.params)
            except Exception:
                await s.rollback()
                log.exception("update %s failed", event.update_id)
                alert = i18n.t(reader, "error.unexpected")
        with contextlib.suppress(TelegramAPIError):
            if alert:
                await bot.send_message(chat.id, alert, reply_markup=keyboard([[(i18n.t(reader, "btn.menu"), "home")]]))
            if callback:
                await callback.answer()
        await flush(bot, self.sm)
        return None


@router.message(CommandStart())
async def on_start(message: Message, c: Ctx) -> None:
    await c.state.clear()
    start = (message.text or "").partition(" ")[2].strip()
    if start.startswith("staff-"):
        await people.use_invite(c.s, c.user, start)
    await home.show(c, "check" if start == "check" else "")


@router.message(Command("menu"))
async def on_menu(message: Message, c: Ctx) -> None:
    await c.state.clear()
    await home.show(c)


async def run_step(c: Ctx, kind: str, value) -> None:
    fn = STEPS.get(((await c.data()).get("step", ""), kind))
    if fn is None:
        raise AppError("error.wrong_answer")
    await fn(c, value)


@router.message(F.chat.type == ChatType.PRIVATE)
async def on_message(message: Message, c: Ctx) -> None:
    if await c.state.get_state() != FORM:
        return await home.show(c)
    if message.contact:
        if message.contact.user_id != c.user.telegram_id:
            raise AppError("error.own_contact")
        return await run_step(c, "contact", message.contact.phone_number)
    if message.photo:
        return await run_step(c, "photo", {"file_id": message.photo[-1].file_id, "file_type": "photo", "caption": message.caption})
    if message.document:
        return await run_step(c, "file", {"file_id": message.document.file_id, "file_type": "document",
                                          "size": message.document.file_size or 0})
    if message.video:
        return await run_step(c, "video", message.video.file_id)
    text = (message.text or "").strip()
    if not text:
        raise AppError("error.wrong_answer")
    if len(text) > MAX_TEXT:
        raise AppError("error.too_long", max=MAX_TEXT)
    return await run_step(c, "text", text)


async def _form(c: Ctx, number: str) -> dict:
    data = await c.data()
    if await c.state.get_state() != FORM or str(data.get("n")) != number:
        raise AppError("error.old_button")
    return data


@router.callback_query(F.data.startswith("ch:"))
async def on_choice(callback: CallbackQuery, c: Ctx) -> None:
    _, number, value = callback.data.split(":", 2)
    await _form(c, number)
    await c.drop_buttons()
    await run_step(c, "choice", None if value == "-" else value)


@router.callback_query(F.data.startswith("pk:"))
async def on_pick(callback: CallbackQuery, c: Ctx) -> None:
    _, number, value = callback.data.split(":", 2)
    data = await _form(c, number)
    if value == "!":
        if not data["picked"]:
            raise AppError("error.choose_one")
        await c.drop_buttons()
        return await run_step(c, "pick", data["picked"])
    if value not in [v for v, _ in data["options"]]:
        raise AppError("error.old_button")
    await c.put(picked=[x for x in data["picked"] if x != value] if value in data["picked"] else [*data["picked"], value])
    return await callback.message.edit_reply_markup(reply_markup=keyboard(await c.pick_rows()))


@router.callback_query(F.data.startswith("sl:"))
async def on_slot(callback: CallbackQuery, c: Ctx) -> None:
    """Day, then start time, then (for free periods) end time."""
    _, number, value, *rest = callback.data.split(":")
    data = await _form(c, number)
    slots, length = data["slots"], data["length"]
    if value == "!":
        if not slots:
            raise AppError("error.choose_one")
        await c.drop_buttons()
        return await run_step(c, "slots", slots)
    if value == "x":
        await c.put(slots=[])
        return await callback.message.edit_text(c.t("slots.cleared"), reply_markup=keyboard(await c.day_rows()))
    day = int(value)
    times = [int(x) for x in rest]
    need = 1 if length else 2
    if len(times) < need:
        first = times[0] + 60 if times else 7 * 60
        last = 20 * 60 if times else 19 * 60
        base = f"sl:{number}:{day}" + "".join(f":{x}" for x in times)
        rows = grid([(c.r(i18n.clock(m)), f"{base}:{m}") for m in range(first, last + 1, 60)], 2)
        key = "slots.until" if times else "slots.from"
        return await callback.message.edit_text(c.t(key), reply_markup=keyboard([*rows, [c.btn("btn.cancel", "home")]]))
    begin, end = times[0], times[0] + length if length else times[1]
    if not (0 <= day <= 6 and 0 <= begin < end <= 24 * 60):
        raise AppError("error.old_button")
    # A new time replaces any it overlaps on the same day.
    slots = sorted([x for x in slots if not (x[0] == day and x[1] < end and begin < x[2])] + [[day, begin, end]])
    await c.put(slots=slots)
    return await callback.message.edit_text(
        c.t("slots.chosen", slots=i18n.join([_period(x, length) for x in slots], "\n")), reply_markup=keyboard(await c.day_rows()))


def _period(slot: list, length: int | None) -> dict:
    start = i18n.slots([slot])
    return start if length else i18n.join([start, i18n.clock(slot[2])], " – ")


@router.callback_query()
async def on_action(callback: CallbackQuery, c: Ctx) -> None:
    parts = (callback.data or "").split(":")
    for size in (2, 1):
        found = ACTIONS.get(":".join(parts[:size]))
        if found:
            fn, roles = found
            if roles and c.user.role not in roles:
                raise AppError("error.not_allowed")
            await c.state.clear()
            args = [int(x) if x.isdigit() else x for x in parts[size:]]
            return await fn(c, *args)
    raise AppError("error.old_button")


def make_dispatcher(sm: async_sessionmaker[AsyncSession]) -> Dispatcher:
    dp = Dispatcher(storage=PostgresStorage(sm))
    dp.update.outer_middleware(Session(sm))
    if router.parent_router is not None:  # tests build more than one dispatcher
        router._parent_router = None
    dp.include_router(router)
    return dp


async def set_commands(bot: Bot) -> None:
    from aiogram.types import BotCommand

    for lang in (None, "en", "am", "om"):
        reader = SimpleNamespace(language=lang, calendar="international")
        await bot.set_my_commands([BotCommand(command="menu", description=html.unescape(i18n.t(reader, "command.menu")))],
                                  language_code=lang)
