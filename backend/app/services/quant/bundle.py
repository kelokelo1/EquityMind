"""从数据库组装 red_flags.py 所需的财务数据字典（含历史序列）。"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.financials import FinancialMetric, FinancialStatement


async def build_financial_bundle(db: AsyncSession, stock_code: str, lookback_periods: int = 8) -> dict:
    statements = (
        await db.execute(
            select(FinancialStatement)
            .where(FinancialStatement.stock_code == stock_code)
            .order_by(FinancialStatement.report_date.desc())
            .limit(lookback_periods * 3)
        )
    ).scalars().all()
    metrics = (
        await db.execute(
            select(FinancialMetric).where(FinancialMetric.stock_code == stock_code).order_by(FinancialMetric.report_date.desc()).limit(lookback_periods)
        )
    ).scalars().all()

    by_date_type: dict = {}
    for s in statements:
        by_date_type.setdefault(s.report_date, {})[s.statement_type] = s

    ordered_dates = sorted(by_date_type.keys())
    ocf_history = [by_date_type[d].get("cashflow").operating_cash_flow for d in ordered_dates if by_date_type[d].get("cashflow")]
    net_profit_history = [by_date_type[d].get("income").net_profit for d in ordered_dates if by_date_type[d].get("income")]

    latest_balance = next((by_date_type[d].get("balance") for d in reversed(ordered_dates) if by_date_type[d].get("balance")), None)
    latest_income = next((by_date_type[d].get("income") for d in reversed(ordered_dates) if by_date_type[d].get("income")), None)

    metrics_sorted = sorted(metrics, key=lambda m: m.report_date)
    latest_metric = metrics_sorted[-1] if metrics_sorted else None

    return {
        "cash_and_equivalents": getattr(latest_balance, "cash_and_equivalents", None),
        "short_term_debt": getattr(latest_balance, "short_term_debt", None),
        "long_term_debt": getattr(latest_balance, "long_term_debt", None),
        "goodwill": getattr(latest_balance, "goodwill", None),
        "total_equity": getattr(latest_balance, "total_equity", None),
        "net_profit": getattr(latest_income, "net_profit", None),
        "net_profit_deducted": getattr(latest_income, "net_profit_deducted", None),
        "ocf_history": [v for v in ocf_history if v is not None],
        "net_profit_history": [v for v in net_profit_history if v is not None],
        "receivable_yoy": getattr(latest_metric, "receivable_yoy", None),
        "revenue_yoy": getattr(latest_metric, "revenue_yoy", None),
        "inventory_turnover_history": [m.inventory_turnover for m in metrics_sorted if m.inventory_turnover is not None],
        "gross_margin_history": [m.gross_margin for m in metrics_sorted if m.gross_margin is not None],
        "debt_to_asset_history": [m.debt_to_asset for m in metrics_sorted if m.debt_to_asset is not None],
    }
