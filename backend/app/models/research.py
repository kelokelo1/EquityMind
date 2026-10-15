"""对话、深度研报与投资假设相关 ORM 模型。"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ChatSession(Base):
    __tablename__ = "chat_sessions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(255), default="新对话")
    scope_stock_codes: Mapped[list | None] = mapped_column(JSON, default=list)
    scope_document_ids: Mapped[list | None] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("chat_sessions.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(20))  # user/assistant/tool
    content: Mapped[str] = mapped_column(Text)
    citations_json: Mapped[list | None] = mapped_column(JSON, default=list)
    charts_json: Mapped[list | None] = mapped_column(JSON, default=list)
    sql_records_json: Mapped[list | None] = mapped_column(JSON, default=list)
    tool_calls_json: Mapped[list | None] = mapped_column(JSON, default=list)
    trace_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")


class ResearchReport(Base):
    __tablename__ = "research_reports"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    stock_code: Mapped[str] = mapped_column(ForeignKey("stocks.code"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    perspective: Mapped[str] = mapped_column(String(100))
    thread_id: Mapped[str] = mapped_column(String(64), index=True)  # 关联 LangGraph Checkpoint
    status: Mapped[str] = mapped_column(String(20), default="planning")
    outline_json: Mapped[dict | None] = mapped_column(JSON)
    user_feedback: Mapped[str | None] = mapped_column(Text)
    red_flag_audit_json: Mapped[dict | None] = mapped_column(JSON)
    content_markdown: Mapped[str | None] = mapped_column(Text)
    citations_json: Mapped[list | None] = mapped_column(JSON, default=list)
    verification_report_json: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
