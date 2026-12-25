"""Dates, times and money for Ethiopian and international readers."""

from datetime import date, datetime

from app.config import config

WEEKDAYS = {
    "en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
    "am": ["ሰኞ", "ማክሰኞ", "ረቡዕ", "ሐሙስ", "ዓርብ", "ቅዳሜ", "እሑድ"],
    "om": ["Wiixata", "Kibxata", "Roobii", "Kamisa", "Jimaata", "Sanbata", "Dilbata"],
}
MONTHS = {
    "en": "January February March April May June July August September October November December".split(),
    "am": "ጃንዩወሪ ፌብሩወሪ ማርች ኤፕሪል ሜይ ጁን ጁላይ ኦገስት ሴፕቴምበር ኦክቶበር ኖቬምበር ዲሴምበር".split(),
    "om": "Amajjii Guraandhala Bitootessa Ebla Caamsaa Waxabajjii Adoolessa Hagayya Fulbaana Onkoloolessa Sadaasa Muddee".split(),
}
ETHIOPIAN_MONTHS = {
    "en": "Meskerem Tikimt Hidar Tahsas Tir Yekatit Megabit Miyazya Ginbot Sene Hamle Nehase Pagume".split(),
    "am": "መስከረም ጥቅምት ኅዳር ታኅሣሥ ጥር የካቲት መጋቢት ሚያዝያ ግንቦት ሰኔ ሐምሌ ነሐሴ ጳጉሜን".split(),
    "om": "Fulbaana Onkoloolessa Sadaasa Muddee Amajjii Guraandhala Bitootessa Ebla Caamsaa Waxabajjii Adoolessa Hagayya Qaammee".split(),
}


def to_ethiopian(d: date) -> tuple[int, int, int]:
    """Return (year, month, day) in the Ethiopian calendar."""
    days = d.toordinal() + 1721425 - 1723856
    cycle, r = divmod(days, 1461)
    n = r % 365 + 365 * (r // 1460)
    year = 4 * cycle + r // 365 - r // 1460
    return year, n // 30 + 1, n % 30 + 1


def from_ethiopian(year: int, month: int, day: int) -> date:
    """The reverse. Raises ValueError for a day that does not exist."""
    found = date.fromordinal(1723856 - 1721425 + 365 * year + year // 4 + 30 * (month - 1) + day - 1)
    if to_ethiopian(found) != (year, month, day):
        raise ValueError("no such day")
    return found


def from_calendar(calendar: str, year: int, month: int, day: int) -> date:
    return from_ethiopian(year, month, day) if calendar == "ethiopian" else date(year, month, day)


def format_short(lang: str, calendar: str, d: date) -> str:
    """Day and month only, for small places such as a chart."""
    if calendar == "ethiopian":
        _, month, day = to_ethiopian(d)
        name = ETHIOPIAN_MONTHS[lang][month - 1]
    else:
        month, day, name = d.month, d.day, MONTHS[lang][d.month - 1]
    name = name if lang == "am" else name[:3]
    return f"{day} {name}" if lang == "en" else f"{name} {day}"


def format_date(lang: str, calendar: str, d: date) -> str:
    if calendar == "ethiopian":
        year, month, day = to_ethiopian(d)
        name = ETHIOPIAN_MONTHS[lang][month - 1]
    else:
        year, month, day = d.year, d.month, d.day
        name = MONTHS[lang][month - 1]
    text = f"{name} {day}, {year}" if lang != "en" else f"{day} {name} {year}"
    return f"{WEEKDAYS[lang][d.weekday()]} {text}"


def day_part(minute: int) -> str:
    return "morning" if 360 <= minute < 720 else "afternoon" if 720 <= minute < 1020 else "evening"


def clock_digits(calendar: str, minute: int) -> str:
    """12-hour time. The Ethiopian clock counts from 6 in the morning."""
    hour = minute // 60 - (6 if calendar == "ethiopian" else 0)
    return f"{hour % 12 or 12}:{minute % 60:02d}"


def local(dt: datetime) -> datetime:
    return dt.astimezone(config().tz)


def format_money(santim: int) -> str:
    birr, rest = divmod(abs(santim), 100)
    sign = "-" if santim < 0 else ""
    return f"{sign}{birr:,}" + (f".{rest:02d}" if rest else "")


def parse_money(text: str) -> int | None:
    """'350' or '350.50' birr to santim, or None when it is not an amount."""
    from decimal import Decimal, InvalidOperation

    try:
        value = Decimal(text.strip().replace(",", "")) * 100
        return int(value) if value == int(value) and abs(value) < 10**9 else None
    except (InvalidOperation, ValueError, OverflowError):
        return None
