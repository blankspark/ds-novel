from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from backend.agent import NovelAgent
from backend.auth import (
    COOKIE_NAME,
    SESSION_TTL_SECONDS,
    clear_failures,
    is_rate_limited,
    issue_token,
    read_token,
    record_failure,
    verify_credentials,
)
from backend.chat_model import build_chat_model
from backend.config import load_llm_config
from backend.llm import ChatService
from backend.memory import CheckpointManager
from backend.schemas import ChatRequest, LoginRequest
from backend.sessions import SessionStore, validate_session_id

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
sessions = SessionStore()
PUBLIC_API_PATHS = {"/api/login", "/api/health"}
NO_STORE = {"Cache-Control": "no-store, max-age=0"}


class NoStoreStaticFiles(StaticFiles):
    """静态资源禁止缓存，避免浏览器继续执行旧版脚本。"""

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-store, max-age=0"
        return response


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    config = load_llm_config()
    checkpoints = CheckpointManager()
    saver = await checkpoints.open()
    await checkpoints.rename_threads(sessions.migrate_legacy_ids())
    model = build_chat_model(config)
    agent = NovelAgent(model, saver)
    app.state.chat_service = ChatService(config, agent, sessions)
    app.state.checkpoint_saver = saver
    try:
        yield
    finally:
        await checkpoints.close()


app = FastAPI(title="叙光 · 小说创作助手", version="0.3.0", lifespan=lifespan)


@app.middleware("http")
async def require_login(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api") and path not in PUBLIC_API_PATHS:
        if not read_token(request.cookies.get(COOKIE_NAME)):
            return JSONResponse({"detail": "未登录或登录已过期"}, status_code=401)
    return await call_next(request)


@app.post("/api/login")
async def login(payload: LoginRequest, request: Request) -> JSONResponse:
    client = request.client.host if request.client else "unknown"
    if is_rate_limited(client):
        raise HTTPException(status_code=429, detail="尝试次数过多，请稍后再试")
    if not verify_credentials(payload.username, payload.password):
        record_failure(client)
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    clear_failures(client)
    response = JSONResponse({"user": payload.username})
    response.set_cookie(
        COOKIE_NAME,
        issue_token(payload.username),
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return response


@app.post("/api/logout")
async def logout() -> JSONResponse:
    response = JSONResponse({"ok": True})
    response.delete_cookie(COOKIE_NAME, path="/")
    return response


@app.get("/api/auth/me")
async def current_user(request: Request) -> dict[str, object]:
    user = read_token(request.cookies.get(COOKIE_NAME))
    if not user:
        raise HTTPException(status_code=401, detail="未登录或登录已过期")
    return {"user": user}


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


@app.post("/api/sessions", status_code=201)
async def create_session() -> dict[str, object]:
    return await sessions.create()


@app.get("/api/sessions/{session_id}")
async def get_session(session_id: str) -> dict[str, object]:
    try:
        return sessions.get(session_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/sessions/{session_id}")
async def delete_session(session_id: str, request: Request) -> dict[str, object]:
    try:
        validate_session_id(session_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    service: ChatService = request.app.state.chat_service
    if service.is_streaming(session_id):
        raise HTTPException(status_code=409, detail="这段对话正在生成中，请先停止生成")
    if not sessions.delete(session_id):
        raise HTTPException(status_code=404, detail="会话不存在")
    await request.app.state.checkpoint_saver.adelete_thread(session_id)
    return {"deleted": session_id}


@app.post("/api/chat")
async def chat(payload: ChatRequest, request: Request) -> StreamingResponse:
    if not sessions.exists(payload.session_id):
        raise HTTPException(status_code=404, detail="会话不存在")
    service: ChatService = request.app.state.chat_service
    return StreamingResponse(
        service.stream(payload),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(FRONTEND / "index.html", headers=NO_STORE)


@app.get("/manifest.webmanifest", include_in_schema=False)
async def manifest() -> FileResponse:
    return FileResponse(
        FRONTEND / "manifest.webmanifest",
        media_type="application/manifest+json",
        headers=NO_STORE,
    )


@app.get("/sw.js", include_in_schema=False)
async def service_worker() -> FileResponse:
    return FileResponse(
        FRONTEND / "sw.js",
        media_type="application/javascript",
        headers={**NO_STORE, "Service-Worker-Allowed": "/"},
    )


app.mount("/assets", NoStoreStaticFiles(directory=FRONTEND), name="assets")
