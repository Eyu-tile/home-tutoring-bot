"""Small framework the screens are written in.

- @action("pa:kids", Role.PARENT) handles a button whose data is "pa:kids" or "pa:kids:<id>".
- c.ask("child.name", ...) asks a question; @step("child.name") receives the answer.
  An answer is a tapped choice, typed text, a contact or a file, depending on `kind`.
- Each question has a number, so a button left over from an earlier question is refused.
"""

import contextlib
import html
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app import i18n
from app.models import User
from app.services.core import AppError

ACTIONS: dict[str, tuple[Callable[..., Awaitable], tuple[str, ...]]] = {}
STEPS: dict[tuple[str, str], Callable[..., Awaitable]] = {}
FORM = "form"
MAX_TEXT = 800


def action(name: str, *roles: str):
    def add(fn):
        assert name not in ACTIONS, name
        ACTIONS[name] = (fn, roles)
        return fn
    return add


def step(name: str, *kinds: str):
    """kinds: choice, text, photo, file, video, contact, pick, slots"""
    def add(fn):
        for kind in kinds:
            assert (name, kind) not in STEPS, name
            STEPS[name, kind] = fn
        return fn
    return add


def keyboard(rows) -> InlineKeyboardMarkup | None:
    """Rows of (label, data). Data that starts with https:// opens the dashboard inside Telegram."""
    def make(label: str, data: str) -> InlineKeyboardButton:
        target = {"web_app": WebAppInfo(url=data)} if data.startswith("https://") else {"callback_data": data}
        return InlineKeyboardButton(text=html.unescape(label)[:60], **target)

    rows = [[make(*button) for button in row] for row in rows if row]
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


def grid(items: list, width: int = 2) -> list[list]:
    return [items[i:i + width] for i in range(0, len(items), width)]


@dataclass
class Ctx:
    bot: Bot
    s: AsyncSession
    user: User
    state: FSMContext
    chat_id: int
    message: Message | None = None
    callback: CallbackQuery | None = None

    def t(self, key: str, **params) -> str:
        return i18n.t(self.user, key, **params)

    def r(self, value) -> str:
        return i18n.render(self.user, value)

    def btn(self, key: str, data: str, **params) -> tuple[str, str]:
        return self.t(key, **params), data

    async def say(self, text: str, rows=()) -> None:
        await self.bot.send_message(self.chat_id, text[:4096], reply_markup=keyboard(rows))

    async def drop_buttons(self) -> None:
        """Take the buttons off the tapped message once its action is done."""
        if self.callback and isinstance(self.callback.message, Message):
            with contextlib.suppress(TelegramBadRequest):
                await self.callback.message.edit_reply_markup(reply_markup=None)

    async def data(self) -> dict:
        return await self.state.get_data()

    async def put(self, **values) -> dict:
        return await self.state.update_data(**values)

    async def ask(self, step_name: str, text: str, choices=(), skip: bool = False) -> None:
        """`choices` is rows of (label, value)."""
        n = (await self.data()).get("n", 0) + 1
        await self.state.set_state(FORM)
        await self.put(step=step_name, n=n)
        rows = [[(label, f"ch:{n}:{value}") for label, value in row] for row in choices]
        if skip:
            rows.append([self.btn("btn.skip", f"ch:{n}:-")])
        rows.append([self.btn("btn.cancel", "home")])
        await self.say(text, rows)

    async def pick(self, step_name: str, text: str, options: list[tuple[str, str]]) -> None:
        """Choose one or more. `options` is (value, label)."""
        if not options:
            raise AppError("error.nothing_to_choose")
        n = (await self.data()).get("n", 0) + 1
        await self.state.set_state(FORM)
        await self.put(step=step_name, n=n, options=[[str(v), label] for v, label in options], picked=[])
        await self.say(text, await self.pick_rows())

    async def pick_rows(self) -> list:
        d = await self.data()
        n, picked = d["n"], d["picked"]
        buttons = [(("✅ " if v in picked else "") + label, f"pk:{n}:{v}") for v, label in d["options"]]
        return [*grid(buttons), [self.btn("btn.done", f"pk:{n}:!")], [self.btn("btn.cancel", "home")]]

    async def ask_slots(self, step_name: str, text: str, length: int | None) -> None:
        """Weekly times. With `length`, each is a lesson; without, a free period with an end."""
        n = (await self.data()).get("n", 0) + 1
        await self.state.set_state(FORM)
        await self.put(step=step_name, n=n, slots=[], length=length)
        await self.say(text, await self.day_rows())

    async def day_rows(self) -> list:
        from app.formats import WEEKDAYS

        d = await self.data()
        n, used = d["n"], {x[0] for x in d["slots"]}
        days = [(("✅ " if i in used else "") + name, f"sl:{n}:{i}") for i, name in enumerate(WEEKDAYS[i18n.lang_of(self.user)])]
        rows = grid(days, 3)
        if d["slots"]:
            rows.append([self.btn("btn.start_over", f"sl:{n}:x"), self.btn("btn.done", f"sl:{n}:!")])
        return [*rows, [self.btn("btn.cancel", "home")]]

    async def finish(self) -> dict:
        """End the form and return its answers."""
        data = await self.data()
        await self.state.clear()
        return data
