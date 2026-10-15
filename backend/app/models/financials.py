"""结构化财务表 ORM 模型：财报三表、派生财务指标、估值历史。

设计要点（对 Text2SQL 友好）：核心高频指标使用强类型列（Numeric），
同时保留 raw_items（JSONB）存放全量科目，兼顾查询性能与数据完整性。
"""
from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

_MONEY = Numeric(20, 4)
_RATIO = Numeric(10, 6)


class FinancialStatement(Base):
    """财务三表（利润表/资产负债表/现金流量表），统一单位为元。"""

    __tablename__ = "financial_statements"
    __table_args__ = (
        UniqueConstraint("stock_code", "report_date", "statement_type", name="uq_fs_stock_date_type"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    stock_code: Mapped[str] = mapped_column(ForeignKey("stocks.code"), index=True)
    report_date: Mapped[date] = mapped_column(Date, index=True)
    report_year: Mapped[int] = mapped_column(Integer, index=True)
    report_period: Mapped[str] = mapped_column(String(4))  # Q1/H1/Q3/FY
    statement_type: Mapped[str] = mapped_column(String(10))  # income/balance/cashflow

    revenue: Mapped[float | None] = mapped_column(_MONEY)
    net_profit: Mapped[float | None] = mapped_column(_MONEY)
    net_profit_deducted: Mapped[float | None] = mapped_column(_MONEY)
    gross_profit: Mapped[float | None] = mapped_column(_MONEY)
    operating_cash_flow: Mapped[float | None] = mapped_column(_MONEY)
    free_cash_flow: Mapped[float | None] = mapped_column(_MONEY)
    total_assets: Mapped[float | None] = mapped_column(_MONEY)
    total_liabilities: Mapped[float | None] = mapped_column(_MONEY)
    total_equity: Mapped[float | None] = mapped_column(_MONEY)
    cash_and_equivalents: Mapped[float | None] = mapped_column(_MONEY)
    short_term_debt: Mapped[float | None] = mapped_column(_MONEY)
    long_term_debt: Mapped[float | None] = mapped_column(_MONEY)
    accounts_receivable: Mapped[float | None] = mapped_column(_MONEY)
    inventory: Mapped[float | None] = mapped_column(_MONEY)
    goodwill: Mapped[float | None] = mapped_column(_MONEY)
    rd_expense: Mapped[float | None] = mapped_column(_MONEY)
    capex: Mapped[float | None] = mapped_column(_MONEY)

    raw_items: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")


class FinancialMetric(Base):
    """派生财务指标（由 services/quant/calculator.py 计算后落库，供 Text2SQL 直接查询）。"""

    __tablename__ = "financial_metrics"
    __table_args__ = (
        UniqueConstraint("stock_code", "report_date", name="uq_fm_stock_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    stock_code: Mapped[str] = mapped_column(ForeignKey("stocks.code"), index=True)
    report_date: Mapped[date] = mapped_column(Date, index=True)
    report_year: Mapped[int] = mapped_column(Integer, index=True)
    report_period: Mapped[str] = mapped_column(String(4))

    roe: Mapped[float | None] = mapped_column(_RATIO)
    roa: Mapped[float | None] = mapped_column(_RATIO)
    gross_margin: Mapped[float | None] = mapped_column(_RATIO)
    net_margin: Mapped[float | None] = mapped_column(_RATIO)
    debt_to_asset: Mapped[float | None] = mapped_column(_RATIO)
    current_ratio: Mapped[float | None] = mapped_column(_RATIO)
    ocf_to_net_profit: Mapped[float | None] = mapped_column(_RATIO)
    revenue_yoy: Mapped[float | None] = mapped_column(_RATIO)
    net_profit_yoy: Mapped[float | None] = mapped_column(_RATIO)
    rd_ratio: Mapped[float | None] = mapped_column(_RATIO)
    receivable_yoy: Mapped[float | None] = mapped_column(_RATIO)
    inventory_turnover: Mapped[float | None] = mapped_column(_RATIO)


class ValuationHistory(Base):
    """每日估值历史，用于计算 5 年 PE/PB 分位。"""

    __tablename__ = "valuation_history"
    __table_args__ = (
        UniqueConstraint("stock_code", "trade_date", name="uq_vh_stock_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    stock_code: Mapped[str] = mapped_column(ForeignKey("stocks.code"), index=True)
    trade_date: Mapped[date] = mapped_column(Date, index=True)
    close_price: Mapped[float | None] = mapped_column(_MONEY)
    pe_ttm: Mapped[float | None] = mapped_column(_RATIO)
    pb: Mapped[float | None] = mapped_column(_RATIO)
    ps_ttm: Mapped[float | None] = mapped_column(_RATIO)
    dividend_yield: Mapped[float | None] = mapped_column(_RATIO)
    market_cap: Mapped[float | None] = mapped_column(_MONEY)
    pe_percentile_5y: Mapped[float | None] = mapped_column(_RATIO)
    pb_percentile_5y: Mapped[float | None] = mapped_column(_RATIO)
