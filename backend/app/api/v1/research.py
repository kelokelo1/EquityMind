"""深度研报路由：创建研报 -> 后台跑图直到 Human-in-the-Loop 中断 -> 查询大纲 ->
确认/修改大纲恢复执行 -> 轮询状态 -> 查看研报正文与核验结果 -> 导出。"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.research_graph import resume_research_graph, start_research_graph
from app.core.database import AsyncSessionLocal, get_db
from app.core.logging import get_logger
from app.models.research import ResearchReport
from app.models.watchlist import Stock
from app.schemas.research import ResearchApprovalRequest, ResearchCreateRequest, ResearchReportOut
from app.services.market_data.provider import infer_market
from app.services.tracing.tracer import new_trace_id

logger = get_logger(__name__)
router = APIRouter(prefix="/research", tags=["research"])


@router.post("/", response_model=ResearchReportOut)
async def create_research(payload: ResearchCreateRequest, background_tasks: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    code = payload.stock_code.strip().upper()
    stock = (await db.execute(select(Stock).where(Stock.code == code))).scalar_one_or_none()
    if stock is None:
        db.add(Stock(code=code, name=code, market=infer_market(code)))
        await db.flush()

    thread_id = uuid.uuid4().hex
    report = ResearchReport(stock_code=code, title=payload.title, perspective=payload.perspective, thread_id=thread_id, status="planning")
    db.add(report)
    await db.commit()
    await db.refresh(report)

    background_tasks.add_task(
        _run_until_interrupt,
        str(report.id),
        thread_id,
        code,
        payload.perspective,
        payload.document_ids or [],
    )
    return report


async def _run_until_interrupt(
    report_id: str, thread_id: str, stock_code: str, perspective: str, document_ids: list[str] | None = None
) -> None:
    trace_id = new_trace_id()
    try:
        result = await start_research_graph(
            thread_id,
            {
                "trace_id": trace_id,
                "report_id": report_id,
                "stock_code": stock_code,
                "perspective": perspective,
                "document_ids": document_ids or [],
            },
        )
        async with AsyncSessionLocal() as db:
            report = (await db.execute(select(ResearchReport).where(ResearchReport.id == uuid.UUID(report_id)))).scalar_one_or_none()
            if report is None:
                return
            if "__interrupt__" in result or (result.get("outline") and not result.get("content_markdown")):
                report.status = "awaiting_approval"
                report.outline_json = result.get("outline")
            elif result.get("content_markdown"):
                report.status = "completed"
                report.content_markdown = result.get("content_markdown")
                report.red_flag_audit_json = result.get("red_flag_audit")
                report.verification_report_json = result.get("verification_report")
            await db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.error("research_planning_failed", report_id=report_id, error=str(exc))
        async with AsyncSessionLocal() as db:
            report = (await db.execute(select(ResearchReport).where(ResearchReport.id == uuid.UUID(report_id)))).scalar_one_or_none()
            if report is not None:
                report.status = "failed"
                await db.commit()


class BriefRequest(BaseModel):
    stock_code: str


@router.post("/brief", response_model=ResearchReportOut)
async def create_brief(payload: BriefRequest, background_tasks: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    """个股 AI 速览：后台生成，前端轮询 GET /research/{id}。"""
    from datetime import date

    code = payload.stock_code.strip().upper()
    stock = (await db.execute(select(Stock).where(Stock.code == code))).scalar_one_or_none()
    if stock is None:
        db.add(Stock(code=code, name=code, market=infer_market(code)))
        await db.flush()
    name = stock.name if stock and stock.name and stock.name != code else code
    report = ResearchReport(
        stock_code=code, title=f"{name} 速览 {date.today()}", perspective="速览", thread_id=uuid.uuid4().hex, status="generating"
    )
    db.add(report)
    await db.commit()
    await db.refresh(report)
    background_tasks.add_task(_run_brief, str(report.id), code)
    return report


async def _run_brief(report_id: str, code: str) -> None:
    from app.services.brief import generate_brief

    async with AsyncSessionLocal() as db:
        report = (await db.execute(select(ResearchReport).where(ResearchReport.id == uuid.UUID(report_id)))).scalar_one_or_none()
        if report is None:
            return
        try:
            content, citations = await generate_brief(db, code)
            report.content_markdown = content
            report.citations_json = citations
            report.status = "completed"
        except Exception as exc:  # noqa: BLE001
            logger.error("brief_failed", stock_code=code, error=str(exc))
            report.status = "failed"
        await db.commit()


@router.get("/{report_id}", response_model=ResearchReportOut)
async def get_research(report_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    report = (await db.execute(select(ResearchReport).where(ResearchReport.id == report_id))).scalar_one_or_none()
    if report is None:
        raise HTTPException(404, "研报不存在")
    return report


@router.post("/approve")
async def approve_research(payload: ResearchApprovalRequest, background_tasks: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    report = (await db.execute(select(ResearchReport).where(ResearchReport.id == payload.report_id))).scalar_one_or_none()
    if report is None:
        raise HTTPException(404, "研报不存在")

    report.status = "generating"
    report.user_feedback = payload.feedback
    await db.commit()

    background_tasks.add_task(_resume_and_complete, str(report.id), report.thread_id, payload.outline, payload.feedback)
    return {"ok": True}


def _to_json_safe(obj):
    from datetime import date, datetime
    from decimal import Decimal

    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, (date, datetime)):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {k: _to_json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_to_json_safe(v) for v in obj]
    return obj


async def _resume_and_complete(report_id: str, thread_id: str, outline: dict | None, feedback: str | None) -> None:
    try:
        result = await resume_research_graph(thread_id, {"outline": outline, "feedback": feedback})
        async with AsyncSessionLocal() as db:
            report = (await db.execute(select(ResearchReport).where(ResearchReport.id == uuid.UUID(report_id)))).scalar_one_or_none()
            if report is None:
                return
            report.status = "completed"
            report.outline_json = _to_json_safe(outline or report.outline_json)
            report.content_markdown = result.get("content_markdown")
            report.citations_json = _to_json_safe(result.get("citations") or [])
            report.red_flag_audit_json = _to_json_safe(result.get("red_flag_audit"))
            report.verification_report_json = _to_json_safe(result.get("verification_report"))
            await db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.error("research_generation_failed", report_id=report_id, error=str(exc))
        async with AsyncSessionLocal() as db:
            report = (await db.execute(select(ResearchReport).where(ResearchReport.id == uuid.UUID(report_id)))).scalar_one_or_none()
            if report is not None:
                report.status = "failed"
                await db.commit()


@router.get("/")
async def list_research(stock_code: str | None = None, db: AsyncSession = Depends(get_db)):
    stmt = select(ResearchReport).order_by(ResearchReport.created_at.desc())
    if stock_code:
        stmt = stmt.where(ResearchReport.stock_code == stock_code)
    rows = (await db.execute(stmt.limit(50))).scalars().all()
    return [
        {
            "id": str(r.id),
            "stock_code": r.stock_code,
            "title": r.title,
            "perspective": r.perspective,
            "status": r.status,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.delete("/{report_id}")
async def delete_research(report_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    report = (await db.execute(select(ResearchReport).where(ResearchReport.id == report_id))).scalar_one_or_none()
    if report is None:
        raise HTTPException(404, "研报不存在")
    await db.delete(report)
    await db.commit()
    return {"ok": True}


@router.get("/{report_id}/export.md")
async def export_markdown(report_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    from fastapi.responses import Response

    report = (await db.execute(select(ResearchReport).where(ResearchReport.id == report_id))).scalar_one_or_none()
    if report is None:
        raise HTTPException(404, "研报不存在")
    return Response(content=report.content_markdown or "", media_type="text/markdown")


@router.get("/{report_id}/export.pdf")
async def export_pdf(report_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    from fastapi.responses import Response
    from markdown_it import MarkdownIt
    from weasyprint import HTML

    report = (await db.execute(select(ResearchReport).where(ResearchReport.id == report_id))).scalar_one_or_none()
    if report is None:
        raise HTTPException(404, "研报不存在")

    html_body = MarkdownIt().render(report.content_markdown or "")
    html_doc = f"<html><head><meta charset='utf-8'><style>body{{font-family:'Noto Sans CJK SC',sans-serif;}}</style></head><body>{html_body}</body></html>"
    pdf_bytes = HTML(string=html_doc).write_pdf()
    return Response(content=pdf_bytes, media_type="application/pdf")
