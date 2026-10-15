"""Pydantic 请求/响应模型：自选股。"""
from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel


class StockOut(BaseModel):
    code: str
    name: str
    market: str
    industry: str | None = None
    sector: str | None = None
    currency: str
    last_synced_at: datetime | None = None

    class Config:
        from_attributes = True


class WatchlistGroupCreate(BaseModel):
    name: str
    sort_order: int = 0


class WatchlistGroupOut(BaseModel):
    id: uuid.UUID
    name: str
    sort_order: int
    created_at: datetime

    class Config:
        from_attributes = True


class WatchlistItemCreate(BaseModel):
    group_id: uuid.UUID
    stock_code: str
    name: str | None = None  # 快捷添加时由搜索结果带上股票简称，避免新标的名称暂时显示为代码
    tags: list[str] | None = None
    notes: str | None = None


class WatchlistItemOut(BaseModel):
    id: uuid.UUID
    group_id: uuid.UUID
    stock_code: str
    tags: list[str] | None = None
    notes: str | None = None
    added_at: datetime
    stock: StockOut | None = None

    class Config:
        from_attributes = True
