from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from backend.agent import NovelAgent
from backend.chat_model import build_chat_model
from backend.config import load_llm_config
from backend.llm import ChatService
from backend.memory import CheckpointManager
from backend.schemas import ChatRequest
from backend.sessions import SessionStore

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
sessions = SessionStore()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    config = load_llm_config()
    checkpoints = CheckpointManager()
    saver = await checkpoints.open()
    model = build_chat_model(config)
    agent = NovelAgent(model, saver)
    app.state.chat_service = ChatService(config, agent, sessions)
    try:
        yield
    finally:
        await checkpoints.close()


app = FastAPI(title="叙光 · 小说创作助手", version="0.2.0", lifespan=lifespan)


@app.get("/api/health")
async def health() -> dict[str, object]:
    model = load_llm_config()
    return {
        "status": "ok",
        "model": model.model,
        "configured": bool(model.api_key),
        "persistence": "sqlite-checkpoint + json-sessions",
    }


@app.get("/api/sessions")
async def list_sessions() -> dict[str, object]:
    return {"sessions": sessions.list()}


@app.get("/api/sessions/{session_id}")
async def get_session(session_id: str) -> dict[str, object]:
    try:
        return sessions.get(session_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/chat")
async def chat(payload: ChatRequest, request: Request) -> StreamingResponse:
    service: ChatService = request.app.state.chat_service
    return StreamingResponse(
        service.stream(payload),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(FRONTEND / "index.html")


app.mount("/assets", StaticFiles(directory=FRONTEND), name="assets")
