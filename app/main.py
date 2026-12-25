import asyncio
import logging

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.types import LinkPreviewOptions

from app import jobs
from app.bot.outbox import flush
from app.bot.router import make_dispatcher, set_commands
from app.config import config
from app.db import make_engine, make_sessionmaker

log = logging.getLogger(__name__)


async def every_minute(bot: Bot, sm) -> None:
    while True:
        try:
            await jobs.run(sm)
            await flush(bot, sm)
        except Exception:
            log.exception("scheduled work failed")
        await asyncio.sleep(60)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if not config().bot_token:
        raise SystemExit("BOT_TOKEN is missing. Put it in .env (see .env.example).")
    engine = make_engine()
    sm = make_sessionmaker(engine)
    bot = Bot(config().bot_token, default=DefaultBotProperties(parse_mode="HTML", link_preview=LinkPreviewOptions(is_disabled=True)))
    worker = asyncio.create_task(every_minute(bot, sm))
    try:
        await set_commands(bot)
        await make_dispatcher(sm).start_polling(bot, allowed_updates=["message", "callback_query"])
    finally:
        worker.cancel()
        await bot.session.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
