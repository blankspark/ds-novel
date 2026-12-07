from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from langchain_core.messages import AIMessageChunk, HumanMessage, SystemMessage

from backend.agent import NovelAgent
from backend.config import LlmConfig
from backend.schemas import ChatRequest
from backend.sessions import SessionStore

TITLE_SYSTEM_PROMPT = (
    "你是中文小说编辑，负责为对话拟标题。"
    "请根据作者的第一条创作需求，概括一个不超过20个汉字的中文标题。"
    "只输出标题本身：不要书名号、引号、句号或换行，也不要任何解释。"
)
TITLE_MAX_CHARS = 20
TITLE_INPUT_CHARS = 2000
TITLE_TIMEOUT_SECONDS = 20
TITLE_WAIT_SECONDS = 3


def clean_title(raw: str) -> str:
    title = " ".join(str(raw).split())
    for prefix in ("标题：", "标题:", "题目：", "题目:", "Title:", "title:"):
        if title.startswith(prefix):
            title = title[len(prefix) :].strip()
    title = title.rstrip("。.,，!！?？;；")
    title = title.strip("《》【】\"'“”‘’「」")
    title = title.rstrip("。.,，!！?？;；")
    return title[:TITLE_MAX_CHARS]


def event(event_type: str, **payload: Any) -> str:
    return json.dumps({"type": event_type, **payload}, ensure_ascii=False, separators=(",", ":")) + "\n"


class ChatService:
    def __init__(self, config: LlmConfig, agent: NovelAgent, sessions: SessionStore) -> None:
        self.config = config
        self.agent = agent
        self.sessions = sessions
        self._session_locks: dict[str, asyncio.Lock] = {}

    def is_streaming(self, session_id: str) -> bool:
        lock = self._session_locks.get(session_id)
        return bool(lock and lock.locked())

    async def stream(self, request: ChatRequest) -> AsyncIterator[str]:
        lock = self._session_locks.setdefault(request.session_id, asyncio.Lock())
        async with lock:
            first_turn = not self.sessions.get(request.session_id)["messages"]
            await self.sessions.append_user(request.session_id, request.content)
            if not self.config.api_key:
                message = "尚未配置模型密钥。请在项目根目录的 .env 中填写 OPENAI_API_KEY。"
                await self.sessions.mark_error(request.session_id, message)
                yield event("error", message=message)
                return

            title_task = (
                asyncio.create_task(self._generate_title(request.session_id, request.content))
                if first_turn
                else None
            )

            yield event("meta", model=self.config.model, mode=request.mode, session_id=request.session_id)
            reasoning_parts: list[str] = []
            text_parts: list[str] = []
            reasoning_active = False
            text_active = False
            tool_ids: set[str] = set()

            try:
                async for chunk in self.agent.stream(request.session_id, request.content, request.mode):
                    if title_task is not None and title_task.done():
                        title = title_task.result()
                        title_task = None
                        if title:
                            yield event("title", session_id=request.session_id, title=title)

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

                if title_task is not None:
                    title = await self._settle_title(title_task)
                    title_task = None
                    if title:
                        yield event("title", session_id=request.session_id, title=title)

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

    async def _generate_title(self, session_id: str, content: str) -> str:
        """首轮对话后生成 20 字以内的标题；失败时保留会话中已有的短标题兜底。"""
        try:
            response = await asyncio.wait_for(
                self.agent.model.ainvoke(
                    [
                        SystemMessage(content=TITLE_SYSTEM_PROMPT),
                        HumanMessage(content=content[:TITLE_INPUT_CHARS]),
                    ]
                ),
                timeout=TITLE_TIMEOUT_SECONDS,
            )
            title = clean_title(extract_text(response))
            if not title:
                return ""
            await self.sessions.set_title(session_id, title)
        except Exception:
            return ""
        return title

    @staticmethod
    async def _settle_title(task: asyncio.Task[str]) -> str:
        try:
            return await asyncio.wait_for(asyncio.shield(task), timeout=TITLE_WAIT_SECONDS)
        except TimeoutError:
            return ""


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
