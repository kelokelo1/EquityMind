"""initial schema - 全部核心业务表

Revision ID: 0001_initial
Revises:
Create Date: 2026-11-30

"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

EMBEDDING_DIM = 1024  # 与 .env 中 EMBEDDING_DIM 保持一致，如更换 Embedding 模型需同步修改并重建迁移


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    # ---------------- 自选股与标的 ----------------
    op.create_table(
        "stocks",
        sa.Column("code", sa.String(20), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("market", sa.String(10), nullable=False),
        sa.Column("industry", sa.String(100)),
        sa.Column("sector", sa.String(100)),
        sa.Column("currency", sa.String(10), server_default="CNY"),
        sa.Column("last_synced_at", sa.DateTime(timezone=True)),
    )

    op.create_table(
        "watchlist_groups",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("sort_order", sa.Integer, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )

    op.create_table(
        "watchlist_items",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("group_id", sa.Uuid, sa.ForeignKey("watchlist_groups.id", ondelete="CASCADE")),
        sa.Column("stock_code", sa.String(20), sa.ForeignKey("stocks.code")),
        sa.Column("tags", sa.JSON, server_default="[]"),
        sa.Column("notes", sa.Text),
        sa.Column("added_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )

    # ---------------- 结构化财务表 ----------------
    money = sa.Numeric(20, 4)
    ratio = sa.Numeric(10, 6)

    op.create_table(
        "financial_statements",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("stock_code", sa.String(20), sa.ForeignKey("stocks.code")),
        sa.Column("report_date", sa.Date),
        sa.Column("report_year", sa.Integer),
        sa.Column("report_period", sa.String(4)),
        sa.Column("statement_type", sa.String(10)),
        sa.Column("revenue", money),
        sa.Column("net_profit", money),
        sa.Column("net_profit_deducted", money),
        sa.Column("gross_profit", money),
        sa.Column("operating_cash_flow", money),
        sa.Column("free_cash_flow", money),
        sa.Column("total_assets", money),
        sa.Column("total_liabilities", money),
        sa.Column("total_equity", money),
        sa.Column("cash_and_equivalents", money),
        sa.Column("short_term_debt", money),
        sa.Column("long_term_debt", money),
        sa.Column("accounts_receivable", money),
        sa.Column("inventory", money),
        sa.Column("goodwill", money),
        sa.Column("rd_expense", money),
        sa.Column("capex", money),
        sa.Column("raw_items", sa.JSON),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.UniqueConstraint("stock_code", "report_date", "statement_type", name="uq_fs_stock_date_type"),
    )
    op.create_index("ix_fs_stock_code", "financial_statements", ["stock_code"])
    op.create_index("ix_fs_report_date", "financial_statements", ["report_date"])
    op.create_index("ix_fs_report_year", "financial_statements", ["report_year"])

    op.create_table(
        "financial_metrics",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("stock_code", sa.String(20), sa.ForeignKey("stocks.code")),
        sa.Column("report_date", sa.Date),
        sa.Column("report_year", sa.Integer),
        sa.Column("report_period", sa.String(4)),
        sa.Column("roe", ratio),
        sa.Column("roa", ratio),
        sa.Column("gross_margin", ratio),
        sa.Column("net_margin", ratio),
        sa.Column("debt_to_asset", ratio),
        sa.Column("current_ratio", ratio),
        sa.Column("ocf_to_net_profit", ratio),
        sa.Column("revenue_yoy", ratio),
        sa.Column("net_profit_yoy", ratio),
        sa.Column("rd_ratio", ratio),
        sa.Column("receivable_yoy", ratio),
        sa.Column("inventory_turnover", ratio),
        sa.UniqueConstraint("stock_code", "report_date", name="uq_fm_stock_date"),
    )
    op.create_index("ix_fm_stock_code", "financial_metrics", ["stock_code"])
    op.create_index("ix_fm_report_date", "financial_metrics", ["report_date"])
    op.create_index("ix_fm_report_year", "financial_metrics", ["report_year"])

    op.create_table(
        "valuation_history",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("stock_code", sa.String(20), sa.ForeignKey("stocks.code")),
        sa.Column("trade_date", sa.Date),
        sa.Column("close_price", money),
        sa.Column("pe_ttm", ratio),
        sa.Column("pb", ratio),
        sa.Column("ps_ttm", ratio),
        sa.Column("dividend_yield", ratio),
        sa.Column("market_cap", money),
        sa.Column("pe_percentile_5y", ratio),
        sa.Column("pb_percentile_5y", ratio),
        sa.UniqueConstraint("stock_code", "trade_date", name="uq_vh_stock_date"),
    )
    op.create_index("ix_vh_stock_code", "valuation_history", ["stock_code"])
    op.create_index("ix_vh_trade_date", "valuation_history", ["trade_date"])

    # ---------------- 文档与父子混合 RAG 分块 ----------------
    op.create_table(
        "documents",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("stock_code", sa.String(20), sa.ForeignKey("stocks.code")),
        sa.Column("title", sa.String(255)),
        sa.Column("doc_type", sa.String(30)),
        sa.Column("report_year", sa.Integer),
        sa.Column("report_period", sa.String(4)),
        sa.Column("file_path", sa.String(500)),
        sa.Column("file_hash", sa.String(64), unique=True),
        sa.Column("page_count", sa.Integer),
        sa.Column("parse_status", sa.String(20), server_default="pending"),
        sa.Column("parse_error", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_index("ix_documents_stock_code", "documents", ["stock_code"])

    op.create_table(
        "document_chunks",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("document_id", sa.Uuid, sa.ForeignKey("documents.id", ondelete="CASCADE")),
        sa.Column("parent_id", sa.Uuid, sa.ForeignKey("document_chunks.id", ondelete="CASCADE")),
        sa.Column("is_parent", sa.Boolean, server_default=sa.text("false")),
        sa.Column("stock_code", sa.String(20)),
        sa.Column("doc_type", sa.String(30)),
        sa.Column("report_year", sa.Integer),
        sa.Column("report_period", sa.String(4)),
        sa.Column("chunk_type", sa.String(10)),
        sa.Column("section_path", sa.String(500)),
        sa.Column("page_number", sa.Integer),
        sa.Column("bbox_json", sa.JSON),
        sa.Column("content", sa.Text),
        sa.Column("markdown_table", sa.Text),
        sa.Column("token_count", sa.Integer),
        sa.Column("tsv", postgresql_tsvector()),
        sa.Column("embedding", Vector(EMBEDDING_DIM)),
    )
    op.create_index("ix_dc_document_id", "document_chunks", ["document_id"])
    op.create_index("ix_dc_parent_id", "document_chunks", ["parent_id"])
    op.create_index("ix_dc_stock_code", "document_chunks", ["stock_code"])
    op.create_index("ix_dc_doc_type", "document_chunks", ["doc_type"])
    op.create_index("ix_dc_report_year", "document_chunks", ["report_year"])
    op.create_index("ix_dc_report_period", "document_chunks", ["report_period"])
    op.create_index("ix_dc_meta_composite", "document_chunks", ["stock_code", "doc_type", "report_year", "report_period"])
    op.execute("CREATE INDEX ix_dc_tsv_gin ON document_chunks USING GIN (tsv)")
    op.execute(f"CREATE INDEX ix_dc_embedding_hnsw ON document_chunks USING hnsw (embedding vector_cosine_ops)")

    # ---------------- 对话、研报、投资假设 ----------------
    op.create_table(
        "chat_sessions",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("title", sa.String(255), server_default="新对话"),
        sa.Column("scope_stock_codes", sa.JSON, server_default="[]"),
        sa.Column("scope_document_ids", sa.JSON, server_default="[]"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )

    op.create_table(
        "chat_messages",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("session_id", sa.Uuid, sa.ForeignKey("chat_sessions.id", ondelete="CASCADE")),
        sa.Column("role", sa.String(20)),
        sa.Column("content", sa.Text),
        sa.Column("citations_json", sa.JSON, server_default="[]"),
        sa.Column("charts_json", sa.JSON, server_default="[]"),
        sa.Column("sql_records_json", sa.JSON, server_default="[]"),
        sa.Column("tool_calls_json", sa.JSON, server_default="[]"),
        sa.Column("trace_id", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_index("ix_cm_session_id", "chat_messages", ["session_id"])

    op.create_table(
        "research_reports",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("stock_code", sa.String(20), sa.ForeignKey("stocks.code")),
        sa.Column("title", sa.String(255)),
        sa.Column("perspective", sa.String(100)),
        sa.Column("thread_id", sa.String(64)),
        sa.Column("status", sa.String(20), server_default="planning"),
        sa.Column("outline_json", sa.JSON),
        sa.Column("user_feedback", sa.Text),
        sa.Column("red_flag_audit_json", sa.JSON),
        sa.Column("content_markdown", sa.Text),
        sa.Column("citations_json", sa.JSON, server_default="[]"),
        sa.Column("verification_report_json", sa.JSON),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_index("ix_rr_stock_code", "research_reports", ["stock_code"])
    op.create_index("ix_rr_thread_id", "research_reports", ["thread_id"])

    op.create_table(
        "investment_theses",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("stock_code", sa.String(20), sa.ForeignKey("stocks.code")),
        sa.Column("title", sa.String(255)),
        sa.Column("hypothesis", sa.Text),
        sa.Column("target_metrics_json", sa.JSON),
        sa.Column("status", sa.String(20), server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_index("ix_it_stock_code", "investment_theses", ["stock_code"])

    op.create_table(
        "thesis_evaluations",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("thesis_id", sa.Uuid, sa.ForeignKey("investment_theses.id", ondelete="CASCADE")),
        sa.Column("trigger_source", sa.String(255)),
        sa.Column("verdict", sa.String(20)),
        sa.Column("reasoning_markdown", sa.Text),
        sa.Column("citations_json", sa.JSON, server_default="[]"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_index("ix_te_thesis_id", "thesis_evaluations", ["thesis_id"])

    # ---------------- 后台任务、告警、可观测性 ----------------
    op.create_table(
        "background_jobs",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("job_type", sa.String(30)),
        sa.Column("payload", sa.JSON),
        sa.Column("status", sa.String(20), server_default="queued"),
        sa.Column("progress", sa.Integer, server_default="0"),
        sa.Column("progress_msg", sa.String(255)),
        sa.Column("attempts", sa.Integer, server_default="0"),
        sa.Column("max_attempts", sa.Integer, server_default="3"),
        sa.Column("run_after", sa.DateTime(timezone=True)),
        sa.Column("locked_at", sa.DateTime(timezone=True)),
        sa.Column("locked_by", sa.String(100)),
        sa.Column("result_json", sa.JSON),
        sa.Column("error_message", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_index("ix_bj_job_type", "background_jobs", ["job_type"])
    op.create_index("ix_bj_status", "background_jobs", ["status"])

    op.create_table(
        "alert_rules",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("stock_code", sa.String(20), sa.ForeignKey("stocks.code")),
        sa.Column("rule_type", sa.String(30)),
        sa.Column("threshold_json", sa.JSON),
        sa.Column("channel", sa.String(20), server_default="in_app"),
        sa.Column("webhook_url", sa.String(500)),
        sa.Column("is_enabled", sa.Boolean, server_default=sa.text("true")),
        sa.Column("last_triggered_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_ar_stock_code", "alert_rules", ["stock_code"])

    op.create_table(
        "alert_notifications",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("rule_id", sa.Uuid, sa.ForeignKey("alert_rules.id", ondelete="CASCADE")),
        sa.Column("stock_code", sa.String(20)),
        sa.Column("title", sa.String(255)),
        sa.Column("summary_markdown", sa.Text),
        sa.Column("is_read", sa.Boolean, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_index("ix_an_rule_id", "alert_notifications", ["rule_id"])
    op.create_index("ix_an_stock_code", "alert_notifications", ["stock_code"])

    op.create_table(
        "agent_traces",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("trace_id", sa.String(64)),
        sa.Column("parent_span_id", sa.String(64)),
        sa.Column("source_type", sa.String(20)),
        sa.Column("source_id", sa.String(64)),
        sa.Column("node_name", sa.String(100)),
        sa.Column("span_type", sa.String(20)),
        sa.Column("input_summary", sa.JSON),
        sa.Column("output_summary", sa.JSON),
        sa.Column("latency_ms", sa.Integer),
        sa.Column("prompt_tokens", sa.Integer),
        sa.Column("completion_tokens", sa.Integer),
        sa.Column("cost_usd", sa.Float),
        sa.Column("status", sa.String(20), server_default="success"),
        sa.Column("error", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_index("ix_at_trace_id", "agent_traces", ["trace_id"])
    op.create_index("ix_at_created_at", "agent_traces", ["created_at"])

    op.create_table(
        "eval_runs",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("run_name", sa.String(100)),
        sa.Column("strategy_config", sa.JSON),
        sa.Column("metrics_summary", sa.JSON),
        sa.Column("details_json", sa.JSON),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )

    # ---------------- 只读角色授权（表已创建完毕后统一授权）----------------
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'equity_readonly') THEN
                GRANT SELECT ON stocks, financial_statements, financial_metrics, valuation_history TO equity_readonly;
            END IF;
        END
        $$;
        """
    )


def postgresql_tsvector() -> sa.types.TypeEngine:
    from sqlalchemy.dialects.postgresql import TSVECTOR

    return TSVECTOR()


def downgrade() -> None:
    op.drop_table("eval_runs")
    op.drop_table("agent_traces")
    op.drop_table("alert_notifications")
    op.drop_table("alert_rules")
    op.drop_table("background_jobs")
    op.drop_table("thesis_evaluations")
    op.drop_table("investment_theses")
    op.drop_table("research_reports")
    op.drop_table("chat_messages")
    op.drop_table("chat_sessions")
    op.drop_table("document_chunks")
    op.drop_table("documents")
    op.drop_table("valuation_history")
    op.drop_table("financial_metrics")
    op.drop_table("financial_statements")
    op.drop_table("watchlist_items")
    op.drop_table("watchlist_groups")
    op.drop_table("stocks")
