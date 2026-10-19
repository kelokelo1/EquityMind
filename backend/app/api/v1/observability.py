"""可观测性与 RAG 评测后台路由：Trace 查询、Token/成本统计、后台任务监控、评测结果。"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.ops import AgentTrace, BackgroundJob, EvalRun
from app.services.jobs.enqueue import get_arq_pool

router = APIRouter(prefix="/observability", tags=["observability"])


@router.get("/traces")
async def list_traces(trace_id: str | None = None, limit: int = 100, db: AsyncSession = Depends(get_db)):
    stmt = select(AgentTrace).order_by(AgentTrace.created_at.desc())
    if trace_id:
        stmt = stmt.where(AgentTrace.trace_id == trace_id)
    rows = (await db.execute(stmt.limit(limit))).scalars().all()
    return [
        {
            "id": str(r.id), "trace_id": r.trace_id, "node_name": r.node_name, "span_type": r.span_type,
            "latency_ms": r.latency_ms, "prompt_tokens": r.prompt_tokens, "completion_tokens": r.completion_tokens,
            "cost_usd": r.cost_usd, "status": r.status, "created_at": r.created_at,
        }
        for r in rows
    ]


@router.get("/cost-summary")
async def cost_summary(days: int = 7, db: AsyncSession = Depends(get_db)):
    since = datetime.utcnow() - timedelta(days=days)
    # 使用 literal_column("'day'") + group_by(1) 避免 asyncpg 把两个 "day" 拆成 $1/$2 触发 GROUP BY 报错
    day_bucket = func.date_trunc(literal_column("'day'"), AgentTrace.created_at).label("day")
    stmt = (
        select(
            day_bucket,
            func.sum(AgentTrace.prompt_tokens).label("prompt_tokens"),
            func.sum(AgentTrace.completion_tokens).label("completion_tokens"),
            func.sum(AgentTrace.cost_usd).label("cost_usd"),
        )
        .where(AgentTrace.created_at >= since)
        .group_by(literal_column("1"))
        .order_by(literal_column("1"))
    )
    rows = (await db.execute(stmt)).all()
    return [
        {
            "day": r.day.strftime("%Y-%m-%d") if hasattr(r.day, "strftime") else str(r.day)[:10],
            "prompt_tokens": r.prompt_tokens or 0,
            "completion_tokens": r.completion_tokens or 0,
            "cost_usd": round(float(r.cost_usd or 0), 6),
        }
        for r in rows
    ]


@router.get("/jobs")
async def list_jobs(status: str | None = None, db: AsyncSession = Depends(get_db)):
    stmt = select(BackgroundJob).order_by(BackgroundJob.created_at.desc())
    if status:
        stmt = stmt.where(BackgroundJob.status == status)
    rows = (await db.execute(stmt.limit(100))).scalars().all()
    return [
        {
            "id": str(r.id), "job_type": r.job_type, "status": r.status, "progress": r.progress,
            "progress_msg": r.progress_msg, "attempts": r.attempts, "error_message": r.error_message, "created_at": r.created_at,
        }
        for r in rows
    ]


@router.post("/jobs/{job_id}/retry")
async def retry_job(job_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    from sqlalchemy import update

    job = (await db.execute(select(BackgroundJob).where(BackgroundJob.id == job_id))).scalar_one_or_none()
    if job is None:
        return {"ok": False, "error": "任务不存在"}

    await db.execute(update(BackgroundJob).where(BackgroundJob.id == job_id).values(status="queued", attempts=job.attempts + 1))
    await db.commit()

    pool = await get_arq_pool()
    payload = job.payload or {}
    if job.job_type == "sync_financials":
        await pool.enqueue_job("sync_financials_task", str(job.id), payload.get("stock_code"), payload.get("years", 10))
    elif job.job_type == "parse_document":
        await pool.enqueue_job("parse_document_task", str(job.id), payload.get("document_id"))
    elif job.job_type == "run_alert_check":
        await pool.enqueue_job("run_alert_check_task", str(job.id))
    return {"ok": True}


@router.get("/eval-runs")
async def list_eval_runs(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(EvalRun).order_by(EvalRun.created_at.desc()).limit(50))).scalars().all()
    return [{"id": str(r.id), "run_name": r.run_name, "metrics_summary": r.metrics_summary, "created_at": r.created_at} for r in rows]
