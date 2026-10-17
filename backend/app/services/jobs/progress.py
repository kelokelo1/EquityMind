"""Redis Pub/Sub 实时进度发布与数据库任务状态同步。

Worker 执行耗时任务（财报同步、PDF 解析、研报生成）时通过
`publish_progress` 推送百分比与阶段文案；FastAPI 的 SSE 路由订阅对应频道
并转发给前端，同时每次推送也会同步落库到 `background_jobs.progress`，
保证前端刷新页面后仍能查询到最新进度（Pub/Sub 本身不持久化）。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import get_redis
from app.models.ops import BackgroundJob


def job_channel(job_id: str) -> str:
    return f"job_progress:{job_id}"


async def publish_progress(db: AsyncSession, job_id: str, percent: int, message: str, status: str = "running") -> None:
    client = get_redis()
    try:
        await client.publish(job_channel(job_id), json.dumps({"percent": percent, "message": message, "status": status}))
    finally:
        await client.aclose()

    await db.execute(
        update(BackgroundJob)
        .where(BackgroundJob.id == uuid.UUID(job_id))
        .values(progress=percent, progress_msg=message, status=status, updated_at=datetime.utcnow())
    )
    await db.commit()
