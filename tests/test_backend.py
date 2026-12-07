import asyncio
import json
import os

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
from backend.llm import ChatService, clean_title, event, extract_reasoning
from backend.prompt_loader import SYSTEM_PROMPT_PATH, load_system_prompt
from backend.schemas import ChatRequest
from backend.sessions import SessionStore


def login(client: TestClient) -> TestClient:
    response = client.post(
        "/api/login",
        json={"username": "admin", "password": os.getenv("APP_PASSWORD", "armin")},
    )
    assert response.status_code == 200
    return client


def test_api_requires_login() -> None:
    client = TestClient(app)
    assert client.get("/api/sessions").status_code == 401
    assert client.get("/api/auth/me").status_code == 401
    assert client.delete("/api/sessions/1").status_code == 401


def test_login_rejects_wrong_password() -> None:
    client = TestClient(app)
    response = client.post("/api/login", json={"username": "admin", "password": "wrong-password"})
    assert response.status_code == 401


def test_login_and_logout_flow() -> None:
    client = login(TestClient(app))
    assert client.get("/api/auth/me").json()["user"] == "admin"
    assert client.get("/api/sessions").status_code == 200
    client.post("/api/logout")
    assert client.get("/api/sessions").status_code == 401


def test_pwa_manifest_and_service_worker_are_served() -> None:
    client = TestClient(app)
    manifest = client.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    assert "manifest+json" in manifest.headers["content-type"]
    assert manifest.json()["start_url"] == "/"
    worker = client.get("/sw.js")
    assert worker.status_code == 200
    assert worker.headers["service-worker-allowed"] == "/"
    icon = client.get("/assets/icons/icon-192.png")
    assert icon.status_code == 200
    assert icon.headers["content-type"] == "image/png"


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


def test_static_assets_are_not_cached() -> None:
    response = TestClient(app).get("/assets/app.js")
    assert response.status_code == 200
    assert "no-store" in response.headers["cache-control"]


