"""Small framework the dashboard's data requests are written in.

- @get("parent", Role.PARENT) answers GET /api/parent; @post works the same for changes.
- The person comes from Telegram's signature on every request, never from the page.
- Text goes out as plain text in the reader's language. The page inserts it as text, not HTML.
"""

import html
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from aiogram import Bot
from sqlalchemy.ext.asyncio import AsyncSession

from app import clock, formats, i18n
from app.bot.ctx import MAX_TEXT
from app.models import User
from app.services.core import AppError

GET: dict[str, tuple[Callable[..., Awaitable], tuple[str, ...]]] = {}
POST: dict[str, tuple[Callable[..., Awaitable], tuple[str, ...]]] = {}


def _register(table: dict, name: str, roles: tuple[str, ...]):
    def add(fn):
        assert name not in table, name
        table[name] = (fn, roles)
        return fn
    return add


def get(name: str, *roles: str):
    return _register(GET, name, roles)


def post(name: str, *roles: str):
    return _register(POST, name, roles)


@dataclass
class Web:
    s: AsyncSession
    user: User
    bot: Bot
    data: dict = field(default_factory=dict)

    def r(self, value) -> str:
        return html.unescape(i18n.render(self.user, value))

    def t(self, key: str, **params) -> str:
        return re.sub(r"</?\w+>", "", self.r(i18n.word(key, **params)))

    def number(self, key: str, required: bool = True) -> int | None:
        value = self.data.get(key)
        if value in (None, "") and not required:
            return None
        if isinstance(value, bool) or not re.fullmatch(r"\d{1,9}", str(value)):
            raise AppError("error.wrong_answer")
        return int(value)

    def text(self, key: str, required: bool = True, limit: int = MAX_TEXT) -> str | None:
        value = self.data.get(key)
        value = value.strip().replace("\0", "") if isinstance(value, str) else ""
        if len(value) > limit:
            raise AppError("error.too_long", max=limit)
        if not value and required:
            raise AppError("error.wrong_answer")
        return value or None

    def slots(self, key: str, length: int | None = None) -> list:
        """Weekly times as [day, start, end]. With `length`, every time is one lesson of that many minutes."""
        rows = self.data.get(key)
        if not isinstance(rows, list) or not 1 <= len(rows) <= 40:
            raise AppError("error.choose_one")
        out = []
        for row in rows:
            if not isinstance(row, list) or len(row) not in (2, 3) or not all(type(x) is int for x in row):
                raise AppError("error.wrong_answer")
            end = row[1] + length if length else row[-1]
            if len(row) == 2 and not length or not (0 <= row[0] <= 6 and 0 <= row[1] < end <= 24 * 60):
                raise AppError("error.wrong_answer")
            out.append([row[0], row[1], end])
        out.sort()
        if any(a[0] == b[0] and b[1] < a[2] for a, b in zip(out, out[1:], strict=False)):
            raise AppError("web.error.overlap")
        return out

    def day(self, value: datetime) -> str:
        """Today, tomorrow or the date."""
        d = formats.local(value).date()
        if d == clock.today():
            return self.t("web.today")
        if d == clock.today() + timedelta(days=1):
            return self.t("web.tomorrow")
        return f"{formats.WEEKDAYS[i18n.lang_of(self.user)][d.weekday()]} {self.r(i18n.short(d))}"

    def time(self, value: datetime) -> str:
        local = formats.local(value)
        return self.r(i18n.clock(local.hour * 60 + local.minute))

    def digits(self, value: datetime) -> str:
        local = formats.local(value)
        return formats.clock_digits(self.user.calendar, local.hour * 60 + local.minute)
