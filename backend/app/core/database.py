"""数据库连接管理。

本模块维护两套独立的异步连接池：
  1. `engine` / `AsyncSessionLocal`：主业务库连接池，供 ORM 读写全部业务表使用。
  2. `readonly_engine` / `ReadonlySessionLocal`：Text2SQL 专用只读连接池，
     使用数据库侧的 `equity_readonly` 角色登录（该角色仅有结构化财务表的
     SELECT 权限，且 statement_timeout=5s），即使 Text2SQL 生成的 SQL
     逃过了应用层 sqlglot 校验，也无法在数据库层面造成破坏性影响。
"""
from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings


class Base(DeclarativeBase):
    """全部 ORM 模型的公共基类。"""


engine = create_async_engine(
    settings.database_url,
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
    pool_pre_ping=True,
)
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

# 只读引擎：连接字符串里使用 equity_readonly 账号，并在连接建立时设置语句超时，
# 双重保险防止 Text2SQL 生成的查询长时间占用连接。
readonly_engine = create_async_engine(
    settings.equity_readonly_url,
    pool_size=settings.readonly_pool_size,
    max_overflow=0,
    pool_pre_ping=True,
    connect_args={
        "server_settings": {
            "statement_timeout": str(settings.readonly_statement_timeout_ms),
        }
    },
)
ReadonlySessionLocal = async_sessionmaker(readonly_engine, expire_on_commit=False, class_=AsyncSession)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI 依赖注入：提供主业务库会话，请求结束自动关闭。"""
    async with AsyncSessionLocal() as session:
        yield session


@asynccontextmanager
async def get_readonly_session() -> AsyncGenerator[AsyncSession, None]:
    """Text2SQL 引擎专用：获取只读会话，使用完毕后立即释放连接回池。"""
    async with ReadonlySessionLocal() as session:
        yield session


async def dispose_engines() -> None:
    """应用关闭时释放全部连接池，避免进程退出时连接泄漏。"""
    await engine.dispose()
    await readonly_engine.dispose()
