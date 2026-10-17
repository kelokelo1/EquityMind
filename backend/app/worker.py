"""独立 ARQ Worker 进程入口：`uv run arq app.worker.WorkerSettings`。

与 FastAPI 主进程完全解耦，专门消费 Redis 任务队列并执行
财报同步 / PDF 解析 / 投资假设评估 / 告警检查四类耗时任务，并通过
Cron 定时调度每日自动财务同步与告警巡检。
"""
from __future__ import annotations

from zoneinfo import ZoneInfo

from arq import cron
from arq.connections import RedisSettings

from app.core.config import settings
from app.core.logging import configure_logging, get_logger
from app.services.jobs.tasks import (
    parse_document_task,
    run_alert_check_task,
    sync_financials_task,
)

configure_logging()
logger = get_logger(__name__)


async def startup(ctx):
    logger.info("arq_worker_started")


async def shutdown(ctx):
    logger.info("arq_worker_shutdown")


async def daily_sync_all_watchlist(ctx) -> None:
    """Cron 任务：每日凌晨对全部自选股自动同步一次财务数据。"""
    import uuid

    from app.core.database import AsyncSessionLocal
    from app.models.ops import BackgroundJob
    from app.models.watchlist import WatchlistItem
    from sqlalchemy import select

    async with AsyncSessionLocal() as db:
        codes = (await db.execute(select(WatchlistItem.stock_code).distinct())).scalars().all()
        for code in codes:
            job = BackgroundJob(job_type="sync_financials", payload={"stock_code": code, "years": 10})
            db.add(job)
            await db.flush()
            await ctx["redis"].enqueue_job("sync_financials_task", str(job.id), code, 10)
        await db.commit()
    logger.info("daily_sync_all_watchlist_enqueued", count=len(codes))


async def daily_alert_check(ctx) -> None:
    import uuid

    from app.core.database import AsyncSessionLocal
    from app.models.ops import BackgroundJob

    async with AsyncSessionLocal() as db:
        job = BackgroundJob(job_type="run_alert_check", payload={})
        db.add(job)
        await db.flush()
        job_id = str(job.id)
        await db.commit()
    await ctx["redis"].enqueue_job("run_alert_check_task", job_id)



async def daily_close_digest(ctx) -> None:
    """Cron 任务：交易日收盘后（15:35）按设置开关发送模拟盘盈亏、自选股涨跌排行与今日告警汇总。"""
    from app.core.database import AsyncSessionLocal
    from app.services.alerts.digest import build_and_send_daily_digest

    async with AsyncSessionLocal() as db:
        res = await build_and_send_daily_digest(db, force=False)
    logger.info("daily_close_digest_done", sent=res.get("sent"), email_sent=res.get("email_sent"))


class WorkerSettings:
    functions = [
        sync_financials_task,
        parse_document_task,
            run_alert_check_task,
    ]
    cron_jobs = [
        # 北京时间：收盘后 16:30 同步财务数据；开盘前 9:00、午间 12:00、同步后 17:00 巡检告警
        cron(daily_sync_all_watchlist, hour=16, minute=30),
        cron(daily_alert_check, hour={9, 12, 17}, minute=0),
        cron(daily_close_digest, weekday={0, 1, 2, 3, 4}, hour=15, minute=35),
    ]
    timezone = ZoneInfo("Asia/Shanghai")
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    on_startup = startup
    on_shutdown = shutdown
    max_jobs = 8
    job_timeout = 1800
