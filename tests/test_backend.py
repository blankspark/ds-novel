import asyncio

import aiosqlite
from fastapi.testclient import TestClient
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from backend import sessions as sessions_module
from backend.agent import NovelAgent
from backend.app import app
from backend.config import load_llm_config
from backend.llm import event, extract_reasoning
from backend.prompt_loader import SYSTEM_PROMPT_PATH, load_system_prompt
from backend.sessions import SessionStore


def test_health_reports_model_configuration() -> None:
    with TestClient(app) as client:
        response = client.get("/api/health")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"
        assert response.json()["persistence"] == "sqlite-checkpoint + json-sessions"


def test_frontend_is_served_by_same_app() -> None:
    response = TestClient(app).get("/")
    assert response.status_code == 200
    assert "叙光" in response.text


def test_event_is_unicode_ndjson() -> None:
    encoded = event("text-delta", delta="一场雨")
    assert encoded.endswith("\n")
    assert "一场雨" in encoded


def test_prompt_contains_mode_specific_guidance() -> None:
    prompt = load_system_prompt("continue")
    assert "续写" in prompt
    assert "叙事" in prompt
    assert "叙光" in prompt
    custom = SYSTEM_PROMPT_PATH.read_text(encoding="utf-8").strip()
    if custom:
        assert prompt.endswith(custom)


def test_model_is_loaded_from_json_config() -> None:
    config = load_llm_config()
    assert config.model
    assert config.max_tokens > 0


def test_chat_rejects_empty_messages() -> None:
    response = TestClient(app).post(
        "/api/chat",
        json={"session_id": "session-test", "content": "", "mode": "draft"},
    )
    assert response.status_code == 422


def test_reasoning_content_is_not_truncated() -> None:
    reasoning = "思考" * 10_000
    message = AIMessageChunk(content="", additional_kwargs={"reasoning_content": reasoning})
    assert extract_reasoning(message) == reasoning


def test_session_history_is_written_as_json(tmp_path, monkeypatch) -> None:
    session_dir = tmp_path / "sessions"
    monkeypatch.setattr(sessions_module, "SESSIONS_DIR", session_dir)
    store = SessionStore()

    async def write_history() -> None:
        await store.append_user("story-1", "第一句话")
        await store.append_assistant("story-1", "正文", "完整思考")

    asyncio.run(write_history())
    session = store.get("story-1")
    assert session_dir.joinpath("story-1.json").is_file()
    assert session["messages"][1]["reasoning"] == "完整思考"


class FakeChatModel(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "checkpoint-test"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="reply"))])

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        yield ChatGenerationChunk(message=AIMessageChunk(content="re"))
        yield ChatGenerationChunk(message=AIMessageChunk(content="ply"))


def test_sqlite_checkpoint_carries_conversation_context() -> None:
    async def run_two_turns() -> int:
        connection = await aiosqlite.connect(":memory:")
        saver = AsyncSqliteSaver(connection)
        await saver.setup()
        agent = NovelAgent(FakeChatModel(), saver)
        _ = [chunk async for chunk in agent.stream("thread-1", "first", "draft")]
        _ = [chunk async for chunk in agent.stream("thread-1", "second", "continue")]
        checkpoint = await saver.aget({"configurable": {"thread_id": "thread-1"}})
        await connection.close()
        return len(checkpoint["channel_values"]["messages"])

    assert asyncio.run(run_two_turns()) == 4
