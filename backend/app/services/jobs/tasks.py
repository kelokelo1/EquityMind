"""ARQ 异步任务定义：sync_financials / parse_document / evaluate_theses / run_alert_check。

全部任务遵循统一约定：
  1. 入口函数签名为 `async def task(ctx, job_id: str, **kwargs)`，`job_id` 对应
     `background_jobs.id`，任务开始时置为 running，结束时置为 completed/failed。
  2. 使用 `distributed_lock` 防止同一标的 / 同一份 PDF 被并发重复处理。
  3. 耗时阶段通过 `publish_progress` 实时推送百分比，供前端 SSE 展示。
"""
from __future__ import annotations

import traceback
import uuid
from datetime import datetime

from sqlalchemy import update

from app.core.database import AsyncSessionLocal
from app.core.logging import get_logger
from app.core.redis import LockAcquireError, distributed_lock
from app.models.ops import BackgroundJob
from app.services.jobs.progress import publish_progress
from app.services.market_data.sync import sync_financials as sync_financials_impl

logger = get_logger(__name__)


async def _mark_job(job_id: str, **fields) -> None:
    async with AsyncSessionLocal() as db:
        await db.execute(update(BackgroundJob).where(BackgroundJob.id == uuid.UUID(job_id)).values(**fields))
        await db.commit()


async def sync_financials_task(ctx, job_id: str, stock_code: str, years: int = 10) -> dict:
    await _mark_job(job_id, status="running", locked_at=datetime.utcnow())
    try:
        async with distributed_lock(f"sync_financials:{stock_code}", ttl_seconds=600):
            async with AsyncSessionLocal() as db:
                async def progress_cb(percent: int, message: str) -> None:
                    await publish_progress(db, job_id, percent, message)

                saved = await sync_financials_impl(db, stock_code, years=years, progress_cb=progress_cb)
            # 新数据入库后立刻核对这只股票的跟踪指标与告警
            try:
                from app.services.alerts.engine import run_all_alert_checks

                async with AsyncSessionLocal() as db2:
                    await run_all_alert_checks(db2, stock_code)
            except Exception as exc:  # noqa: BLE001
                logger.warning("post_sync_alert_check_failed", stock_code=stock_code, error=str(exc))
        await _mark_job(job_id, status="completed", result_json={"saved_records": saved})
        return {"saved_records": saved}
    except LockAcquireError as exc:
        logger.warning("sync_financials_lock_busy", stock_code=stock_code, error=str(exc))
        await _mark_job(job_id, status="failed", error_message=str(exc))
        raise
    except Exception as exc:  # noqa: BLE001
        logger.error("sync_financials_failed", stock_code=stock_code, error=str(exc), trace=traceback.format_exc())
        await _mark_job(job_id, status="failed", error_message=str(exc))
        raise


def _pickle_safe_exc(exc: Exception) -> Exception:
    """将含 RLock/Future 等不可 pickle 对象（如 tenacity.RetryError）的异常转为纯 RuntimeError，
    避免 ARQ 序列化任务结果时报错 `cannot pickle '_thread.RLock' object`。"""
    import pickle

    try:
        pickle.dumps(exc)
        return exc
    except Exception:  # noqa: BLE001
        return RuntimeError(f"{type(exc).__name__}: {exc}")


async def parse_document_task(ctx, job_id: str, document_id: str) -> dict:
    from app.services.rag.indexer import parse_and_index_document

    await _mark_job(job_id, status="running", locked_at=datetime.utcnow())
    try:
        # 大文档（>200 页）走 MinerU 拆分解析可能超过 30 分钟，开启 auto_renew 防止锁过期
        async with distributed_lock(f"parse_document:{document_id}", ttl_seconds=1800, auto_renew=True):
            async with AsyncSessionLocal() as db:
                async def progress_cb(percent: int, message: str) -> None:
                    await publish_progress(db, job_id, percent, message)

                chunk_count = await parse_and_index_document(db, document_id, progress_cb=progress_cb)
        await _mark_job(job_id, status="completed", result_json={"chunk_count": chunk_count})
        return {"chunk_count": chunk_count}
    except LockAcquireError as exc:
        await _mark_job(job_id, status="failed", error_message=str(exc))
        raise
    except Exception as exc:  # noqa: BLE001
        logger.error("parse_document_failed", document_id=document_id, error=str(exc), trace=traceback.format_exc())
        await _mark_job(job_id, status="failed", error_message=str(exc))
        raise _pickle_safe_exc(exc) from None



async def run_alert_check_task(ctx, job_id: str) -> dict:
    from app.services.alerts.engine import run_all_alert_checks

    await _mark_job(job_id, status="running", locked_at=datetime.utcnow())
    try:
        async with AsyncSessionLocal() as db:
            triggered = await run_all_alert_checks(db)
        await _mark_job(job_id, status="completed", result_json={"triggered_count": triggered})
        return {"triggered_count": triggered}
    except Exception as exc:  # noqa: BLE001
        logger.error("run_alert_check_failed", error=str(exc), trace=traceback.format_exc())
        await _mark_job(job_id, status="failed", error_message=str(exc))
        raise
