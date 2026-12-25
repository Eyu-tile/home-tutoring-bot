"""The web side: the public page, and the dashboards that open inside Telegram."""

import asyncio
import json
import logging
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.utils.web_app import WebAppInitData, safe_parse_webapp_init_data
from aiohttp import web
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import clock, i18n
from app.bot.outbox import flush
from app.services import people
from app.services.core import AppError
from app.web import account, admin, parent, public, staff, tutor  # noqa: F401  (registers the requests)
from app.web.api import GET, POST, Web

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"
SIGN_IN_LASTS = timedelta(hours=24)
SM: web.AppKey = web.AppKey("sm", async_sessionmaker)
BOT: web.AppKey = web.AppKey("bot", Bot)
TASKS: web.AppKey = web.AppKey("tasks", set)
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self' https://telegram.org; style-src 'self' 'unsafe-inline'; "
                               "img-src 'self' blob: data:; font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; "
                               "frame-ancestors https://web.telegram.org https://webk.telegram.org https://webz.telegram.org",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def sign_in(token: str, header: str) -> WebAppInitData:
    """Who is asking. Telegram signs this with the bot token, so nobody can write their own."""
    kind, _, raw = header.partition(" ")
    if kind != "tma" or not raw:
        raise ValueError("no sign-in")
    data = safe_parse_webapp_init_data(token, raw)
    age = clock.now() - data.auth_date
    if not data.user or data.user.is_bot or not -timedelta(minutes=5) <= age <= SIGN_IN_LASTS:
        raise ValueError("old sign-in")
    return data


def problem(status: int, text: str) -> web.Response:
    return web.json_response({"error": text}, status=status)


async def api(request: web.Request) -> web.StreamResponse:
    """One transaction per request: everything is saved, or nothing is."""
    app, bot = request.app, request.app[BOT]
    nobody = SimpleNamespace(language="en", calendar="international")
    try:
        who = sign_in(bot.token, request.headers.get("Authorization", ""))
    except (ValueError, KeyError, TypeError):
        return problem(401, i18n.t(nobody, "web.error.sign_in"))
    found = (GET if request.method == "GET" else POST).get(request.match_info["name"])
    if not found:
        return problem(404, i18n.t(nobody, "error.not_found"))
    handler, roles = found
    async with app[SM]() as s:
        user = await people.open_user(s, who.user.id)
        await s.commit()
        reader = SimpleNamespace(language=user.language, calendar=user.calendar)
        try:
            data = dict(request.query) if request.method == "GET" else await request.json()
            if not isinstance(data, dict):
                raise AppError("error.wrong_answer")
            if roles and user.role not in roles:
                raise AppError("error.not_allowed")
            result = await handler(Web(s, user, bot, data))
            await s.commit()
        except AppError as e:
            await s.rollback()
            return problem(400, Web(s, reader, bot).t(e.key, **e.params))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return problem(400, i18n.t(reader, "error.wrong_answer"))
        except web.HTTPException:
            raise
        except TelegramAPIError:
            await s.rollback()
            log.exception("Telegram refused a request from the dashboard")
            return problem(502, i18n.t(reader, "web.error.telegram"))
        except Exception:
            await s.rollback()
            log.exception("%s %s failed", request.method, request.path)
            return problem(500, i18n.t(reader, "error.unexpected"))
    if request.method == "POST":
        task = asyncio.create_task(deliver(app))
        app[TASKS].add(task)
        task.add_done_callback(app[TASKS].discard)
    if isinstance(result, web.Response):
        return result
    return web.json_response(result or {}, headers={"Cache-Control": "no-store"})


async def deliver(app: web.Application) -> None:
    """Send the messages a change has queued without making the page wait. The minute job is the backup."""
    try:
        await flush(app[BOT], app[SM])
    except Exception:
        log.exception("sending messages failed")


async def app_page(_: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC / "app.html", headers={"Cache-Control": "no-cache"})


async def health(_: web.Request) -> web.Response:
    return web.Response(text="ok")


async def add_headers(_: web.Request, response: web.StreamResponse) -> None:
    for name, value in HEADERS.items():
        response.headers.setdefault(name, value)


async def finish(app: web.Application) -> None:
    await asyncio.gather(*app[TASKS], return_exceptions=True)


def make_app(sm: async_sessionmaker[AsyncSession], bot: Bot) -> web.Application:
    app = web.Application(client_max_size=64 * 1024)
    app[SM], app[BOT], app[TASKS] = sm, bot, set()
    app.on_response_prepare.append(add_headers)
    app.on_shutdown.append(finish)
    app.router.add_get("/", public.page)
    app.router.add_get("/app", app_page)
    app.router.add_get("/health", health)
    app.router.add_route("GET", "/api/{name:.+}", api)
    app.router.add_route("POST", "/api/{name:.+}", api)
    app.router.add_static("/static", STATIC)
    return app


async def start(sm: async_sessionmaker[AsyncSession], bot: Bot, port: int) -> web.AppRunner:
    runner = web.AppRunner(make_app(sm, bot), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", port).start()
    return runner
