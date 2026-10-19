"""文档上传与管理路由：MIME 校验、大小限制、file_hash 去重、触发解析任务、
bbox 坐标回传供前端 PDF 高亮使用。"""
from __future__ import annotations

import hashlib
import os
import uuid
from pathlib import Path

from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.models.documents import Document
from app.models.ops import BackgroundJob
from app.models.watchlist import Stock
from app.services.jobs.enqueue import enqueue_parse_document
from app.services.market_data.provider import infer_market
from app.services.rag.parser import get_supported_extensions

_IMPORT_ALLOWED_HOSTS = {"static.cninfo.com.cn", "pdf.dfcfw.com"}


class ImportUrlRequest(BaseModel):
    stock_code: str
    title: str
    doc_type: str = "annual_report"
    pdf_url: str
    report_year: int | None = None

router = APIRouter(prefix="/documents", tags=["documents"])

# 允许上传的 MIME 类型，与 MinerU 实际支持解析的格式集合保持一致（见 parser.py 的
# MINERU_SUPPORTED_EXTENSIONS）；PDF 之外的格式（Word/PPT/Excel/图片）也可以直接
# 走同一套上传->解析->分块->向量化流程，只是不受"按页拆分"逻辑覆盖。
ALLOWED_MIME_TYPES = {
    "application/pdf": "pdf",
    "application/msword": "doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.ms-powerpoint": "ppt",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
    "application/vnd.ms-excel": "xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "image/png": "png",
    "image/jpeg": "jpg",
}


@router.post("/upload")
async def upload_document(
    stock_code: str,
    doc_type: str,
    title: str,
    report_year: int | None = None,
    report_period: str | None = None,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
):
    supported_exts = get_supported_extensions()
    extension = ALLOWED_MIME_TYPES.get(file.content_type or "")
    if extension is None:
        # content_type 有时不可靠（浏览器/客户端误判），兜底按文件名后缀再判断一次
        suffix = Path(file.filename or "").suffix.lower().lstrip(".")
        if suffix in supported_exts:
            extension = suffix
    if extension is None or extension not in supported_exts:
        raise HTTPException(
            400, f"当前解析引擎不支持该文件类型：{file.content_type}，仅支持 {', '.join(sorted(supported_exts))}"
        )

    # 流式分块读取并校验大小，避免超大文件一次性读爆内存
    max_bytes = settings.max_upload_size_mb * 1024 * 1024
    hasher = hashlib.sha256()
    chunks_buf: list[bytes] = []
    total_size = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total_size += len(chunk)
        if total_size > max_bytes:
            raise HTTPException(400, f"文件大小超过限制（最大 {settings.max_upload_size_mb}MB）")
        hasher.update(chunk)
        chunks_buf.append(chunk)
    content = b"".join(chunks_buf)

    file_hash = hasher.hexdigest()
    existing = (await db.execute(select(Document).where(Document.file_hash == file_hash))).scalar_one_or_none()
    if existing:
        # 之前解析失败的同一份文件：重新入队解析，而不是直接返回 duplicated 让用户无从重试
        if existing.parse_status == "failed":
            existing.parse_status = "pending"
            existing.parse_error = None
            job = BackgroundJob(job_type="parse_document", payload={"document_id": str(existing.id)})
            db.add(job)
            await db.commit()
            await enqueue_parse_document(str(job.id), str(existing.id))
            return {"document_id": str(existing.id), "duplicated": True, "parse_status": "pending", "requeued": True}
        return {"document_id": str(existing.id), "duplicated": True, "parse_status": existing.parse_status}

    os.makedirs(settings.upload_dir, exist_ok=True)
    file_path = os.path.join(settings.upload_dir, f"{file_hash}.{extension}")
    with open(file_path, "wb") as f:
        f.write(content)

    document = Document(
        stock_code=stock_code, title=title, doc_type=doc_type, report_year=report_year, report_period=report_period,
        file_path=file_path, file_hash=file_hash, parse_status="pending",
    )
    db.add(document)
    try:
        await db.flush()
    except IntegrityError:
        # 两个相同文件并发上传时优雅回退为去重，而不是抛 500
        await db.rollback()
        existing = (await db.execute(select(Document).where(Document.file_hash == file_hash))).scalar_one_or_none()
        if existing:
            return {"document_id": str(existing.id), "duplicated": True, "parse_status": existing.parse_status}
        raise

    job = BackgroundJob(job_type="parse_document", payload={"document_id": str(document.id)})
    db.add(job)
    await db.commit()
    await db.refresh(document)

    await enqueue_parse_document(str(job.id), str(document.id))
    return {"document_id": str(document.id), "duplicated": False, "parse_status": document.parse_status}


