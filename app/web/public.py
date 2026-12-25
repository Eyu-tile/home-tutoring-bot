"""The public page: what we do, real prices, and a link to the bot. Works without JavaScript."""

from html import escape
from pathlib import Path
from string import Template
from types import SimpleNamespace

from aiohttp import web
from sqlalchemy import select

from app import i18n
from app.models import Grade, Subject
from app.services import billing, growth
from app.services.core import int_setting

TEMPLATE = Template((Path(__file__).parent / "static" / "public.html").read_text("utf-8"))
STEPS = (("sky", "phone"), ("rose", "badge"), ("lime", "coins"), ("sun", "clock"))


def icon(path: str) -> str:
    return f'<svg class="icon" aria-hidden="true" viewBox="0 0 24 24"><path d="{path}"/></svg>'


ICONS = {
    "icon_list": icon("M9 6h11M9 12h11M9 18h11M4.5 6h.1M4.5 12h.1M4.5 18h.1"),
    "icon_wallet": icon("M18 8V5H6.5a2.5 2.5 0 0 0 0 5H20v9.5H6.5A2.5 2.5 0 0 1 4 17V7.5M16 14.7h.1"),
    "icon_question": icon("M8.5 9a3.5 3.5 0 1 1 5 3.2c-1 .5-1.5 1.2-1.5 2.3M12 18.5h.1"),
}


async def page(request: web.Request) -> web.Response:
    from app.web.server import BOT, SM

    lang = request.query.get("lang", "en")
    lang = lang if lang in i18n.LANGUAGES else "en"
    reader = SimpleNamespace(language=lang, calendar="international" if lang == "en" else "ethiopian")

    def t(key: str, **params) -> str:
        return i18n.t(reader, key, **params)

    async with request.app[SM]() as s:
        picker, amounts = await price_picker(s, reader)
        discount = await int_setting(s, "sibling_discount_percent")
        has_check = bool(await growth.available_checks(s))
    me = await request.app[BOT].me()
    steps = "".join(f"""<li class="{colour}"><strong>{t(f"web.public.step{n}")}</strong><span>{t(f"web.public.step{n}_text")}</span>
<img class="art" src="/static/art/{picture}.webp" loading="lazy" alt=""></li>""" for n, (colour, picture) in enumerate(STEPS, 1))
    languages = "".join(f'<a href="/?lang={code}" lang="{code}"{" aria-current=page" if code == lang else ""}>{name}</a>'
                        for code, name in i18n.LANGUAGE_NAMES.items())
    lowest = f"""<a class="glass from" href="#prices"><span>{t("web.public.from")}<strong>{i18n.render(reader, i18n.money(min(amounts)))}</strong></span>
<i>{icon("M12 4v16M6 14l6 6 6-6")}</i></a>""" if amounts else ""
    facts = "".join(f"<li>{icon('M5 12.5l4.5 4.5L19 7')}<strong>{t(f'web.public.trust{n}')}</strong><span>{t(f'web.public.trust{n}_text')}</span></li>" for n in range(1, 5))
    questions = "".join(f"<details><summary>{t(f'web.public.q{n}')}{icon('M12 5v14M5 12h14')}</summary><p>{t(f'web.public.a{n}')}</p></details>" for n in range(1, 7))
    siblings = f"""<div class="siblings lime"><strong>{discount}%</strong><p><b>{t("web.public.siblings")}</b>
<span>{t("web.public.siblings_text", percent=discount)}</span></p></div>""" if amounts and discount else ""
    # Offered only while the bot has enough approved questions.
    check = f"""<section class="offer rose"><h2>{t("web.public.check")}</h2><p>{t("web.public.check_text")}</p>
<a class="btn main" href="https://t.me/{me.username}?start=check">{t("web.public.check_start")}</a>
<img class="art" src="/static/art/cup.webp" loading="lazy" alt=""></section>""" if has_check else ""
    texts = {k: t(f"web.public.{k}") for k in (
        "title", "learn", "at_home", "intro", "steps", "prices", "how", "sample", "sample_topic", "sample_score",
        "sample_note", "find", "join", "trust", "replace", "replace_text", "questions", "last", "last_text", "join_text")}
    body = TEMPLATE.substitute(
        texts, **ICONS, lang=lang, brand=escape(me.first_name), bot=f"https://t.me/{me.username}", step_list=steps, language_links=languages,
        lowest=lowest, facts=facts, question_list=questions, siblings=siblings, check=check, price_picker=picker or f"<p>{t('web.public.no_prices')}</p>",
        understanding=f"{t('web.understanding')}: {t('web.of_five', n=4)}", homework=t("homework.done"), last_homework=t("web.last_homework"))
    return web.Response(text=body, content_type="text/html", headers={"Cache-Control": "public, max-age=300"})


async def price_picker(s, reader) -> tuple[str, list[int]]:
    """A button for each grade, and that grade's subjects with their prices. Plain CSS does the switching."""
    grades = (await s.scalars(select(Grade).where(Grade.active).order_by(Grade.position))).all()
    subjects = (await s.scalars(select(Subject).where(Subject.active).order_by(Subject.id))).all()
    prices = {(g.id, x.id): await billing.current_price(s, g.id, x.id) for g in grades for x in subjects}
    grades = [g for g in grades if any(prices[g.id, x.id] for x in subjects)]
    if not grades:
        return "", []

    def name(x) -> str:
        return i18n.render(reader, i18n.names(x.names))

    unit = i18n.t(reader, "web.price")
    inputs = "".join(f'<input type="radio" name="grade" id="g{g.id}"{" checked" if g is grades[0] else ""}>' for g in grades)
    labels = "".join(f'<label for="g{g.id}">{name(g)}</label>' for g in grades)
    lists = "".join(f'<ul id="p{g.id}">' + "".join(
        f"<li><strong>{name(x)}</strong><b>{i18n.render(reader, i18n.money(prices[g.id, x.id]))}</b><span>{unit}</span></li>"
        for x in subjects if prices[g.id, x.id]) + "</ul>" for g in grades)

    def rule(state: str, target: str, style: str) -> str:
        return ",".join(f"#g{g.id}:{state}~{target.format(g.id)}" for g in grades) + "{" + style + "}"

    css = (rule("checked", "#p{}", "display:flex") + rule("checked", "div [for=g{}]", "background:var(--leaf);border-color:var(--ink)")
           + rule("focus-visible", "div [for=g{}]", "outline:3px solid var(--green);outline-offset:3px"))
    return (f'<style>{css}</style><fieldset class="grades"><legend>{i18n.t(reader, "web.public.pick_grade")}</legend>{inputs}<div>{labels}</div>{lists}</fieldset>',
            [x for x in prices.values() if x])
