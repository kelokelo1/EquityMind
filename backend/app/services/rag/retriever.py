"""四级检索漏斗：元数据预过滤 -> 向量/全文混合召回 -> RRF 融合 -> Reranker 精排 + 父块回溯。"""
from __future__ import annotations

import re

import jieba
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.llm import embed_texts, rerank
from app.core.logging import get_logger
from app.models.documents import DocumentChunk

logger = get_logger(__name__)

RRF_K = 60
# 仅保留中英文与数字词元，彻底避免 PostgreSQL to_tsquery 因特殊符号报错
_SAFE_TSQUERY_TOKEN_RE = re.compile(r"[^\w\u4e00-\u9fff]+")


def fuse_rrf(vec_rows: list[dict], fts_rows: list[dict], k: int = RRF_K) -> tuple[dict[str, dict], list[tuple[str, float]]]:
    """纯函数版 RRF 融合：score = sum(1 / (k + rank))，按分数降序返回 (id, score) 列表，
    同时返回 id -> 原始行 的查找表，供上层回溯父块使用。
    """
    rrf_scores: dict[str, float] = {}
    row_lookup: dict[str, dict] = {}
    for rank, row in enumerate(vec_rows, start=1):
        rid = str(row["id"])
        rrf_scores[rid] = rrf_scores.get(rid, 0.0) + 1.0 / (k + rank)
        row_lookup[rid] = row
    for rank, row in enumerate(fts_rows, start=1):
        rid = str(row["id"])
        rrf_scores[rid] = rrf_scores.get(rid, 0.0) + 1.0 / (k + rank)
        row_lookup.setdefault(rid, row)
    fused = sorted(rrf_scores.items(), key=lambda kv: kv[1], reverse=True)
    return row_lookup, fused


def to_tsquery_text(query: str) -> str:
    """使用 jieba 对中文查询分词，过滤 tsquery 元字符后拼接为前缀 OR 表达式。"""
    tokens: list[str] = []
    seen: set[str] = set()
    for raw in jieba.cut(query or ""):
        cleaned = _SAFE_TSQUERY_TOKEN_RE.sub("", raw).strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            tokens.append(cleaned)
    if not tokens:
        return ""
    return " | ".join(f"{t}:*" for t in tokens)


class RetrievalFilter:
    def __init__(
        self,
        stock_codes: list[str] | None = None,
        doc_types: list[str] | None = None,
        report_years: list[int] | None = None,
        document_ids: list[str] | None = None,
    ) -> None:
        self.stock_codes = stock_codes or []
        self.doc_types = doc_types or []
        self.report_years = report_years or []
        self.document_ids = document_ids or []


