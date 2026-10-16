"""财务数据同步服务：将 MarketDataProvider 拉取的数据幂等 Upsert 入库，
并计算衍生财务指标与 5 年 PE/PB 历史分位。"""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.core.redis import invalidate_cache_prefix
from app.models.financials import FinancialMetric, FinancialStatement, ValuationHistory
from app.models.watchlist import Stock
from app.services.market_data.provider import market_data_provider

logger = get_logger(__name__)


def _safe_float(value) -> float | None:
    try:
        if value is None or (isinstance(value, float) and np.isnan(value)):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


async def sync_stock_basic_info(db: AsyncSession, stock_code: str) -> None:
    info = await market_data_provider.fetch_stock_basic_info(stock_code)
    stmt = (
        pg_insert(Stock)
        .values(
            code=stock_code,
            name=info.get("name", stock_code),
            market=info.get("market", "CN"),
            industry=info.get("industry"),
            currency=info.get("currency", "CNY"),
            last_synced_at=pd.Timestamp.utcnow().to_pydatetime(),
        )
        .on_conflict_do_update(
            index_elements=["code"],
            set_={
                "name": info.get("name", stock_code),
                "industry": info.get("industry"),
                "last_synced_at": pd.Timestamp.utcnow().to_pydatetime(),
            },
        )
    )
    await db.execute(stmt)
    await db.commit()


async def sync_financials(db: AsyncSession, stock_code: str, years: int = 10, progress_cb=None) -> int:
    """同步财报与估值历史，计算衍生指标，返回落库的财报记录数。

    `progress_cb(percent: int, message: str)` 由 ARQ 任务传入，用于向 Redis
    Pub/Sub 推送实时进度，再由 FastAPI 通过 SSE 转发给前端。
    """
    if progress_cb:
        await progress_cb(5, "正在拉取标的基础信息...")
    await sync_stock_basic_info(db, stock_code)

    if progress_cb:
        await progress_cb(20, "正在拉取财务报表...")
    statements_df = await market_data_provider.fetch_financial_statements(stock_code, years)
    saved = 0
    if not statements_df.empty:
        saved = await _upsert_financial_statements(db, stock_code, statements_df)

    if progress_cb:
        await progress_cb(55, "正在计算派生财务指标...")
    await _recompute_financial_metrics(db, stock_code)

    if progress_cb:
        await progress_cb(70, "正在拉取历史估值并计算分位...")
    valuation_df = await market_data_provider.fetch_valuation_history(stock_code, years=5)
    if not valuation_df.empty:
        await _upsert_valuation_history(db, stock_code, valuation_df)

    if progress_cb:
        await progress_cb(95, "正在清理缓存...")
    await invalidate_cache_prefix(f"stock_overview:{stock_code}")
    await invalidate_cache_prefix(f"valuation:{stock_code}")

    if progress_cb:
        await progress_cb(100, "同步完成")
    return saved


async def _upsert_financial_statements(db: AsyncSession, stock_code: str, df: pd.DataFrame) -> int:
    saved = 0
    date_col = next((c for c in df.columns if "报告期" in str(c) or "date" in str(c).lower()), None)
    if date_col is None:
        logger.warning("financial_statements_missing_date_column", stock_code=stock_code)
        return 0

    # AkShare 摘要接口已直接给出这些字段名（见 provider.py 的 name_map），其余科目（资产负债表
    # 明细、存货、应收账款等）该接口未提供，保持为 NULL，财务排雷规则引擎会据此优雅跳过对应检查。
    typed_fields = ["revenue", "net_profit", "net_profit_deducted", "gross_profit", "operating_cash_flow", "total_equity", "goodwill"]

    for _, row in df.iterrows():
        report_date_raw = row.get(date_col)
        report_date = pd.to_datetime(report_date_raw, errors="coerce")
        if pd.isna(report_date):
            continue
        report_date = report_date.date()
        statement_type = row.get("statement_type", "income")
        values = {
            "stock_code": stock_code,
            "report_date": report_date,
            "report_year": report_date.year,
            "report_period": _infer_period(report_date),
            "statement_type": statement_type,
            "raw_items": {k: _safe_float(v) if isinstance(v, (int, float, np.floating)) else str(v) for k, v in row.items() if k != date_col},
        }
        for field in typed_fields:
            if field in row:
                values[field] = _safe_float(row.get(field))

        stmt = (
            pg_insert(FinancialStatement)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["stock_code", "report_date", "statement_type"],
                set_={k: v for k, v in values.items() if k not in {"stock_code", "report_date", "statement_type"}},
            )
        )
        await db.execute(stmt)
        saved += 1
    await db.commit()
    return saved


def _infer_period(report_date: date) -> str:
    month = report_date.month
    if month == 3:
        return "Q1"
    if month == 6:
        return "H1"
    if month == 9:
        return "Q3"
    return "FY"


