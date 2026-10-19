"""自选股分组与标的管理路由。"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.models.watchlist import Stock, WatchlistGroup, WatchlistItem
from app.schemas.watchlist import WatchlistGroupCreate, WatchlistGroupOut, WatchlistItemCreate, WatchlistItemOut
from app.services.market_data.provider import infer_market

router = APIRouter(prefix="/watchlist", tags=["watchlist"])


@router.get("/groups", response_model=list[WatchlistGroupOut])
async def list_groups(db: AsyncSession = Depends(get_db)):
    groups = (await db.execute(select(WatchlistGroup).order_by(WatchlistGroup.sort_order))).scalars().all()
    return groups


@router.post("/groups", response_model=WatchlistGroupOut)
async def create_group(payload: WatchlistGroupCreate, db: AsyncSession = Depends(get_db)):
    group = WatchlistGroup(name=payload.name, sort_order=payload.sort_order)
    db.add(group)
    await db.commit()
    await db.refresh(group)
    return group


@router.get("/items", response_model=list[WatchlistItemOut])
async def list_items(group_id: uuid.UUID | None = None, db: AsyncSession = Depends(get_db)):
    stmt = select(WatchlistItem).options(selectinload(WatchlistItem.stock))
    if group_id:
        stmt = stmt.where(WatchlistItem.group_id == group_id)
    items = (await db.execute(stmt)).scalars().all()
    return items


@router.post("/items", response_model=WatchlistItemOut)
async def add_item(payload: WatchlistItemCreate, db: AsyncSession = Depends(get_db)):
    from app.models.ops import BackgroundJob

    code = payload.stock_code.strip().upper()

    # 同一分组内重复添加时直接返回已有记录（快捷添加按钮可能被连续点击）
    existing = (
        await db.execute(
            select(WatchlistItem)
            .options(selectinload(WatchlistItem.stock))
            .where(WatchlistItem.group_id == payload.group_id, WatchlistItem.stock_code == code)
        )
    ).scalars().first()
    if existing is not None:
        return existing

    stock = (await db.execute(select(Stock).where(Stock.code == code))).scalar_one_or_none()
    if stock is None:
        stock = Stock(code=code, name=payload.name or code, market=infer_market(code))
        db.add(stock)
    elif payload.name and stock.name == stock.code:
        stock.name = payload.name

    item = WatchlistItem(group_id=payload.group_id, stock_code=code, tags=payload.tags or [], notes=payload.notes)
    db.add(item)

    # 添加自选股时自动入队财务同步任务
    job = BackgroundJob(job_type="sync_financials", payload={"stock_code": code, "years": 10})
    db.add(job)
    await db.commit()

    # 重新查询并预加载 stock 关联，避免响应序列化阶段触发异步懒加载（MissingGreenlet 错误）
    item = (
        await db.execute(select(WatchlistItem).options(selectinload(WatchlistItem.stock)).where(WatchlistItem.id == item.id))
    ).scalar_one()

    from app.services.jobs.enqueue import enqueue_sync_financials

    await enqueue_sync_financials(str(job.id), code, 10)

    return item


@router.delete("/items/{item_id}")
async def remove_item(item_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    item = (await db.execute(select(WatchlistItem).where(WatchlistItem.id == item_id))).scalar_one_or_none()
    if item is None:
        raise HTTPException(404, "自选股记录不存在")
    await db.delete(item)
    await db.commit()
    return {"ok": True}
