from __future__ import annotations

import asyncio
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

ROOT = Path(__file__).resolve().parent.parent
SESSIONS_DIR = ROOT / ".data" / "sessions"
SESSION_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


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
        return sorted(sessions, key=lambda item: item["updated_at"], reverse=True)

    async def append_user(self, session_id: str, content: str) -> dict[str, Any]:
        async with self._write_lock:
            session = self.get(session_id)
            if not session["messages"]:
                compact = " ".join(content.split())
                session["title"] = compact[:32] + ("…" if len(compact) > 32 else "")
            session["messages"].append({"role": "user", "content": content, "created_at": _now()})
            session["status"] = "streaming"
            session["updated_at"] = _now()
            self._write(session)
            return session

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
