"""The public page: what we do, real prices, and a link to the bot. Works without JavaScript."""

from html import escape
from pathlib import Path
from string import Template
from types import SimpleNamespace

from aiohttp import web
from sqlalchemy import select

from app import i18n
from app.models import Grade, Subject
from app.services import billing

TEMPLATE = Template((Path(__file__).parent / "static" / "public.html").read_text("utf-8"))
CAP = (Path(__file__).parent / "static" / "cap.svg").read_text("utf-8")


async def page(request: web.Request) -> web.Response:
    from app.web.server import BOT, SM

    lang = request.query.get("lang", "en")
    lang = lang if lang in i18n.LANGUAGES else "en"
    reader = SimpleNamespace(language=lang, calendar="international" if lang == "en" else "ethiopian")

    def t(key: str, **params) -> str:
        return i18n.t(reader, key, **params)

    async with request.app[SM]() as s:
        table, amounts = await price_table(s, reader)
    me = await request.app[BOT].me()
    steps = "".join(f"<li><strong>{t(f'web.public.step{n}')}</strong><span>{t(f'web.public.step{n}_text')}</span></li>" for n in range(1, 5))
    languages = "".join(f'<a href="/?lang={code}" lang="{code}"{" aria-current=page" if code == lang else ""}>{name}</a>'
                        for code, name in i18n.LANGUAGE_NAMES.items())
    lowest = f"""<div class="from"><span>{t("web.public.from")}</span><strong>{i18n.render(reader, i18n.money(min(amounts)))}</strong>
<span class="soft">{t("web.public.fixed")}</span></div>""" if amounts else ""
    texts = {k: t(f"web.public.{k}") for k in (
        "title", "learn", "at_home", "intro", "steps", "prices", "how", "languages", "sample", "sample_topic", "sample_score",
        "sample_note", "find", "join", "open")}
    body = TEMPLATE.substitute(
        texts, lang=lang, brand=escape(me.first_name), bot=f"https://t.me/{me.username}", cap=CAP, step_list=steps, language_links=languages,
        lowest=lowest, price_table=table or f"<p>{t('web.public.no_prices')}</p>",
        understanding=f"{t('web.understanding')}: {t('web.of_five', n=4)}", homework=t("homework.done"), last_homework=t("web.last_homework"))
    return web.Response(text=body, content_type="text/html", headers={"Cache-Control": "public, max-age=300"})


async def price_table(s, reader) -> tuple[str, list[int]]:
    grades = (await s.scalars(select(Grade).where(Grade.active).order_by(Grade.position))).all()
    subjects = (await s.scalars(select(Subject).where(Subject.active).order_by(Subject.id))).all()
    prices = {(g.id, x.id): await billing.current_price(s, g.id, x.id) for g in grades for x in subjects}
    amounts = [x for x in prices.values() if x]
    if not amounts:
        return "", []
    subjects = [x for x in subjects if any(prices[g.id, x.id] for g in grades)]
    grades = [g for g in grades if any(prices[g.id, x.id] for x in subjects)]

    def name(x) -> str:
        return i18n.render(reader, i18n.names(x.names))

    head = "".join(f'<th scope="col">{name(x)}</th>' for x in subjects)
    rows = "".join(f'<tr><th scope="row">{name(g)}</th>' + "".join(
        f"<td>{i18n.render(reader, i18n.money(prices[g.id, x.id])) if prices[g.id, x.id] else '–'}</td>" for x in subjects) + "</tr>" for g in grades)
    return f'<div class="scroll"><table class="table"><thead><tr><td></td>{head}</tr></thead><tbody>{rows}</tbody></table></div>', amounts
