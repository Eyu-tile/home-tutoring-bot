"""Translations. No text a person reads is written in the code: it lives in app/locales.

Values passed to t() are escaped, so names and comments cannot break the message format.
Tagged values (date(), money(), ...) are plain JSON: they are stored with a notification and
turned into words only when it is sent, in the reader's own language and calendar.
"""

import json
import logging
from datetime import date as Date
from datetime import datetime
from html import escape
from pathlib import Path

from app import formats

log = logging.getLogger(__name__)
LANGUAGES = ("am", "om", "en")
LANGUAGE_NAMES = {"am": "አማርኛ", "om": "Afaan Oromoo", "en": "English"}
_dir = Path(__file__).parent / "locales"
TEXTS = {lang: json.loads((_dir / f"{lang}.json").read_text("utf-8")) for lang in LANGUAGES}


def date(value: Date) -> dict:
    return {"_": "date", "v": value.isoformat()}


def short(value: Date) -> dict:
    return {"_": "short", "v": value.isoformat()}


def when(value: datetime) -> dict:
    return {"_": "when", "v": value.isoformat()}


def money(value: int) -> dict:
    return {"_": "money", "v": value}


def names(value: dict) -> dict:
    return {"_": "names", "v": value}


def word(key: str, **params) -> dict:
    return {"_": "word", "v": key, "p": params}


def slots(value: list) -> dict:
    return {"_": "slots", "v": value}


def free_times(value: list) -> dict:
    """When a tutor is free, from and until, with days that share the same hours together."""
    return {"_": "free", "v": value}


def join(items: list, sep: str = ", ") -> dict:
    return {"_": "join", "v": items, "s": sep}


def clock(value: int) -> dict:
    return {"_": "clock", "v": value}


def lang_of(reader) -> str:
    return getattr(reader, "language", None) or "en"


def render(reader, value) -> str:
    if not isinstance(value, dict):
        return "" if value is None else escape(str(value), quote=False)
    lang, cal, v = lang_of(reader), reader.calendar or "international", value["v"]
    match value["_"]:
        case "date":
            return formats.format_date(lang, cal, Date.fromisoformat(v))
        case "short":
            return formats.format_short(lang, cal, Date.fromisoformat(v))
        case "when":
            dt = formats.local(datetime.fromisoformat(v))
            time = render(reader, clock(dt.hour * 60 + dt.minute))
            return f"{formats.format_date(lang, cal, dt.date())}, {time}"
        case "clock":
            return t(reader, f"time.{formats.day_part(v)}", time=formats.clock_digits(cal, v))
        case "money":
            return t(reader, "money", amount=formats.format_money(v))
        case "names":
            return escape(v.get(lang) or v["en"], quote=False)
        case "word":
            return t(reader, v, **value["p"])
        case "slots":
            return "; ".join(f"{formats.WEEKDAYS[lang][d]} {render(reader, clock(s))}" for d, s, _ in v)
        case "free":
            days = {}
            for d, s, e in sorted(v):
                days.setdefault((s, e), []).append(formats.WEEKDAYS[lang][d])
            return "; ".join(f"{', '.join(names)} {render(reader, clock(s))} – {render(reader, clock(e))}" for (s, e), names in days.items())
        case "join":
            return value["s"].join(render(reader, x) for x in v)
    raise ValueError(f"unknown value {value!r}")


def t(reader, key: str, **params) -> str:
    lang = lang_of(reader)
    text = TEXTS[lang].get(key)
    if text is None:
        # Staff screens are English only for now; anything else here is a gap to fill.
        if not key.startswith("staff."):
            log.warning("missing translation %s in %s", key, lang)
        text = TEXTS["en"][key]
    return text.format(**{k: render(reader, v) for k, v in params.items()}) if params else text
