"""Pydantic 请求/响应模型：对话、研报、投资假设。"""
from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel


class ChatSessionCreate(BaseModel):
    title: str = "新对话"
    scope_stock_codes: list[str] = []
    scope_document_ids: list[str] = []


class ChatSessionOut(BaseModel):
    id: uuid.UUID
    title: str
    scope_stock_codes: list | None
    scope_document_ids: list | None
    created_at: datetime

    class Config:
        from_attributes = True


class ChatTurnRequest(BaseModel):
    session_id: uuid.UUID
    question: str


class ResearchCreateRequest(BaseModel):
    stock_code: str
    title: str
    perspective: str
    document_ids: list[str] | None = None


class ResearchApprovalRequest(BaseModel):
    report_id: uuid.UUID
    outline: dict | None = None
    feedback: str | None = None


class ResearchReportOut(BaseModel):
    id: uuid.UUID
    stock_code: str
    title: str
    perspective: str
    status: str
    outline_json: dict | None
    red_flag_audit_json: dict | None = None
    content_markdown: str | None
    citations_json: list | None = None
    verification_report_json: dict | None
    created_at: datetime

    class Config:
        from_attributes = True
