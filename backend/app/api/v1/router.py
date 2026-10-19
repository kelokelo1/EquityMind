"""v1 API 路由聚合入口。"""
from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import alerts, auth, chat, documents, financials, market, observability, paper, quotes, research, settings as user_settings, watchlist

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth.router)
api_router.include_router(market.router)
api_router.include_router(quotes.router)
api_router.include_router(watchlist.router)
api_router.include_router(financials.router)
api_router.include_router(documents.router)
api_router.include_router(chat.router)
api_router.include_router(research.router)
api_router.include_router(alerts.router)
api_router.include_router(observability.router)
api_router.include_router(paper.router)
api_router.include_router(user_settings.router)
