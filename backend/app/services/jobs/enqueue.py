"""ARQ 任务入队工具：统一通过 arq 的 Redis 连接池入队任务，而不是手写 Redis 命令，
确保与 worker.py 里注册的任务函数签名和序列化方式完全一致。"""
from __future__ import annotations

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings

from app.core.config import settings

_arq_pool: ArqRedis | None = None


async def get_arq_pool() -> ArqRedis:
    global _arq_pool
    if _arq_pool is None:
        _arq_pool = await create_pool(RedisSettings.from_dsn(settings.redis_url))
    return _arq_pool


async def enqueue_sync_financials(job_id: str, stock_code: str, years: int = 10) -> None:
    pool = await get_arq_pool()
    await pool.enqueue_job("sync_financials_task", job_id, stock_code, years)


async def enqueue_parse_document(job_id: str, document_id: str) -> None:
    pool = await get_arq_pool()
    await pool.enqueue_job("parse_document_task", job_id, document_id)



async def enqueue_run_alert_check(job_id: str) -> None:
    pool = await get_arq_pool()
    await pool.enqueue_job("run_alert_check_task", job_id)
