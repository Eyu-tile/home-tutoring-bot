import json
import re
import string
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import formats, i18n
from app.bot import router  # noqa: F401
from app.bot.ctx import STEPS
from app.models import OfferStatus
from app.services.catalog import LISTS
from app.services.core import DEFAULTS

CODE = "\n".join(p.read_text("utf-8") for p in Path("app").rglob("*.py"))


def fields(text):
    return {f for _, f, _, _ in string.Formatter().parse(text) if f}


def test_every_language_has_every_text_people_see():
    for lang in ("am", "om"):
        expected = {k for k in i18n.TEXTS["en"] if not k.startswith("staff.")}
        assert set(i18n.TEXTS[lang]) == expected


def test_translations_use_the_same_values():
    for lang in ("am", "om"):
        for key, text in i18n.TEXTS[lang].items():
            assert fields(text) == fields(i18n.TEXTS["en"][key]), (lang, key)
            assert re.findall(r"</?\w+>", text) == re.findall(r"</?\w+>", i18n.TEXTS["en"][key]), (lang, key)


def test_every_key_in_the_code_exists():
    prefixes = {k.split(".")[0] for k in i18n.TEXTS["en"]}
    used = set(re.findall(r'"([a-z_]+\.[a-z_.]+[a-z_])"', CODE))
    steps = {name for name, _ in STEPS}
    unknown = {k for k in used if k.split(".")[0] in prefixes and k not in i18n.TEXTS["en"] and k not in steps}
    assert unknown <= {"tutors.user_id", "requests.id", "lessons.id", "invoices.id", "children.id"}
    assert all(f"staff.rule.{k}" in i18n.TEXTS["en"] for k in DEFAULTS)


def test_every_key_in_the_pages_exists():
    pages = {p.name: p.read_text("utf-8") for p in Path("app/web/static").glob("*.js")}
    every = "\n".join(pages.values())
    used = set(re.findall(r'"((?:web|btn|problem)\.[a-z_.0-9]*[a-z_0-9])"', every))
    used |= {f"staff.web.{k}" for k in re.findall(r'\bw\("([a-z_.]*[a-z])"', pages["staff.js"])}
    used |= {f"staff.web.{k}" for a, b in re.findall(r'\bw\([^()"]*\? "([a-z_]+)" : "([a-z_]+)"', pages["staff.js"]) for k in (a, b)}
    built = {
        "step_": ["opened", "checked", "registered", "requested", "paid"], "offer_": list(OfferStatus), "tutor_": ["approved", "pending", "suspended"],
        "list_": list(LISTS), "add_": list(LISTS), "empty_": list(LISTS), "invite_": ["coordinator", "admin"],
    }
    used |= {f"staff.web.{k}{v}" for k, values in built.items() for v in values}
    used |= {f"staff.web.{k}{end}" for k in ("prices", "rules", "lists", "team", "reject", "suspend", "count_lesson", "credit_lesson", "close_problem")
             for end in ("", "_text")}
    assert len(used) > 250
    assert not used - set(i18n.TEXTS["en"])


def test_ethiopian_dates_go_both_ways():
    for n in range(date(2023, 1, 1).toordinal(), date(2032, 1, 1).toordinal()):
        assert formats.from_ethiopian(*formats.to_ethiopian(date.fromordinal(n))) == date.fromordinal(n)
    with pytest.raises(ValueError):
        formats.from_ethiopian(2019, 13, 7)


def test_no_text_in_the_code():
    assert not re.findall(r'\.say\("[A-Za-z]{3}', CODE)


@pytest.mark.parametrize("day, expected", [
    (date(2024, 9, 11), (2017, 1, 1)), (date(2023, 9, 12), (2016, 1, 1)), (date(2023, 9, 11), (2015, 13, 6)),
    (date(2025, 1, 7), (2017, 4, 29)), (date(2027, 1, 1), (2019, 4, 23)), (date(2000, 1, 1), (1992, 4, 22))])
def test_ethiopian_dates(day, expected):
    assert formats.to_ethiopian(day) == expected


@pytest.mark.parametrize("minute, ethiopian, international", [
    (9 * 60, "3:00", "9:00"), (6 * 60, "12:00", "6:00"), (12 * 60, "6:00", "12:00"), (15 * 60 + 30, "9:30", "3:30"), (18 * 60, "12:00", "6:00")])
def test_clock(minute, ethiopian, international):
    assert formats.clock_digits("ethiopian", minute) == ethiopian
    assert formats.clock_digits("international", minute) == international


def test_money():
    assert formats.format_money(123450) == "1,234.50"
    assert formats.parse_money("1,234.50") == 123450
    for bad in ("abc", "", "1.234", "nan", "inf", "1e99"):
        assert formats.parse_money(bad) is None


def test_values_are_escaped_and_survive_storage():
    reader = SimpleNamespace(language="en", calendar="international")
    value = json.loads(json.dumps(i18n.word("children.line", name="<b>{x}", grade=i18n.names({"en": "G5", "am": "", "om": ""}))))
    assert i18n.render(reader, value) == "• &lt;b&gt;{x}, G5"
