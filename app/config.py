import re
from functools import lru_cache
from zoneinfo import ZoneInfo

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Config(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", populate_by_name=True)

    bot_token: str = ""
    admin_ids: str = ""
    database_url: str = "postgresql+asyncpg://tutoring:tutoring@localhost:5432/tutoring"
    timezone: str = "Africa/Addis_Ababa"
    # Public https address of the dashboards. Render sets the second name by itself.
    web_url: str = Field("", validation_alias=AliasChoices("web_url", "render_external_url"))
    port: int = 8080

    @field_validator("database_url")
    @classmethod
    def use_asyncpg(cls, value: str) -> str:
        """Hosts hand out postgres:// addresses; the app needs the driver named."""
        return re.sub(r"^postgres(ql)?://", "postgresql+asyncpg://", value)

    @property
    def app_url(self) -> str:
        """Where the dashboards open, or nothing: Telegram accepts https only."""
        url = self.web_url.rstrip("/")
        return f"{url}/app" if url.startswith("https://") else ""

    @property
    def admins(self) -> set[int]:
        return {int(x) for x in self.admin_ids.split(",") if x.strip()}

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


@lru_cache
def config() -> Config:
    return Config()
