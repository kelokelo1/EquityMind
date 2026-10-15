"""集中导入全部 ORM 模型，供 Alembic autogenerate 与应用启动时注册元数据使用。"""
from app.models.documents import Document, DocumentChunk
from app.models.financials import FinancialMetric, FinancialStatement, ValuationHistory
from app.models.ops import AgentTrace, AlertNotification, AlertRule, BackgroundJob, EvalRun
from app.models.research import ChatMessage, ChatSession, ResearchReport
from app.models.paper import PaperAccount, PaperTrade
from app.models.watchlist import Stock, WatchlistGroup, WatchlistItem

__all__ = [
    "Stock",
    "WatchlistGroup",
    "WatchlistItem",
    "FinancialStatement",
    "FinancialMetric",
    "ValuationHistory",
    "Document",
    "DocumentChunk",
    "ChatSession",
    "ChatMessage",
    "ResearchReport",
    "BackgroundJob",
    "AlertRule",
    "AlertNotification",
    "AgentTrace",
    "EvalRun",
    "PaperAccount",
    "PaperTrade",
]
