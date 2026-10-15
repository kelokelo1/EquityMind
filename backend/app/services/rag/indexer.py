"""文档索引编排：解析 -> 父子分块 -> 向量化 -> 幂等落库 -> 批量写入 tsvector。

被 `app.services.jobs.tasks.parse_document_task` 调用，是 ARQ Worker 侧
真正执行耗时解析工作的入口。
"""
from __future__ import annotations

import jieba
from sqlalchemy import bindparam, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.llm import embed_texts
from app.core.logging import get_logger
from app.models.documents import Document, DocumentChunk
from app.services.rag.chunker import build_chunks
from app.services.rag.parser import get_document_parser

logger = get_logger(__name__)

EMBEDDING_BATCH_SIZE = 32
TSV_UPDATE_BATCH_SIZE = 200


def _sanitize_text(text: str | None, *, max_len: int | None = None) -> str | None:
    if text is None:
        return None
    cleaned = text.replace("\x00", "")
    if max_len is not None and len(cleaned) > max_len:
        return cleaned[:max_len]
    return cleaned


async def parse_and_index_document(db: AsyncSession, document_id: str, progress_cb=None) -> int:
    document = (await db.execute(select(Document).where(Document.id == document_id))).scalar_one_or_none()
    if document is None:
        raise ValueError(f"文档不存在: {document_id}")

    await db.execute(update(Document).where(Document.id == document_id).values(parse_status="parsing", parse_error=None))
    await db.commit()

    try:
        if progress_cb:
            await progress_cb(10, "正在调用解析引擎解析 PDF 版面与表格...")
        parser = get_document_parser()
        parsed = await parser.parse(document.file_path)

        if progress_cb:
            await progress_cb(40, "正在进行父子混合分块...")
        chunk_drafts = build_chunks(parsed)

        if progress_cb:
            await progress_cb(55, "正在对分块文本进行向量化...")
        child_texts = [_sanitize_text(c.content) or "" for c in chunk_drafts if not c.is_parent]
        child_embeddings = await _batch_embed(child_texts, progress_cb)

        embedding_iter = iter(child_embeddings)
        rows: list[DocumentChunk] = []
        tsv_updates: list[dict] = []

        for draft in chunk_drafts:
            clean_content = _sanitize_text(draft.content) or ""
            clean_md = _sanitize_text(draft.markdown_table)
            clean_sec = _sanitize_text(draft.section_path, max_len=500)
            embedding = None
            if not draft.is_parent:
                embedding = next(embedding_iter)
                tsv_updates.append(
                    {
                        "b_id": draft.id,
                        "b_tokens": " ".join(jieba.cut(clean_content)),
                    }
                )
            rows.append(
                DocumentChunk(
                    id=draft.id,
                    document_id=document.id,
                    parent_id=draft.parent_id,
                    is_parent=draft.is_parent,
                    stock_code=document.stock_code,
                    doc_type=document.doc_type,
                    report_year=document.report_year,
                    report_period=document.report_period,
                    chunk_type=draft.chunk_type,
                    section_path=clean_sec,
                    page_number=draft.page_number,
                    bbox_json=draft.bbox_json,
                    content=clean_content,
                    markdown_table=clean_md,
                    token_count=draft.token_count,
                    embedding=embedding,
                )
            )

        if progress_cb:
            await progress_cb(85, "正在写入数据库并构建全文检索索引...")

        # 幂等写入：重跑或重试前先清空该文档旧分块，避免重复写入污染检索结果
        await db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document.id))
        db.add_all(rows)
        await db.flush()

        # 批量更新 tsvector，避免数千次单条 UPDATE 往返与重复 jieba 分词
        if tsv_updates:
            stmt = (
                # 用 Core 表对象做 executemany，绕开 ORM 的「按主键批量更新」路径
                # （ORM 路径不允许 WHERE 带 bindparam，且要求参数里直接带主键列名）
                update(DocumentChunk.__table__)
                .where(DocumentChunk.__table__.c.id == bindparam("b_id"))
                .values(tsv=func.to_tsvector("simple", bindparam("b_tokens")))
            )
            for i in range(0, len(tsv_updates), TSV_UPDATE_BATCH_SIZE):
                await db.execute(stmt, tsv_updates[i : i + TSV_UPDATE_BATCH_SIZE])

        await db.execute(
            update(Document)
            .where(Document.id == document_id)
            .values(parse_status="indexed", parse_error=None, page_count=parsed.page_count)
        )
        await db.commit()

        if progress_cb:
            await progress_cb(100, "解析与索引完成")
        return len(rows)
    except Exception as exc:  # noqa: BLE001
        logger.error("parse_and_index_failed", document_id=document_id, error=str(exc))
        # 先回滚 aborted/pending-rollback 事务，确保状态更新能够正常提交
        await db.rollback()
        await db.execute(
            update(Document)
            .where(Document.id == document_id)
            .values(parse_status="failed", parse_error=str(exc)[:2000])
        )
        await db.commit()
        raise


async def _batch_embed(texts: list[str], progress_cb) -> list[list[float]]:
    embeddings: list[list[float]] = []
    for i in range(0, len(texts), EMBEDDING_BATCH_SIZE):
        batch = texts[i : i + EMBEDDING_BATCH_SIZE]
        embeddings.extend(await embed_texts(batch))
        if progress_cb:
            pct = 55 + int(25 * min(1.0, (i + len(batch)) / max(len(texts), 1)))
            await progress_cb(pct, f"正在向量化第 {i + len(batch)}/{len(texts)} 个分块...")
    return embeddings


def select_tsvector_literal(content: str):
    jieba_tokens = " ".join(jieba.cut(content))
    return func.to_tsvector("simple", jieba_tokens)
