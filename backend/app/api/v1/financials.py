"""财务数据查询路由：个股概览、财务报表、派生指标、估值历史与分位、手动触发同步。"""
from __future__ import annotations

from sqlalchemy import select
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.redis import cached
from app.models.financials import FinancialMetric, FinancialStatement, ValuationHistory
from app.models.ops import BackgroundJob
from app.models.watchlist import Stock
from app.services.jobs.enqueue import enqueue_sync_financials

router = APIRouter(prefix="/financials", tags=["financials"])


@router.get("/{stock_code}/overview")
@cached("stock_overview", ttl_seconds=600)
async def get_overview(stock_code: str, db: AsyncSession = Depends(get_db)):
    stock = (await db.execute(select(Stock).where(Stock.code == stock_code))).scalar_one_or_none()
    latest_metric = (
        await db.execute(select(FinancialMetric).where(FinancialMetric.stock_code == stock_code).order_by(FinancialMetric.report_date.desc()).limit(1))
    ).scalar_one_or_none()
    latest_valuation = (
        await db.execute(select(ValuationHistory).where(ValuationHistory.stock_code == stock_code).order_by(ValuationHistory.trade_date.desc()).limit(1))
    ).scalar_one_or_none()
    return {
        "stock": {"code": stock.code, "name": stock.name, "industry": stock.industry, "market": stock.market} if stock else None,
        "latest_metric": _row_to_dict(latest_metric),
        "latest_valuation": _row_to_dict(latest_valuation),
    }


@router.get("/{stock_code}/statements")
async def get_statements(stock_code: str, statement_type: str | None = None, db: AsyncSession = Depends(get_db)):
    stmt = select(FinancialStatement).where(FinancialStatement.stock_code == stock_code).order_by(FinancialStatement.report_date.desc())
    if statement_type:
        stmt = stmt.where(FinancialStatement.statement_type == statement_type)
    rows = (await db.execute(stmt.limit(40))).scalars().all()
    return [_row_to_dict(r) for r in rows]


@router.get("/{stock_code}/metrics")
async def get_metrics(stock_code: str, db: AsyncSession = Depends(get_db)):
    rows = (
        await db.execute(select(FinancialMetric).where(FinancialMetric.stock_code == stock_code).order_by(FinancialMetric.report_date.desc()).limit(40))
    ).scalars().all()
    return [_row_to_dict(r) for r in rows]


@router.get("/{stock_code}/valuation")
@cached("valuation", ttl_seconds=600)
async def get_valuation(stock_code: str, db: AsyncSession = Depends(get_db)):
    rows = (
        await db.execute(select(ValuationHistory).where(ValuationHistory.stock_code == stock_code).order_by(ValuationHistory.trade_date.desc()).limit(1260))
    ).scalars().all()
    return [_row_to_dict(r) for r in rows]


@router.post("/{stock_code}/sync")
async def trigger_sync(stock_code: str, years: int = 10, db: AsyncSession = Depends(get_db)):
    job = BackgroundJob(job_type="sync_financials", payload={"stock_code": stock_code, "years": years})
    db.add(job)
    await db.commit()
    await db.refresh(job)
    await enqueue_sync_financials(str(job.id), stock_code, years)
    return {"job_id": str(job.id)}


def _row_to_dict(row) -> dict | None:
    if row is None:
        return None
    return {c.name: getattr(row, c.name) for c in row.__table__.columns}


@router.get("/{stock_code}/red-flags")
async def get_red_flags(stock_code: str, db: AsyncSession = Depends(get_db)):
    """返回基于确定性财务规则计算的红/黄/绿灯排雷结果。"""
    from app.services.quant.bundle import build_financial_bundle
    from app.services.quant.red_flags import run_all_red_flag_checks

    bundle = await build_financial_bundle(db, stock_code.strip().upper())
    results = run_all_red_flag_checks(bundle)
    return [
        {
            "rule_name": r.rule_name,
            "level": r.level.value,
            "message": r.message,
            "triggered_value": r.triggered_value,
            "threshold": r.threshold,
        }
        for r in results
    ]
