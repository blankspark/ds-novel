from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

ROOT = Path(__file__).resolve().parent.parent
SESSIONS_DIR = ROOT / ".data" / "sessions"
# 会话 ID 为纯数字的雪花 ID，便于阅读与口头引用。
SESSION_ID_PATTERN = re.compile(r"^\d{1,19}$")

SNOWFLAKE_EPOCH_MS = 1_704_067_200_000  # 2024-01-01T00:00:00Z
SNOWFLAKE_NODE_BITS = 10
SNOWFLAKE_SEQUENCE_BITS = 12
SNOWFLAKE_SEQUENCE_MASK = (1 << SNOWFLAKE_SEQUENCE_BITS) - 1
SNOWFLAKE_NODE_MASK = (1 << SNOWFLAKE_NODE_BITS) - 1


class SnowflakeIdGenerator:
    """雪花算法 ID：毫秒时间戳 + 节点位 + 毫秒内序号，生成 18 位左右的纯数字。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._node = secrets.randbelow(SNOWFLAKE_NODE_MASK + 1)
        self._last_ms = 0
        self._sequence = 0

    def next_id(self) -> str:
        with self._lock:
            now = int(time.time() * 1000)
            if now <= self._last_ms:
                # 同一毫秒内或时钟回拨：序号递增，耗尽则等待下一毫秒。
                now = self._last_ms
                self._sequence = (self._sequence + 1) & SNOWFLAKE_SEQUENCE_MASK
                if self._sequence == 0:
                    now = self._wait_next_ms(self._last_ms)
            else:
                self._sequence = 0
            self._last_ms = now
            value = (
                ((now - SNOWFLAKE_EPOCH_MS) << (SNOWFLAKE_NODE_BITS + SNOWFLAKE_SEQUENCE_BITS))
                | (self._node << SNOWFLAKE_SEQUENCE_BITS)
                | self._sequence
            )
            return str(value)

    @staticmethod
    def _wait_next_ms(ms: int) -> int:
        now = int(time.time() * 1000)
        while now <= ms:
            time.sleep(0.0005)
            now = int(time.time() * 1000)
        return now


ID_GENERATOR = SnowflakeIdGenerator()


def validate_session_id(session_id: str) -> str:
    if not SESSION_ID_PATTERN.fullmatch(session_id):
        raise ValueError("invalid session id")
    return session_id


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class SessionStore:
    def __init__(self) -> None:
        SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
        self._write_lock = asyncio.Lock()

    def _path(self, session_id: str) -> Path:
        return SESSIONS_DIR / f"{validate_session_id(session_id)}.json"

    def _empty(self, session_id: str) -> dict[str, Any]:
        now = _now()
        return {
            "id": session_id,
            "title": "未命名的故事",
            "created_at": now,
            "updated_at": now,
            "status": "idle",
            "messages": [],
        }

    def _allocate_id(self) -> str:
        while True:
            session_id = ID_GENERATOR.next_id()
            if not (SESSIONS_DIR / f"{session_id}.json").exists():
                return session_id

    def exists(self, session_id: str) -> bool:
        return self._path(session_id).is_file()

    async def create(self) -> dict[str, Any]:
        async with self._write_lock:
            session = self._empty(self._allocate_id())
            self._write(session)
            return session

    def get(self, session_id: str) -> dict[str, Any]:
        path = self._path(session_id)
        if not path.exists():
            return self._empty(session_id)
        with path.open("r", encoding="utf-8") as file:
            payload = json.load(file)
        if not isinstance(payload, dict) or not isinstance(payload.get("messages"), list):
            raise ValueError(f"invalid session file: {path.name}")
        return payload

    def list(self) -> list[dict[str, Any]]:
        sessions: list[dict[str, Any]] = []
        for path in SESSIONS_DIR.glob("*.json"):
            if not SESSION_ID_PATTERN.fullmatch(path.stem):
                continue
            try:
                session = self.get(path.stem)
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            sessions.append(
                {
                    "id": session["id"],
                    "title": session["title"],
                    "created_at": session["created_at"],
                    "updated_at": session["updated_at"],
                    "status": session.get("status", "idle"),
                    "message_count": len(session["messages"]),
                }
            )
        return sorted(
            sessions,
            key=lambda item: (item["updated_at"], int(item["id"])),
            reverse=True,
        )

    def delete(self, session_id: str) -> bool:
        path = self._path(session_id)
        if not path.is_file():
            return False
        path.unlink()
        return True

    def migrate_legacy_ids(self) -> dict[str, str]:
        """把旧的 UUID 文件名改写成纯数字 ID，返回 {旧ID: 新ID} 映射。"""
        legacy: list[tuple[str, dict[str, Any]]] = []
        for path in SESSIONS_DIR.glob("*.json"):
            if SESSION_ID_PATTERN.fullmatch(path.stem):
                continue
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(payload, dict):
                continue
            payload.setdefault("title", "未命名的故事")
            payload.setdefault("created_at", _now())
            payload.setdefault("updated_at", payload["created_at"])
            payload.setdefault("status", "idle")
            if not isinstance(payload.get("messages"), list):
                payload["messages"] = []
            legacy.append((path.stem, payload))
        if not legacy:
            return {}

        legacy.sort(key=lambda item: str(item[1].get("created_at", "")))
        mapping: dict[str, str] = {}
        for old_id, payload in legacy:
            new_id = self._allocate_id()
            payload["id"] = new_id
            self._write(payload)
            SESSIONS_DIR.joinpath(f"{old_id}.json").unlink(missing_ok=True)
            mapping[old_id] = new_id
        return mapping

    async def append_user(self, session_id: str, content: str) -> dict[str, Any]:
        async with self._write_lock:
            session = self.get(session_id)
            if not session["messages"]:
                compact = " ".join(content.split())
                session["title"] = compact[:10] + ("…" if len(compact) > 10 else "")
            session["messages"].append({"role": "user", "content": content, "created_at": _now()})
            session["status"] = "streaming"
            session["updated_at"] = _now()
            self._write(session)
            return session

    async def set_title(self, session_id: str, title: str) -> None:
        async with self._write_lock:
            if not self.exists(session_id):
                return
            session = self.get(session_id)
            session["title"] = title
            self._write(session)

    async def append_assistant(self, session_id: str, content: str, reasoning: str) -> None:
        async with self._write_lock:
            session = self.get(session_id)
            session["messages"].append(
                {
                    "role": "assistant",
                    "content": content,
                    "reasoning": reasoning,
                    "created_at": _now(),
                }
            )
            session["status"] = "idle"
            session["updated_at"] = _now()
            self._write(session)

    async def mark_error(self, session_id: str, error: str) -> None:
        async with self._write_lock:
            session = self.get(session_id)
            session["status"] = "error"
            session["last_error"] = error[:500]
            session["updated_at"] = _now()
            self._write(session)

    def _write(self, session: dict[str, Any]) -> None:
        path = self._path(str(session["id"]))
        temporary = path.with_name(f"{path.name}.{os.getpid()}.{uuid4().hex}.tmp")
        with temporary.open("w", encoding="utf-8") as file:
            json.dump(session, file, ensure_ascii=False, indent=2)
            file.write("\n")
        os.replace(temporary, path)
