"""LangGraph 图的共享状态定义与 Checkpoint Saver 工厂。"""
from __future__ import annotations

from contextlib import AsyncExitStack
from typing import Annotated, Any, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_checkpointer = None
_checkpointer_stack: AsyncExitStack | None = None


async def get_checkpointer():
    """返回全局唯一的 LangGraph Checkpointer（优先 AsyncPostgresSaver，环境不兼容时优雅降级为 MemorySaver）。"""
    global _checkpointer, _checkpointer_stack
    if _checkpointer is not None:
        return _checkpointer
    try:
        conn_str = settings.database_url.replace("postgresql+asyncpg://", "postgresql://")
        stack = AsyncExitStack()
        saver = await stack.enter_async_context(AsyncPostgresSaver.from_conn_string(conn_str))
        await saver.setup()
        _checkpointer_stack = stack
        _checkpointer = saver
        return _checkpointer
    except Exception as exc:  # noqa: BLE001 - 如 Windows ProactorEventLoop 不支持 psycopg async 时降级
        logger.warning("postgres_checkpointer_unavailable_fallback_memory", error=str(exc))
        _checkpointer = MemorySaver()
        return _checkpointer


def _merge_dicts(a: dict, b: dict) -> dict:
    merged = dict(a or {})
    merged.update(b or {})
    return merged


class CopilotState(TypedDict, total=False):
    """双栏问答 Copilot 图状态。"""

    trace_id: str
    session_id: str
    question: str
    scope_stock_codes: list[str]
    scope_document_ids: list[str]
    route: list[str]  # 路由决定要跑的工具：rag_search/text2sql_query/python_calculator/filing_diff
    rag_results: list[dict]
    sql_result: dict | None
    calc_result: dict | None
    diff_result: dict | None
    answer_text: str
    citations: list[dict]
    _evidence: list[dict]
    _news: list[dict]
    charts: list[dict]


class ResearchState(TypedDict, total=False):
    """深度研报多 Agent 图状态。"""

    trace_id: str
    report_id: str
    stock_code: str
    perspective: str
    document_ids: list[str]
    outline: dict | None
    user_feedback: str | None
    approved: bool
    quant_result: dict | None
    filing_result: dict | None
    external_result: dict | None
    red_flag_audit: dict | None
    content_markdown: str
    citations: list[dict]
    _evidence: list[dict]
    _news: list[dict]
    verification_report: dict | None