def test_index_is_not_cached() -> None:
    response = TestClient(app).get("/")
    assert "no-store" in response.headers["cache-control"]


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
    client = login(TestClient(app))
    response = client.post(
        "/api/chat",
        json={"session_id": "1", "content": "", "mode": "draft"},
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
        await store.append_user("1", "第一句话")
        await store.append_assistant("1", "正文", "完整思考")

    asyncio.run(write_history())
    session = store.get("1")
    assert session_dir.joinpath("1.json").is_file()
    assert session["messages"][1]["reasoning"] == "完整思考"


def test_new_session_ids_are_snowflake_numbers(tmp_path, monkeypatch) -> None:
    session_dir = tmp_path / "sessions"
    monkeypatch.setattr(sessions_module, "SESSIONS_DIR", session_dir)
    store = SessionStore()

    async def create_two() -> tuple[dict, dict]:
        return await store.create(), await store.create()

    first, second = asyncio.run(create_two())
    assert first["id"].isdigit()
    assert 17 <= len(first["id"]) <= 19
    assert first["id"] != second["id"]
    assert int(second["id"]) > int(first["id"])
    assert session_dir.joinpath(f"{first['id']}.json").is_file()
    assert [item["id"] for item in store.list()] == [second["id"], first["id"]]


def test_first_user_message_uses_ten_character_fallback_title(tmp_path, monkeypatch) -> None:
    session_dir = tmp_path / "sessions"
    monkeypatch.setattr(sessions_module, "SESSIONS_DIR", session_dir)
    store = SessionStore()
    content = "写一个发生在暴雨夜末班列车上的悬疑故事，主角是一名列车员。"

    async def write_first_message() -> str:
        session = await store.create()
        await store.append_user(session["id"], content)
        return session["id"]

    session_id = asyncio.run(write_first_message())
    assert store.get(session_id)["title"] == "写一个发生在暴雨夜末…"


def test_delete_removes_session_file(tmp_path, monkeypatch) -> None:
    session_dir = tmp_path / "sessions"
    monkeypatch.setattr(sessions_module, "SESSIONS_DIR", session_dir)
    store = SessionStore()

    async def write_history() -> str:
        session = await store.create()
        await store.append_user(session["id"], "要删掉的一章")
        return session["id"]

    session_id = asyncio.run(write_history())
    assert store.delete(session_id) is True
    assert not session_dir.joinpath(f"{session_id}.json").exists()
    assert store.delete(session_id) is False


def test_legacy_uuid_ids_are_migrated_to_numbers(tmp_path, monkeypatch) -> None:
    session_dir = tmp_path / "sessions"
    session_dir.mkdir()
    monkeypatch.setattr(sessions_module, "SESSIONS_DIR", session_dir)
    legacy_id = "082f8775-5beb-4db2-82a9-31127c3f5b2e"
    session_dir.joinpath(f"{legacy_id}.json").write_text(
        json.dumps(
            {
                "id": legacy_id,
                "title": "旧会话",
                "created_at": "2026-01-01T00:00:00+08:00",
                "updated_at": "2026-01-01T00:00:00+08:00",
                "status": "idle",
                "messages": [{"role": "user", "content": "旧的一章"}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    store = SessionStore()
    mapping = store.migrate_legacy_ids()
    assert list(mapping) == [legacy_id]
    new_id = mapping[legacy_id]
    assert new_id.isdigit() and len(new_id) >= 17
    assert not session_dir.joinpath(f"{legacy_id}.json").exists()
    assert store.get(new_id)["title"] == "旧会话"
    assert store.migrate_legacy_ids() == {}


def test_delete_session_endpoint(tmp_path, monkeypatch) -> None:
    session_dir = tmp_path / "sessions"
    session_dir.mkdir()
    monkeypatch.setattr(sessions_module, "SESSIONS_DIR", session_dir)

    class StubSaver:
        def __init__(self) -> None:
            self.deleted: list[str] = []

        async def adelete_thread(self, thread_id: str) -> None:
            self.deleted.append(thread_id)

    saver = StubSaver()
    session_dir.joinpath("1.json").write_text(
        json.dumps(
            {
                "id": "1",
                "title": "待删除",
                "created_at": "2026-01-01T00:00:00+08:00",
                "updated_at": "2026-01-01T00:00:00+08:00",
                "status": "idle",
                "messages": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    with TestClient(app) as client:
        login(client)
        app.state.checkpoint_saver = saver
        assert client.delete("/api/sessions/1").status_code == 200
        assert not session_dir.joinpath("1.json").exists()
        assert saver.deleted == ["1"]
        assert client.delete("/api/sessions/1").status_code == 404
        assert client.delete("/api/sessions/not-a-number").status_code == 400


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


def test_clean_title_normalizes_model_output() -> None:
    assert clean_title("《暴雨夜的末班列车》。") == "暴雨夜的末班列车"
    assert clean_title("标题：老宅里的第六副碗筷\n") == "老宅里的第六副碗筷"
    assert len(clean_title("一" * 40)) == 20


def test_stream_generates_title_on_first_turn(tmp_path, monkeypatch) -> None:
    session_dir = tmp_path / "sessions"
    monkeypatch.setattr(sessions_module, "SESSIONS_DIR", session_dir)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")

    async def run() -> tuple[list[dict], str]:
        connection = await aiosqlite.connect(":memory:")
        saver = AsyncSqliteSaver(connection)
        await saver.setup()
        store = SessionStore()
        agent = NovelAgent(FakeChatModel(), saver)
        service = ChatService(load_llm_config(), agent, store)
        session = await store.create()
        request = ChatRequest(session_id=session["id"], content="写一个雨夜列车上的悬疑故事", mode="draft")
        events = [json.loads(line) async for line in service.stream(request)]
        title = store.get(session["id"])["title"]
        await connection.close()
        return events, title

    events, title = asyncio.run(run())
    assert any(item["type"] == "title" and item["title"] == "reply" for item in events)
    assert title == "reply"
