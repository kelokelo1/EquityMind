"""LLM / Embedding / Reranker 统一调用工厂，全面兼容 OpenAI 协议接口。

通过 .env 里的 LLM_BASE_URL / EMBEDDING_BASE_URL / RERANKER_* 配置即可无缝
切换 DeepSeek、Qwen、OpenAI、Gemini（OpenAI 兼容网关）或本地 vLLM/Ollama，
业务代码永远只依赖本模块暴露的函数，不直接 import openai。

本模块同时承担 Token 计费拦截：每次调用都会把 prompt/completion token 数
与估算费用写入 `app.services.tracing`，供可观测性看板统计每日 Token/成本。
"""
from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
from openai import AsyncOpenAI, BadRequestError
from tenacity import retry, retry_if_not_exception_type, stop_after_attempt, wait_exponential

from app.core.config import settings
from app.core.logging import get_logger
from app.core.redis import RateLimitExceeded, RateLimiter

logger = get_logger(__name__)

_llm_client = AsyncOpenAI(base_url=settings.llm_base_url, api_key=settings.llm_api_key, timeout=120.0)
_embedding_client = AsyncOpenAI(base_url=settings.embedding_base_url, api_key=settings.embedding_api_key, timeout=60.0)

_llm_rate_limiter = RateLimiter("llm_calls", max_calls=settings.llm_rate_limit_per_minute, window_seconds=60)

# bge-large-zh-v1.5 单条输入实测约 500~512 token 上限；按中文 1 字 ≈ 1 token 保守估算，
# 留足余量取 460 token（最长不超过 900 字符）作为最后防线截断阈值，防止整批被 400 拒绝。
_MAX_EMBEDDING_INPUT_TOKENS = 460
_MAX_EMBEDDING_INPUT_CHARS = 900


def _truncate_for_embedding(text: str) -> str:
    from app.services.rag.chunker import _estimate_tokens

    cleaned = (text or "").replace("\x00", "").strip()
    if not cleaned:
        return " "
    if len(cleaned) > _MAX_EMBEDDING_INPUT_CHARS:
        cleaned = cleaned[:_MAX_EMBEDDING_INPUT_CHARS]
    if _estimate_tokens(cleaned) <= _MAX_EMBEDDING_INPUT_TOKENS:
        return cleaned
    lo, hi = 1, len(cleaned)
    best = 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if _estimate_tokens(cleaned[:mid]) <= _MAX_EMBEDDING_INPUT_TOKENS:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return cleaned[:best]

# 粗略的 USD/1K tokens 估算表，仅用于可观测性看板展示成本趋势，不追求绝对精确
_COST_PER_1K_TOKENS_USD = {
    # DeepSeek V3.2 官方价：输入 0.28 美元/百万 token（未命中缓存），输出 0.42 美元/百万 token
    "default": {"prompt": 0.00028, "completion": 0.00042},
}

_pending_traces: set = set()


def _caller_name() -> str:
    """找到调用 LLM 的业务函数名，作为 Trace 节点名。"""
    import sys

    f = sys._getframe(1)
    while f is not None:
        mod = f.f_globals.get("__name__", "")
        if not (mod.startswith(("tenacity", "asyncio", "app.core.llm", "contextlib")) or mod == __name__):
            return f.f_code.co_name
        f = f.f_back
    return "llm"


def _record_trace(node: str, model: str, usage: "LLMUsage", status: str = "success", error: str | None = None) -> None:
    """每次 LLM 调用写一条 agent_traces，后台异步落库，失败不影响业务。"""
    import asyncio

    async def _write() -> None:
        try:
            from app.core.database import AsyncSessionLocal
            from app.models.ops import AgentTrace

            async with AsyncSessionLocal() as db:
                db.add(
                    AgentTrace(
                        trace_id=uuid.uuid4().hex,
                        source_type="llm",
                        source_id=model,
                        node_name=node[:100],
                        span_type="llm",
                        input_summary={},
                        output_summary={},
                        latency_ms=usage.latency_ms,
                        prompt_tokens=usage.prompt_tokens,
                        completion_tokens=usage.completion_tokens,
                        cost_usd=usage.cost_usd,
                        status=status,
                        error=error,
                    )
                )
                await db.commit()
        except Exception as exc:  # noqa: BLE001
            logger.warning("llm_trace_write_failed", error=str(exc))

    try:
        task = asyncio.get_running_loop().create_task(_write())
        _pending_traces.add(task)
        task.add_done_callback(_pending_traces.discard)
    except RuntimeError:
        pass


def _estimate_cost(prompt_tokens: int, completion_tokens: int) -> float:
    rates = _COST_PER_1K_TOKENS_USD["default"]
    return (prompt_tokens / 1000) * rates["prompt"] + (completion_tokens / 1000) * rates["completion"]


class LLMUsage:
    """单次调用的用量与耗时记录，供调用方写入 Trace。"""

    def __init__(self) -> None:
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.latency_ms = 0
        self.cost_usd = 0.0


