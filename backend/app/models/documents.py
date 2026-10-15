"""文档与父子混合 RAG 分块表 ORM 模型。"""
from __future__ import annotations

import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.core.config import settings
from app.core.database import Base


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    stock_code: Mapped[str] = mapped_column(ForeignKey("stocks.code"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    doc_type: Mapped[str] = mapped_column(String(30))  # annual_report/quarterly_report/prospectus/broker_report/announcement
    report_year: Mapped[int | None] = mapped_column(Integer)
    report_period: Mapped[str | None] = mapped_column(String(4))
    file_path: Mapped[str] = mapped_column(String(500))
    file_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    page_count: Mapped[int | None] = mapped_column(Integer)
    parse_status: Mapped[str] = mapped_column(String(20), default="pending")  # pending/parsing/indexed/failed
    parse_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")


class DocumentChunk(Base):
    """父子混合分块：is_parent=True 的记录是完整上下文父块，子块通过 parent_id 关联，
    用于细粒度向量/全文检索命中后回溯召回完整父块上下文。"""

    __tablename__ = "document_chunks"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("document_chunks.id", ondelete="CASCADE"), index=True)
    is_parent: Mapped[bool] = mapped_column(Boolean, default=False)

    stock_code: Mapped[str] = mapped_column(String(20), index=True)
    doc_type: Mapped[str] = mapped_column(String(30), index=True)
    report_year: Mapped[int | None] = mapped_column(Integer, index=True)
    report_period: Mapped[str | None] = mapped_column(String(4), index=True)

    chunk_type: Mapped[str] = mapped_column(String(10))  # text/table/heading
    section_path: Mapped[str | None] = mapped_column(String(500))
    page_number: Mapped[int | None] = mapped_column(Integer)

    bbox_json: Mapped[list | None] = mapped_column(JSON)
    content: Mapped[str] = mapped_column(Text)
    markdown_table: Mapped[str | None] = mapped_column(Text)
    token_count: Mapped[int | None] = mapped_column(Integer)

    tsv: Mapped[str | None] = mapped_column(TSVECTOR)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(settings.embedding_dim))
