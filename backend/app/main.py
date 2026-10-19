"""FastAPI 应用入口：生命周期管理、CORS、全局异常处理、路由挂载。"""
from __future__ import annotations

import re
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.router import api_router
from app.core.config import settings
from app.core.database import dispose_engines
from app.core.logging import configure_logging, get_logger

configure_logging()
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("equitymind_backend_starting", env=settings.app_env)
    import asyncio

    from app.api.v1.market import warmup_code_list
    from app.core.database import engine
    from app.models.paper import PaperAccount, PaperTrade

    async with engine.begin() as conn:
        await conn.run_sync(PaperAccount.__table__.create, checkfirst=True)
        await conn.run_sync(PaperTrade.__table__.create, checkfirst=True)

    warmup_task = asyncio.create_task(warmup_code_list())  # 后台预热 A 股代码表，供自选股快捷搜索
    yield
    warmup_task.cancel()
    await dispose_engines()
    logger.info("equitymind_backend_shutdown")


_is_prod = settings.app_env == "production"
app = FastAPI(
    title="EquityMind 个人投研平台 API",
    version="0.1.0",
    lifespan=lifespan,
    docs_url=None if _is_prod else "/docs",
    redoc_url=None if _is_prod else "/redoc",
    openapi_url=None if _is_prod else "/openapi.json",
)

# 只有浏览器直接打开的下载/预览链接（<a>、<iframe>、react-pdf）允许用 ?token= 传参，
# 其余接口一律只认 Authorization 头，避免 token 出现在访问日志里。
_QUERY_TOKEN_PATHS = re.compile(
    r"^/api/v1/(documents/[^/]+/file|research/[^/]+/export\.(md|pdf)|market/pdf-proxy)$"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    from app.api.v1.auth import is_auth_enabled, verify_access_token

    path = request.url.path
    if (
        not is_auth_enabled()
        or request.method == "OPTIONS"
        or path == "/health"
        or path.startswith("/api/v1/auth/")
        or not path.startswith("/api/v1/")
    ):
        return await call_next(request)

    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:].strip()
    elif request.method == "GET" and _QUERY_TOKEN_PATHS.match(path):
        token = request.query_params.get("token")
    else:
        token = None
    if not verify_access_token(token):
        return JSONResponse(status_code=401, content={"detail": "未登录或会话已过期"})
    return await call_next(request)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error("unhandled_exception", path=str(request.url), error=str(exc))
    return JSONResponse(status_code=500, content={"detail": "服务器内部错误，请稍后重试或联系管理员查看日志。"})


@app.get("/health")
async def health_check():
    return {"status": "ok", "env": settings.app_env}


app.include_router(api_router)