@router.post("/import-url")
async def import_document_from_url(payload: ImportUrlRequest, db: AsyncSession = Depends(get_db)):
    """从巨潮资讯 / 东方财富官方直链下载 PDF 一键入库并自动触发解析建索引。"""
    parsed = urlparse(payload.pdf_url)
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in _IMPORT_ALLOWED_HOSTS:
        raise HTTPException(400, "仅支持从巨潮资讯与东方财富官方链接导入 PDF")

    code = payload.stock_code.strip().upper()
    stock = (await db.execute(select(Stock).where(Stock.code == code))).scalar_one_or_none()
    if stock is None:
        db.add(Stock(code=code, name=code, market=infer_market(code)))
        await db.flush()

    async with httpx.AsyncClient(timeout=90.0, follow_redirects=True) as client:
        resp = await client.get(payload.pdf_url, headers={"User-Agent": "Mozilla/5.0"})
        if resp.status_code != 200:
            raise HTTPException(502, f"下载远端 PDF 失败（HTTP {resp.status_code}）")
        content = resp.content

    max_bytes = settings.max_upload_size_mb * 1024 * 1024
    if len(content) > max_bytes:
        raise HTTPException(400, f"文件大小超过限制（最大 {settings.max_upload_size_mb}MB）")

    file_hash = hashlib.sha256(content).hexdigest()
    existing = (await db.execute(select(Document).where(Document.file_hash == file_hash))).scalar_one_or_none()
    if existing:
        if existing.parse_status == "failed":
            existing.parse_status = "pending"
            existing.parse_error = None
            job = BackgroundJob(job_type="parse_document", payload={"document_id": str(existing.id)})
            db.add(job)
            await db.commit()
            await enqueue_parse_document(str(job.id), str(existing.id))
            return {"document_id": str(existing.id), "duplicated": True, "parse_status": "pending"}
        return {"document_id": str(existing.id), "duplicated": True, "parse_status": existing.parse_status}

    os.makedirs(settings.upload_dir, exist_ok=True)
    file_path = os.path.join(settings.upload_dir, f"{file_hash}.pdf")
    with open(file_path, "wb") as f:
        f.write(content)

    document = Document(
        stock_code=code,
        title=payload.title.strip()[:255],
        doc_type=payload.doc_type,
        report_year=payload.report_year,
        file_path=file_path,
        file_hash=file_hash,
        parse_status="pending",
    )
    db.add(document)
    await db.flush()
    job = BackgroundJob(job_type="parse_document", payload={"document_id": str(document.id)})
    db.add(job)
    await db.commit()
    await db.refresh(document)

    await enqueue_parse_document(str(job.id), str(document.id))
    return {"document_id": str(document.id), "duplicated": False, "parse_status": document.parse_status}


@router.get("/")
async def list_documents(stock_code: str | None = None, db: AsyncSession = Depends(get_db)):
    stmt = select(Document).order_by(Document.created_at.desc())
    if stock_code:
        stmt = stmt.where(Document.stock_code == stock_code)
    rows = (await db.execute(stmt.limit(100))).scalars().all()
    return [
        {
            "id": str(r.id), "stock_code": r.stock_code, "title": r.title, "doc_type": r.doc_type,
            "report_year": r.report_year, "report_period": r.report_period, "page_count": r.page_count,
            "parse_status": r.parse_status, "parse_error": r.parse_error, "created_at": r.created_at,
        }
        for r in rows
    ]


_MEDIA_TYPES = {v: k for k, v in ALLOWED_MIME_TYPES.items()}


@router.get("/{document_id}/file")
async def get_document_file(document_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    """返回已上传的原始文件，供前端「财报精读」直接在线预览 PDF。"""
    doc = (await db.execute(select(Document).where(Document.id == document_id))).scalar_one_or_none()
    if doc is None:
        raise HTTPException(404, "文档不存在")
    path = Path(doc.file_path)
    if not path.is_file():
        # 兼容 UPLOAD_DIR 在 Docker（/app/uploads）与本机运行之间切换导致的绝对路径失效
        alt = Path(settings.upload_dir) / path.name
        if alt.is_file():
            path = alt
        else:
            raise HTTPException(404, "原始文件已不存在，请重新上传")
    media_type = _MEDIA_TYPES.get(path.suffix.lower().lstrip("."), "application/octet-stream")
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "private, max-age=3600"})


@router.get("/{document_id}")
async def get_document(document_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    doc = (await db.execute(select(Document).where(Document.id == document_id))).scalar_one_or_none()
    if doc is None:
        raise HTTPException(404, "文档不存在")
    return {
        "id": str(doc.id), "stock_code": doc.stock_code, "title": doc.title, "doc_type": doc.doc_type,
        "file_path": doc.file_path, "page_count": doc.page_count, "parse_status": doc.parse_status,
    }