async def _recompute_financial_metrics(db: AsyncSession, stock_code: str) -> None:
    """基于已入库的财务报表重新计算派生指标并 Upsert financial_metrics。

    优先直接采用 AkShare 摘要接口已计算好的 ROE/毛利率/净利率/资产负债率（保存在
    raw_items 中，单位为百分比，这里统一换算为小数比率）；当数据源未提供某项比率
    （例如详细资产负债表字段缺失导致无法计算）时，再尝试用已入库的 revenue/net_profit
    等字段自行推导，两者都没有则保持为 NULL。
    """
    rows = (
        await db.execute(
            select(FinancialStatement).where(FinancialStatement.stock_code == stock_code).order_by(FinancialStatement.report_date)
        )
    ).scalars().all()
    by_date: dict[date, dict] = {}
    for r in rows:
        by_date.setdefault(r.report_date, {})[r.statement_type] = r

    def _pct_from_raw(stmt_row, cn_key: str) -> float | None:
        if stmt_row is None or not stmt_row.raw_items:
            return None
        # provider 落库时已把中文指标名改成英文字段（roe / gross_margin_pct ...），两种都认
        alias = {
            "净资产收益率(ROE)": "roe",
            "总资产报酬率(ROA)": "roa",
            "毛利率": "gross_margin_pct",
            "销售净利率": "net_margin_pct",
            "资产负债率": "debt_to_asset_pct",
        }
        raw_value = stmt_row.raw_items.get(cn_key)
        if raw_value in (None, "None") and cn_key in alias:
            raw_value = stmt_row.raw_items.get(alias[cn_key])
        if raw_value in (None, "None"):
            return None
        try:
            return float(raw_value) / 100 if raw_value is not None else None
        except (TypeError, ValueError):
            return None

    prior_by_date = sorted(by_date.keys())
    for idx, report_date in enumerate(prior_by_date):
        bundle = by_date[report_date]
        income = bundle.get("income")

        revenue = getattr(income, "revenue", None)
        net_profit = getattr(income, "net_profit", None)
        gross_profit = getattr(income, "gross_profit", None)
        total_equity = getattr(income, "total_equity", None)
        ocf = getattr(income, "operating_cash_flow", None)

        roe = _pct_from_raw(income, "净资产收益率(ROE)") or ((net_profit / total_equity) if net_profit and total_equity else None)
        roa = _pct_from_raw(income, "总资产报酬率(ROA)")
        gross_margin = _pct_from_raw(income, "毛利率") or ((gross_profit / revenue) if gross_profit and revenue else None)
        net_margin = _pct_from_raw(income, "销售净利率") or ((net_profit / revenue) if net_profit and revenue else None)
        debt_to_asset = _pct_from_raw(income, "资产负债率")
        ocf_to_net_profit = (ocf / net_profit) if ocf and net_profit else None

        # 同比：找到 4 期前（上一年同期）的记录
        yoy_idx = idx - 4
        revenue_yoy = net_profit_yoy = None
        if yoy_idx >= 0:
            prev_bundle = by_date[prior_by_date[yoy_idx]]
            prev_income = prev_bundle.get("income")
            prev_revenue = getattr(prev_income, "revenue", None)
            prev_net_profit = getattr(prev_income, "net_profit", None)
            if prev_revenue and revenue:
                revenue_yoy = (revenue - prev_revenue) / abs(prev_revenue)
            if prev_net_profit and net_profit:
                net_profit_yoy = (net_profit - prev_net_profit) / abs(prev_net_profit)

        values = {
            "stock_code": stock_code,
            "report_date": report_date,
            "report_year": report_date.year,
            "report_period": _infer_period(report_date),
            "roe": roe,
            "roa": roa,
            "gross_margin": gross_margin,
            "net_margin": net_margin,
            "debt_to_asset": debt_to_asset,
            "ocf_to_net_profit": ocf_to_net_profit,
            "revenue_yoy": revenue_yoy,
            "net_profit_yoy": net_profit_yoy,
        }
        stmt = (
            pg_insert(FinancialMetric)
            .values(**values)
            .on_conflict_do_update(index_elements=["stock_code", "report_date"], set_=values)
        )
        await db.execute(stmt)
    await db.commit()


async def _upsert_valuation_history(db: AsyncSession, stock_code: str, df: pd.DataFrame) -> None:
    date_col = next((c for c in df.columns if "date" in str(c).lower()), None)
    close_col = next((c for c in df.columns if "close" in str(c).lower()), None)
    if date_col is None:
        return

    df = df.copy()
    df["trade_date"] = pd.to_datetime(df[date_col], errors="coerce").dt.date
    df = df.dropna(subset=["trade_date"])

    pe_col = next((c for c in df.columns if "pe" in str(c).lower()), None)
    pb_col = next((c for c in df.columns if "pb" in str(c).lower()), None)

    if pe_col:
        df["pe_percentile_5y"] = df[pe_col].rank(pct=True)
    if pb_col:
        df["pb_percentile_5y"] = df[pb_col].rank(pct=True)

    for _, row in df.iterrows():
        values = {
            "stock_code": stock_code,
            "trade_date": row["trade_date"],
            "close_price": _safe_float(row.get(close_col)) if close_col else None,
            "pe_ttm": _safe_float(row.get(pe_col)) if pe_col else None,
            "pb": _safe_float(row.get(pb_col)) if pb_col else None,
            "pe_percentile_5y": _safe_float(row.get("pe_percentile_5y")),
            "pb_percentile_5y": _safe_float(row.get("pb_percentile_5y")),
        }
        stmt = (
            pg_insert(ValuationHistory)
            .values(**values)
            .on_conflict_do_update(index_elements=["stock_code", "trade_date"], set_=values)
        )
        await db.execute(stmt)
    await db.commit()
