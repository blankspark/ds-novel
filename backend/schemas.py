from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from backend.sessions import SESSION_ID_PATTERN


class ChatRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)
    content: str = Field(min_length=1, max_length=100_000)
    mode: Literal["draft", "brainstorm", "continue", "revise"] = "draft"

    @field_validator("session_id")
    @classmethod
    def valid_session_id(cls, value: str) -> str:
        if not SESSION_ID_PATTERN.fullmatch(value):
            raise ValueError("session_id may only contain letters, numbers, underscore, and hyphen")
        return value

    @field_validator("content")
    @classmethod
    def content_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("content cannot be blank")
        return value
