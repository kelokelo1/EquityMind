"""轻量级可观测性追踪器。

每次对话、研报生成、假设评估的完整执行过程都会产生一棵 Span 树；本模块
提供统一的上下文管理器 `trace_span`，节点进入/退出时自动写入
`agent_traces` 表，记录耗时、Token、估算成本、SQL 语句、RAG 召回信息等。
"""
from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.llm import LLMUsage
from app.core.logging import get_logger
from app.models.ops import AgentTrace

logger = get_logger(__name__)


def new_trace_id() -> str:
    return uuid.uuid4().hex


@asynccontextmanager
async def trace_span(
    db: AsyncSession,
    *,
    trace_id: str,
    source_type: str,
    source_id: str,
    node_name: str,
    span_type: str,
    parent_span_id: str | None = None,
    input_summary: dict[str, Any] | None = None,
) -> AsyncIterator["SpanRecorder"]:
    """包裹一个 LangGraph 节点 / 工具调用 / SQL 执行 / 检索步骤，自动记录耗时与结果。

    用法：
        async with trace_span(db, trace_id=tid, source_type="chat", source_id=session_id,
                               node_name="rag_search", span_type="retriever") as span:
            result = await do_something()
            span.set_output({"hits": len(result)})
    """
    span_id = uuid.uuid4().hex
    started = time.monotonic()
    recorder = SpanRecorder(span_id=span_id)
    error: str | None = None
    try:
        yield recorder
    except Exception as exc:  # noqa: BLE001 - 需要记录异常后继续向上抛出
        error = str(exc)
        recorder.status = "error"
        raise
    finally:
        latency_ms = int((time.monotonic() - started) * 1000)
        trace = AgentTrace(
            trace_id=trace_id,
            parent_span_id=parent_span_id,
            source_type=source_type,
            source_id=source_id,
            node_name=node_name,
            span_type=span_type,
            input_summary=input_summary or {},
            output_summary=recorder.output_summary,
            latency_ms=latency_ms,
            prompt_tokens=recorder.usage.prompt_tokens if recorder.usage else None,
            completion_tokens=recorder.usage.completion_tokens if recorder.usage else None,
            cost_usd=recorder.usage.cost_usd if recorder.usage else None,
            status=recorder.status,
            error=error,
        )
        db.add(trace)
        try:
            await db.commit()
        except Exception as commit_exc:  # noqa: BLE001 - Trace 写入失败不应影响主业务
            logger.warning("trace_commit_failed", error=str(commit_exc))
            await db.rollback()


class SpanRecorder:
    def __init__(self, span_id: str) -> None:
        self.span_id = span_id
        self.status = "success"
        self.output_summary: dict[str, Any] = {}
        self.usage: LLMUsage | None = None

    def set_output(self, summary: dict[str, Any]) -> None:
        self.output_summary = summary

    def set_usage(self, usage: LLMUsage) -> None:
        self.usage = usage
