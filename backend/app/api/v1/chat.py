"""对话路由：结构化 SSE 流式问答（Copilot 图）与任务进度 SSE 订阅。"""
from __future__ import annotations

import asyncio
import json
import uuid

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.copilot_graph import run_copilot_turn
from app.core.database import AsyncSessionLocal, get_db
from app.models.research import ChatMessage, ChatSession
from app.schemas.research import ChatSessionCreate, ChatSessionOut, ChatTurnRequest
from app.services.jobs.progress import job_channel
from app.services.tracing.tracer import new_trace_id

router = APIRouter(prefix="/chat", tags=["chat"])


def _sse_format(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str, ensure_ascii=False)}\n\n"


@router.get("/sessions")
async def list_sessions(document_id: str | None = None, db: AsyncSession = Depends(get_db)):
    """返回最近对话会话列表；传入 document_id 时仅返回绑定该文档的历史会话。"""
    rows = (await db.execute(select(ChatSession).order_by(ChatSession.updated_at.desc()).limit(50))).scalars().all()
    out = []
    for r in rows:
        doc_ids = [str(x) for x in (r.scope_document_ids or [])]
        if document_id and document_id not in doc_ids:
            continue
        out.append(
            {
                "id": str(r.id),
                "title": r.title,
                "scope_stock_codes": r.scope_stock_codes or [],
                "scope_document_ids": doc_ids,
                "created_at": r.created_at,
                "updated_at": r.updated_at,
            }
        )
    return out


@router.delete("/sessions/{session_id}")
async def delete_session(session_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    session = (await db.execute(select(ChatSession).where(ChatSession.id == session_id))).scalar_one_or_none()
    if session is not None:
        await db.delete(session)
        await db.commit()
    return {"ok": True}


@router.post("/sessions", response_model=ChatSessionOut)
async def create_session(payload: ChatSessionCreate, db: AsyncSession = Depends(get_db)):
    session = ChatSession(title=payload.title, scope_stock_codes=payload.scope_stock_codes, scope_document_ids=payload.scope_document_ids)
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return session


@router.get("/sessions/{session_id}/messages")
async def get_messages(session_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    rows = (
        await db.execute(select(ChatMessage).where(ChatMessage.session_id == session_id).order_by(ChatMessage.created_at))
    ).scalars().all()
    return [
        {
            "id": str(r.id), "role": r.role, "content": r.content, "citations": r.citations_json,
            "charts": r.charts_json, "created_at": r.created_at,
        }
        for r in rows
    ]


@router.post("/turn")
async def chat_turn(payload: ChatTurnRequest):
    """结构化 SSE 流式问答入口，按文档约定的事件序列（status/tool_start/tool_end/sql_result/chart/citation/token/done）推送。"""

    async def event_generator():
        queue: asyncio.Queue = asyncio.Queue()

        async def emit(event: str, data: dict) -> None:
            await queue.put((event, data))

        trace_id = new_trace_id()

        async def run_graph():
            session = (
                await _load_scope(payload.session_id)
            )
            initial_state = {
                "trace_id": trace_id,
                "session_id": str(payload.session_id),
                "question": payload.question,
                "scope_stock_codes": session.get("scope_stock_codes", []),
                "scope_document_ids": session.get("scope_document_ids", []),
            }
            final_state = await run_copilot_turn(initial_state, emit)
            await _persist_turn(payload.session_id, payload.question, final_state, trace_id)
            await queue.put(None)

        task = asyncio.create_task(run_graph())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                event, data = item
                yield _sse_format(event, data)
        finally:
            await task

    return StreamingResponse(event_generator(), media_type="text/event-stream")


async def _load_scope(session_id: uuid.UUID) -> dict:
    async with AsyncSessionLocal() as db:
        session = (await db.execute(select(ChatSession).where(ChatSession.id == session_id))).scalar_one_or_none()
        if session is None:
            return {}
        return {"scope_stock_codes": session.scope_stock_codes or [], "scope_document_ids": session.scope_document_ids or []}


def _jsonable(value):
    """SQL 结果里常有 Decimal / date，直接写 JSON 列会报错导致整轮对话丢失，先统一转成可序列化类型。"""
    from decimal import Decimal

    def _default(o):
        if isinstance(o, Decimal):
            return float(o)
        return str(o)

    return json.loads(json.dumps(value, ensure_ascii=False, default=_default))


async def _persist_turn(session_id: uuid.UUID, question: str, final_state: dict, trace_id: str) -> None:
    async with AsyncSessionLocal() as db:
        db.add(ChatMessage(session_id=session_id, role="user", content=question, trace_id=trace_id))
        db.add(
            ChatMessage(
                session_id=session_id,
                role="assistant",
                content=final_state.get("answer_text", ""),
                citations_json=_jsonable(final_state.get("citations", [])),
                charts_json=_jsonable(final_state.get("charts", [])),
                sql_records_json=_jsonable([final_state["sql_result"]] if final_state.get("sql_result") else []),
                trace_id=trace_id,
            )
        )
        await db.commit()


@router.get("/jobs/{job_id}/progress")
async def job_progress_stream(job_id: str):
    """订阅 Redis Pub/Sub 频道，实时转发某个后台任务（财报同步/文档解析等）的进度百分比。"""

    async def event_generator():
        from app.core.redis import get_redis

        client = get_redis()
        pubsub = client.pubsub()
        await pubsub.subscribe(job_channel(job_id))
        try:
            async for message in pubsub.listen():
                if message["type"] != "message":
                    continue
                data = json.loads(message["data"])
                yield _sse_format("progress", data)
                if data.get("status") in {"completed", "failed"}:
                    break
        finally:
            await pubsub.unsubscribe(job_channel(job_id))
            await client.aclose()

    return StreamingResponse(event_generator(), media_type="text/event-stream")
