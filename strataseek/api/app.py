"""服务入口。检索、集合清单、健康检查、文档上传、状态查询和开发调试台。"""

from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID, uuid4

import redis.asyncio as aioredis
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from strataseek.api.contracts import code_of, error_payload
from strataseek.api.routers import debug, ingest
from strataseek.api.routes import router
from strataseek.infra.db import acquire, close_pool, init_pool
from strataseek.infra.logging import get_logger
from strataseek.infra.settings import get_settings
from strataseek.ingest.queue import close_redis
from strataseek.rerank import close_reranker

log = get_logger()


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_pool()
    log.info(f"StrataSeek 启动完成，开关：{get_settings().switches()}")
    try:
        app.state.redis = aioredis.from_url(
            get_settings().redis_url,
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
        )
        yield
    finally:
        await app.state.redis.aclose()
        await close_redis()
        await close_reranker()
        await close_pool()


app = FastAPI(title="StrataSeek", version="1.0", lifespan=lifespan)
app.include_router(router)
if get_settings().app_env == "development":
    app.include_router(ingest.router)
    app.include_router(debug.router)
    # 页面使用同源地址；仅允许两种本机开发地址跨源访问。
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:8100", "http://localhost:8100"],
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "Authorization", "X-Request-Id"],
        expose_headers=["X-Request-Id", "Retry-After"],
    )
    web_dir = Path(__file__).resolve().parents[1] / "web"
    app.mount("/web", StaticFiles(directory=web_dir, html=True), name="web")


@app.middleware("http")
async def attach_request_id(request: Request, call_next):
    """每个请求一个 ID：响应头、错误体、查询日志里都是它，排查时一串到底。"""
    # 日志表以 UUID 为主键，格式错误时改用服务端生成的编号。
    try:
        request_id = str(UUID(request.headers.get("X-Request-Id", "")))
    except ValueError:
        request_id = str(uuid4())
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-Id"] = request_id
    return response


@app.exception_handler(HTTPException)
async def on_http_error(request: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=error_payload(
            code_of(exc.status_code), exc.detail, getattr(request.state, "request_id", None)
        ),
        headers=getattr(exc, "headers", None),
    )


@app.exception_handler(RequestValidationError)
async def on_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    first = exc.errors()[0] if exc.errors() else {}
    where = ".".join(str(p) for p in first.get("loc", [])[1:])
    return JSONResponse(
        status_code=422,
        content=error_payload(
            "invalid_request",
            f"参数有问题：{where} {first.get('msg', '')}".strip(),
            getattr(request.state, "request_id", None),
        ),
    )


@app.exception_handler(Exception)
async def on_unhandled(request: Request, exc: Exception) -> JSONResponse:
    request_id = getattr(request.state, "request_id", None)
    log.error(f"未处理的异常 {request_id}：{type(exc).__name__}")
    # 对外只给 request_id，不漏堆栈、不漏 SQL
    return JSONResponse(
        status_code=500,
        headers={"X-Request-Id": request_id} if request_id else {},
        content=error_payload("internal_error", "服务内部错误", request_id),
    )


@app.get("/healthz")
async def healthz() -> JSONResponse:
    s = get_settings()
    backend = {"db": False, "pgvector": None, "hnsw_index": False}
    try:
        async with acquire() as conn:
            backend["db"] = await conn.fetchval("SELECT 1") == 1
            backend["pgvector"] = await conn.fetchval(
                "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
            )
            backend["hnsw_index"] = await conn.fetchval(
                "SELECT to_regclass('chunks_embed_hnsw') IS NOT NULL"
            )
    except Exception as e:  # noqa: BLE001 -- 探针统一返回降级状态
        log.warning(f"healthz 数据库检查失败：{type(e).__name__}")

    checks = {"db": backend["db"], "redis": False}
    try:
        checks["redis"] = bool(await app.state.redis.ping())
    except Exception as e:  # noqa: BLE001 -- 探针独立检查两项依赖
        log.warning(f"healthz Redis 检查失败：{type(e).__name__}")
    ok = all(checks.values()) and bool(backend["pgvector"]) and bool(backend["hnsw_index"])
    # 健康探针只看状态码：依赖不通就返回 503，部署系统才会把这个实例摘掉
    return JSONResponse(
        status_code=200 if ok else 503,
        content={
            "status": "ok" if ok else "degraded",
            "env": s.app_env,
            "backend": backend,
            "checks": checks,
            "switches": s.switches(),
        },
    )
