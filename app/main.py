import asyncio
import logging

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.types import LinkPreviewOptions, MenuButtonDefault, MenuButtonWebApp, WebAppInfo

from app import jobs
from app.bot.outbox import flush
from app.bot.router import make_dispatcher, set_commands
from app.config import config
from app.db import make_engine, make_sessionmaker
from app.web import server

log = logging.getLogger(__name__)


async def every_minute(bot: Bot, sm) -> None:
    while True:
        try:
            await jobs.run(sm)
            await flush(bot, sm)
        except Exception:
            log.exception("scheduled work failed")
        await asyncio.sleep(60)


async def show_dashboard_button(bot: Bot) -> None:
    """The button beside the message box. Without an address the normal command menu stays."""
    button = MenuButtonDefault()
    if config().app_url:
        button = MenuButtonWebApp(text="Dashboard", web_app=WebAppInfo(url=config().app_url))
    await bot.set_chat_menu_button(menu_button=button)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if not config().bot_token:
        raise SystemExit("BOT_TOKEN is missing. Put it in .env (see .env.example).")
    engine = make_engine()
    sm = make_sessionmaker(engine)
    bot = Bot(config().bot_token, default=DefaultBotProperties(parse_mode="HTML", link_preview=LinkPreviewOptions(is_disabled=True)))
    worker = asyncio.create_task(every_minute(bot, sm))
    site = None
    try:
        await set_commands(bot)
        await show_dashboard_button(bot)
        site = await server.start(sm, bot, config().port)
        await make_dispatcher(sm).start_polling(bot, allowed_updates=["message", "callback_query"])
    finally:
        worker.cancel()
        if site:
            await site.cleanup()
        await bot.session.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