async def hybrid_retrieve(
    db: AsyncSession,
    query: str,
    *,
    filters: RetrievalFilter | None = None,
    top_k_each: int = 30,
    rrf_top_k: int = 20,
    final_top_k: int = 8,
) -> list[dict]:
    """执行完整四级检索漏斗，返回已精排并回溯到父块的检索结果列表。"""
    filters = filters or RetrievalFilter()

    # Stage 1：元数据预过滤条件
    where_clauses = ["is_parent = false"]
    params: dict = {}
    if filters.stock_codes:
        where_clauses.append("stock_code = ANY(:stock_codes)")
        params["stock_codes"] = filters.stock_codes
    if filters.doc_types:
        where_clauses.append("doc_type = ANY(:doc_types)")
        params["doc_types"] = filters.doc_types
    if filters.report_years:
        where_clauses.append("report_year = ANY(:report_years)")
        params["report_years"] = filters.report_years
    if filters.document_ids:
        where_clauses.append("document_id = ANY(:document_ids)")
        params["document_ids"] = filters.document_ids
    where_sql = " AND ".join(where_clauses)

    # Stage 2a：向量召回 Top-30
    query_embedding = (await embed_texts([query]))[0]
    vec_sql = text(
        f"""
        SELECT id, document_id, parent_id, content, page_number, bbox_json, section_path,
               embedding <=> CAST(:qvec AS vector) AS distance
        FROM document_chunks
        WHERE {where_sql} AND embedding IS NOT NULL
        ORDER BY embedding <=> CAST(:qvec AS vector)
        LIMIT :limit
        """
    )
    vec_rows = (await db.execute(vec_sql, {**params, "qvec": str(query_embedding), "limit": top_k_each})).mappings().all()

    # Stage 2b：jieba 分词后的 PostgreSQL 全文检索召回 Top-30（使用保存点防止失败污染外层事务）
    tsquery_text = to_tsquery_text(query)
    fts_rows = []
    if tsquery_text:
        fts_sql = text(
            f"""
            SELECT id, document_id, parent_id, content, page_number, bbox_json, section_path,
                   ts_rank(tsv, to_tsquery('simple', :tsquery)) AS rank
            FROM document_chunks
            WHERE {where_sql} AND tsv @@ to_tsquery('simple', :tsquery)
            ORDER BY rank DESC
            LIMIT :limit
            """
        )
        try:
            async with db.begin_nested():
                fts_rows = (
                    await db.execute(fts_sql, {**params, "tsquery": tsquery_text, "limit": top_k_each})
                ).mappings().all()
        except Exception as exc:  # noqa: BLE001 - 保存点自动回滚，不破坏外层事务
            logger.warning("fts_query_failed", error=str(exc))
            fts_rows = []

    # Stage 3：RRF 融合去重
    vec_dicts = [dict(r) for r in vec_rows]
    fts_dicts = [dict(r) for r in fts_rows]
    row_lookup, fused_all = fuse_rrf(vec_dicts, fts_dicts, k=RRF_K)
    fused = fused_all[:rrf_top_k]
    if not fused:
        return []

    # Stage 4：Reranker 精排（多取候选以防同父块去重后结果不足 final_top_k）
    candidate_rows = [row_lookup[rid] for rid, _ in fused]
    documents_text = [row["content"] for row in candidate_rows]
    rerank_top_n = min(len(candidate_rows), max(final_top_k * 2, final_top_k))
    rerank_results = await rerank(query, documents_text, top_n=rerank_top_n)

    # 先按父块去重选出最终要回溯的 parent_id 列表，再一次批量查询（消除 N+1）
    selected_entries: list[tuple[dict, str, float]] = []
    seen_parent_ids: set[str] = set()
    for idx, score in rerank_results:
        if idx < 0 or idx >= len(candidate_rows):
            continue
        child_row = candidate_rows[idx]
        parent_id = str(child_row["parent_id"]) if child_row["parent_id"] else str(child_row["id"])
        if parent_id in seen_parent_ids:
            continue
        seen_parent_ids.add(parent_id)
        selected_entries.append((child_row, parent_id, score))
        if len(selected_entries) >= final_top_k:
            break

    parent_map = await _fetch_parent_chunks_batch(db, [pid for _, pid, _ in selected_entries])

    final_results: list[dict] = []
    for child_row, parent_id, score in selected_entries:
        parent = parent_map.get(parent_id)
        if parent is None:
            continue
        final_results.append(
            {
                "document_id": str(parent["document_id"]),
                "chunk_id": str(child_row["id"]),
                "parent_id": parent_id,
                "content": parent["markdown_table"] or parent["content"],
                # 优先使用命中子块的精确页码与 bbox，回退到父块
                "page_number": child_row.get("page_number") or parent["page_number"],
                "bbox_json": child_row.get("bbox_json") or parent["bbox_json"],
                "section_path": parent["section_path"],
                "score": score,
            }
        )
    return final_results


async def _fetch_parent_chunks_batch(db: AsyncSession, parent_ids: list[str]) -> dict[str, dict]:
    if not parent_ids:
        return {}
    rows = (
        await db.execute(
            select(
                DocumentChunk.id,
                DocumentChunk.document_id,
                DocumentChunk.content,
                DocumentChunk.markdown_table,
                DocumentChunk.page_number,
                DocumentChunk.bbox_json,
                DocumentChunk.section_path,
            ).where(DocumentChunk.id.in_(parent_ids))
        )
    ).mappings().all()
    return {str(r["id"]): dict(r) for r in rows}
