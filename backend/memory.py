from __future__ import annotations

from pathlib import Path

import aiosqlite
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / ".data"
CHECKPOINT_PATH = DATA_DIR / "checkpoints.sqlite"


class CheckpointManager:
    def __init__(self) -> None:
        self.connection: aiosqlite.Connection | None = None
        self.saver: AsyncSqliteSaver | None = None

    async def open(self) -> AsyncSqliteSaver:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.connection = await aiosqlite.connect(str(CHECKPOINT_PATH), timeout=15)
        self.saver = AsyncSqliteSaver(self.connection)
        await self.saver.setup()
        return self.saver

    async def rename_threads(self, mapping: dict[str, str]) -> None:
        """会话 ID 迁移时同步改写 checkpoint 中的 thread_id。"""
        if not mapping or self.connection is None:
            return
        for old_id, new_id in mapping.items():
            for table in ("checkpoints", "writes"):
                await self.connection.execute(
                    f"UPDATE {table} SET thread_id = ? WHERE thread_id = ?",
                    (new_id, old_id),
                )
        await self.connection.commit()

    async def close(self) -> None:
        if self.connection is not None:
            await self.connection.close()
        self.connection = None
        self.saver = None
