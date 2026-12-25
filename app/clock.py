"""One place for the current time, so tests can move it."""

from datetime import UTC, date, datetime

from app.config import config


def now() -> datetime:
    return datetime.now(UTC)


def today() -> date:
    return now().astimezone(config().tz).date()