@retry(wait=wait_exponential(multiplier=1, min=1, max=10), stop=stop_after_attempt(3))
async def chat_complete(
    messages: list[dict[str, Any]],
    *,
    model: str | None = None,
    temperature: float = 0.3,
    fast: bool = False,
    **kwargs: Any,
) -> tuple[str, LLMUsage]:
    """非流式对话补全，返回 (内容, 用量)。失败时自动重试 3 次（指数退避）。"""
    try:
        await _llm_rate_limiter.acquire()
    except RateLimitExceeded as exc:
        logger.warning("llm_rate_limited", error=str(exc))
        raise

    chosen_model = model or (settings.llm_fast_model if fast else settings.llm_model)
    node = _caller_name()
    started = time.monotonic()
    try:
        response = await _llm_client.chat.completions.create(
            model=chosen_model, messages=messages, temperature=temperature, **kwargs
        )
    except Exception as exc:
        failed = LLMUsage()
        failed.latency_ms = int((time.monotonic() - started) * 1000)
        _record_trace(node, chosen_model, failed, "error", str(exc)[:500])
        raise
    usage = LLMUsage()
    usage.latency_ms = int((time.monotonic() - started) * 1000)
    if response.usage:
        usage.prompt_tokens = response.usage.prompt_tokens or 0
        usage.completion_tokens = response.usage.completion_tokens or 0
        usage.cost_usd = _estimate_cost(usage.prompt_tokens, usage.completion_tokens)
    content = response.choices[0].message.content or ""
    _record_trace(node, chosen_model, usage)
    return content, usage


async def chat_stream(
    messages: list[dict[str, Any]],
    *,
    model: str | None = None,
    temperature: float = 0.3,
    fast: bool = False,
    **kwargs: Any,
) -> AsyncIterator[str]:
    """流式对话补全，逐 token 产出文本片段，供 SSE `token` 事件实时推送。"""
    await _llm_rate_limiter.acquire()
    chosen_model = model or (settings.llm_fast_model if fast else settings.llm_model)
    node = _caller_name()
    started = time.monotonic()
    usage = LLMUsage()
    stream = await _llm_client.chat.completions.create(
        model=chosen_model, messages=messages, temperature=temperature, stream=True,
        stream_options={"include_usage": True}, **kwargs
    )
    try:
        async for chunk in stream:
            if getattr(chunk, "usage", None):
                usage.prompt_tokens = chunk.usage.prompt_tokens or 0
                usage.completion_tokens = chunk.usage.completion_tokens or 0
            delta = chunk.choices[0].delta.content if chunk.choices else None
            if delta:
                yield delta
    finally:
        usage.latency_ms = int((time.monotonic() - started) * 1000)
        usage.cost_usd = _estimate_cost(usage.prompt_tokens, usage.completion_tokens)
        _record_trace(node, chosen_model, usage)


@retry(
    wait=wait_exponential(multiplier=1, min=1, max=10),
    stop=stop_after_attempt(3),
    retry=retry_if_not_exception_type(BadRequestError),
    reraise=True,
)
async def embed_texts(texts: list[str]) -> list[list[float]]:
    """批量文本向量化，返回与输入等长的向量列表。

    最后一道安全防线：对单条输入按 token 估算做保守截断（<= 460 token），
    且不对 400 BadRequestError 做无意义重试。
    """
    if not texts:
        return []
    safe_texts = [_truncate_for_embedding(t) for t in texts]
    response = await _embedding_client.embeddings.create(model=settings.embedding_model, input=safe_texts)
    return [item.embedding for item in response.data]


async def rerank(query: str, documents: list[str], top_n: int | None = None) -> list[tuple[int, float]]:
    """精排：返回 [(原始索引, 分数)]，按分数降序排列。

    支持三种模式：
      - local: 本地部署的 BGE-Reranker 服务（需实现兼容 /rerank 的小型 HTTP 服务）
      - jina/cohere/siliconflow: 调用对应云端 Rerank API
      - none: 不做精排，直接按输入顺序返回（相当于关闭 Reranker）
    """
    if settings.reranker_provider == "none" or not documents:
        return [(i, 1.0 - i * 1e-6) for i in range(len(documents))][: top_n or len(documents)]

    base_url = (settings.reranker_base_url or "").strip()
    api_key = (settings.reranker_api_key or "").strip()
    # 若未单独配置 reranker_base_url / key，但配置了硅基流动 embedding，自动复用云端 Reranker
    if not base_url and "siliconflow" in (settings.embedding_base_url or ""):
        base_url = settings.embedding_base_url
    if not api_key and "siliconflow" in base_url:
        api_key = settings.embedding_api_key
    if not base_url:
        return [(i, 1.0 - i * 1e-6) for i in range(len(documents))][: top_n or len(documents)]

    url = base_url.rstrip("/") + "/rerank"
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    payload = {"model": settings.reranker_model, "query": query, "documents": documents, "top_n": top_n or len(documents)}

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
        results = data.get("results", data.get("data", []))
        return [(r["index"], r.get("relevance_score", r.get("score", 0.0))) for r in results]
    except Exception as exc:  # noqa: BLE001 - Reranker 故障时优雅降级，不阻断主流程
        logger.warning("rerank_failed_fallback_to_original_order", error=str(exc))
        return [(i, 1.0 - i * 1e-6) for i in range(len(documents))][: top_n or len(documents)]
