"""Sends queued messages, each in the language of the person who gets it."""

import logging

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import i18n
from app.bot.ctx import keyboard
from app.models import Outbox, User

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 5


async def flush(bot: Bot, sm: async_sessionmaker[AsyncSession], limit: int = 100) -> None:
    last = 0
    for _ in range(limit):
        async with sm.begin() as s:
            row = await s.scalar(select(Outbox).where(~Outbox.done, Outbox.id > last).order_by(Outbox.id).limit(1)
                                 .with_for_update(skip_locked=True))
            if row is None:
                return
            last = row.id
            user = await s.get(User, row.user_id)
            try:
                text = i18n.t(user, row.key, **row.params)
                rows = [[(i18n.t(user, key), data) for key, data in line] for line in row.buttons]
                await bot.send_message(user.telegram_id, text[:4096], reply_markup=keyboard(rows))
                row.done = True
                if row.photo:
                    await bot.send_photo(user.telegram_id, row.photo)
            except TelegramRetryAfter:
                return  # Telegram asked us to slow down; the next run continues here
            except (TelegramForbiddenError, TelegramBadRequest) as e:
                log.warning("message %s to user %s was refused: %s", row.id, user.id, e)
                row.done = True
            except (TelegramAPIError, KeyError, ValueError) as e:
                log.exception("message %s failed: %s", row.id, e)
                row.attempts += 1
                row.done = row.attempts >= MAX_ATTEMPTS
