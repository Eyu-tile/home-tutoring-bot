"""Keeps half-finished forms in the database."""

from collections.abc import Mapping
from typing import Any

from aiogram.fsm.state import State
from aiogram.fsm.storage.base import BaseStorage, StorageKey
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import FsmState


class PostgresStorage(BaseStorage):
    def __init__(self, sm: async_sessionmaker[AsyncSession]):
        self.sm = sm

    @staticmethod
    def _key(key: StorageKey) -> str:
        return f"{key.bot_id}:{key.chat_id}:{key.user_id}"

    async def _save(self, key: StorageKey, **values) -> None:
        row = {"state": None, "data": {}, **values}
        async with self.sm.begin() as s:
            await s.execute(insert(FsmState).values(key=self._key(key), **row)
                            .on_conflict_do_update(index_elements=["key"], set_=values))

    async def _load(self, key: StorageKey) -> FsmState | None:
        async with self.sm() as s:
            return await s.get(FsmState, self._key(key))

    async def set_state(self, key: StorageKey, state: str | State | None = None) -> None:
        await self._save(key, state=state.state if isinstance(state, State) else state)

    async def get_state(self, key: StorageKey) -> str | None:
        row = await self._load(key)
        return row.state if row else None

    async def set_data(self, key: StorageKey, data: Mapping[str, Any]) -> None:
        await self._save(key, data=dict(data))

    async def get_data(self, key: StorageKey) -> dict[str, Any]:
        row = await self._load(key)
        return dict(row.data) if row else {}

    async def close(self) -> None:
        pass
