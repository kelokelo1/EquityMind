"""自选股与标的相关 ORM 模型。"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.core.database import Base


class Stock(Base):
    """标的主数据表，code 覆盖 A 股（600519.SH）、港股/美股（AAPL）等多市场格式。"""

    __tablename__ = "stocks"

    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    market: Mapped[str] = mapped_column(String(10), nullable=False)  # CN / HK / US
    industry: Mapped[str | None] = mapped_column(String(100))
    sector: Mapped[str | None] = mapped_column(String(100))
    currency: Mapped[str] = mapped_column(String(10), default="CNY")
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    watchlist_items: Mapped[list["WatchlistItem"]] = relationship(back_populates="stock")


class WatchlistGroup(Base):
    __tablename__ = "watchlist_groups"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    items: Mapped[list["WatchlistItem"]] = relationship(back_populates="group", cascade="all, delete-orphan")


class WatchlistItem(Base):
    __tablename__ = "watchlist_items"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("watchlist_groups.id", ondelete="CASCADE"))
    stock_code: Mapped[str] = mapped_column(ForeignKey("stocks.code"))
    tags: Mapped[dict | list | None] = mapped_column(JSON, default=list)
    notes: Mapped[str | None] = mapped_column(Text)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    group: Mapped[WatchlistGroup] = relationship(back_populates="items")
    stock: Mapped[Stock] = relationship(back_populates="watchlist_items")
