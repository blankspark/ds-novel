from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from langchain_core.messages import AIMessageChunk

from backend.agent import NovelAgent
from backend.config import LlmConfig
from backend.schemas import ChatRequest
from backend.sessions import SessionStore


def event(event_type: str, **payload: Any) -> str:
    return json.dumps({"type": event_type, **payload}, ensure_ascii=False, separators=(",", ":")) + "\n"


class ChatService:
    def __init__(self, config: LlmConfig, agent: NovelAgent, sessions: SessionStore) -> None:
        self.config = config
        self.agent = agent
        self.sessions = sessions
        self._session_locks: dict[str, asyncio.Lock] = {}

    async def stream(self, request: ChatRequest) -> AsyncIterator[str]:
        lock = self._session_locks.setdefault(request.session_id, asyncio.Lock())
        async with lock:
            await self.sessions.append_user(request.session_id, request.content)
            if not self.config.api_key:
                message = "尚未配置模型密钥。请在项目根目录的 .env 中填写 OPENAI_API_KEY。"
                await self.sessions.mark_error(request.session_id, message)
                yield event("error", message=message)
                return

            yield event("meta", model=self.config.model, mode=request.mode, session_id=request.session_id)
            reasoning_parts: list[str] = []
            text_parts: list[str] = []
            reasoning_active = False
            text_active = False
            tool_ids: set[str] = set()

            try:
                async for chunk in self.agent.stream(request.session_id, request.content, request.mode):
                    reasoning = extract_reasoning(chunk)
                    if reasoning:
                        if text_active:
                            yield event("text-end")
                            text_active = False
                        if not reasoning_active:
                            yield event("reasoning-start", title="思考过程")
                            reasoning_active = True
                        reasoning_parts.append(reasoning)
                        yield event("reasoning-delta", delta=reasoning)

                    text = extract_text(chunk)
                    if text:
                        if reasoning_active:
                            yield event("reasoning-end")
                            reasoning_active = False
                        if not text_active:
                            yield event("text-start")
                            text_active = True
                        text_parts.append(text)
                        yield event("text-delta", delta=text)

                    for tool_call in chunk.tool_call_chunks or []:
                        call_id = str(tool_call.get("id") or f"tool-{tool_call.get('index', 0)}")
                        tool_ids.add(call_id)
                        yield event(
                            "tool-delta",
                            id=call_id,
                            name=tool_call.get("name"),
                            arguments=tool_call.get("args"),
                        )

                if reasoning_active:
                    yield event("reasoning-end")
                if text_active:
                    yield event("text-end")
                for call_id in tool_ids:
                    yield event("tool-end", id=call_id)

                full_text = "".join(text_parts)
                full_reasoning = "".join(reasoning_parts)
                await self.sessions.append_assistant(request.session_id, full_text, full_reasoning)
                yield event("done")
            except asyncio.CancelledError:
                await self.sessions.mark_error(request.session_id, "生成已由客户端停止")
                raise
            except Exception as exc:
                message = _safe_error(exc)
                await self.sessions.mark_error(request.session_id, message)
                yield event("error", message=f"模型请求失败：{message}")


def extract_reasoning(message: AIMessageChunk) -> str:
    for source in (message.additional_kwargs, message.response_metadata):
        value = source.get("reasoning_content") or source.get("reasoning")
        if isinstance(value, str) and value:
            return value
    return ""


def extract_text(message: AIMessageChunk) -> str:
    if isinstance(message.content, str):
        return message.content
    if not isinstance(message.content, list):
        return ""
    parts: list[str] = []
    for block in message.content:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and block.get("type") in {"text", "output_text"}:
            value = block.get("text") or block.get("content")
            if isinstance(value, str):
                parts.append(value)
    return "".join(parts)


def _safe_error(exc: Exception) -> str:
    message = str(exc).strip().replace("\n", " ")
    return message[:500] or exc.__class__.__name__
