"""文档解析抽象层：DocumentParser。

统一产出结构：`ParsedDocument`（含 `ParsedBlock` 列表，携带多级章节路径、页码、
带坐标系标记的 bbox 与 Markdown 表格），上层 chunker.py 只依赖这个结构。

两种适配器：
  - DoclingParser：本地 Docling 库解析（保留多级章节层级/Markdown 表格/bbox，复用单例模型）。
  - MinerUAPIParser：调用 MinerU 官方云端 API（申请上传 -> PUT -> 轮询 -> 下载 ZIP），
    自动将 HTML table_body 转为 Markdown 表格，超页 PDF 按页拆分并跨子文件保留章节栈。
"""
from __future__ import annotations

import asyncio
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Protocol

import httpx

from app.core.config import settings
from app.core.logging import get_logger
from app.core.redis import RateLimiter

logger = get_logger(__name__)

_mineru_submit_rate_limiter = RateLimiter(
    "mineru_submit", max_calls=settings.mineru_rate_limit_per_minute, window_seconds=60
)

MINERU_SUPPORTED_EXTENSIONS = {
    "pdf", "doc", "docx", "ppt", "pptx", "xls", "xlsx", "png", "jpg", "jpeg",
}
DOCLING_SUPPORTED_EXTENSIONS = {
    "pdf", "docx", "pptx", "xlsx", "png", "jpg", "jpeg",
}

_docling_converter = None


def _get_docling_converter():
    """懒加载并复用 Docling DocumentConverter 单例，避免每次解析重复加载模型权重。"""
    global _docling_converter
    if _docling_converter is None:
        from docling.document_converter import DocumentConverter

        _docling_converter = DocumentConverter()
    return _docling_converter


class _SimpleHTMLTableParser(HTMLParser):
    """零依赖 HTML 表格提取器：将 MinerU 返回的 <table> HTML 转换为二维单元格列表。"""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self._cur_row: list[str] | None = None
        self._cur_cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs) -> None:
        t = tag.lower()
        if t == "tr":
            self._cur_row = []
        elif t in {"td", "th"}:
            if self._cur_row is None:
                self._cur_row = []
            self._cur_cell = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in {"td", "th"} and self._cur_cell is not None:
            cell_text = " ".join("".join(self._cur_cell).split()).replace("|", "\\|")
            if self._cur_row is not None:
                self._cur_row.append(cell_text)
            self._cur_cell = None
        elif t == "tr" and self._cur_row is not None:
            if any(c.strip() for c in self._cur_row):
                self.rows.append(self._cur_row)
            self._cur_row = None

    def handle_data(self, data: str) -> None:
        if self._cur_cell is not None:
            self._cur_cell.append(data)


def html_table_to_markdown(html_or_md: str) -> str:
    """若输入为 HTML 表格则转换为标准 Markdown 表格；否则原样返回。"""
    if not html_or_md:
        return ""
    lowered = html_or_md.lower()
    if "<tr" not in lowered and "<td" not in lowered and "<th" not in lowered:
        return html_or_md.strip()

    parser = _SimpleHTMLTableParser()
    parser.feed(html_or_md)
    parser.close()
    rows = parser.rows
    if not rows:
        return ""

    col_count = max(len(r) for r in rows)
    normalized = [r + [""] * (col_count - len(r)) for r in rows]
    lines = [
        "| " + " | ".join(normalized[0]) + " |",
        "| " + " | ".join(["---"] * col_count) + " |",
    ]
    for r in normalized[1:]:
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)


def _push_section(section_stack: list[tuple[int, str]], level: int, title: str) -> str:
    """维护多级章节栈（弹出 >= 当前 level 的旧层级），返回 `A > B > C` 路径。"""
    clean = " ".join(title.split())
    if not clean:
        return " > ".join(t for _, t in section_stack)
    lvl = max(1, int(level) if level is not None else 1)
    while section_stack and section_stack[-1][0] >= lvl:
        section_stack.pop()
    section_stack.append((lvl, clean))
    return " > ".join(t for _, t in section_stack)


def _join_list_or_str(val) -> str:
    if isinstance(val, list):
        return " ".join(str(x).strip() for x in val if str(x).strip())
    return str(val).strip() if val else ""


@dataclass
class ParsedBlock:
    block_type: str  # text/table/heading
    content: str
    section_path: str
    page_number: int
    bbox: dict | None = None  # {page, x0, y0, x1, y1, page_width, page_height, coord_system}
    markdown_table: str | None = None


@dataclass
class ParsedDocument:
    page_count: int
    blocks: list[ParsedBlock] = field(default_factory=list)


class DocumentParser(Protocol):
    async def parse(self, file_path: str) -> ParsedDocument: ...


class DoclingParser:
    """本地 Docling 解析器：保留多级章节层级、Markdown 表格结构、页码与 bbox 坐标。"""

    async def parse(self, file_path: str) -> ParsedDocument:
        return await asyncio.to_thread(self._parse_sync, file_path)

    def _parse_sync(self, file_path: str) -> ParsedDocument:
        converter = _get_docling_converter()
        result = converter.convert(file_path)
        doc = result.document

        blocks: list[ParsedBlock] = []
        section_stack: list[tuple[int, str]] = []
        for item, level in doc.iterate_items():
            prov_list = getattr(item, "prov", None) or []
            page_no = prov_list[0] if prov_list else None
            page_number = page_no.page_no if page_no else 1
            bbox = None
            if page_no and getattr(page_no, "bbox", None):
                b = page_no.bbox
                page_obj = doc.pages.get(page_number) if hasattr(doc, "pages") else None
                page_size = getattr(page_obj, "size", None)
                bbox = {
                    "page": page_number,
                    "x0": b.l,
                    "y0": b.t,
                    "x1": b.r,
                    "y1": b.b,
                    "page_width": page_size.width if page_size else None,
                    "page_height": page_size.height if page_size else None,
                    "coord_system": "pdf_bottom_left",
                }

            label = str(getattr(item, "label", "text"))
            text = (getattr(item, "text", "") or "").strip()

            if label in {"section_header", "title"}:
                if not text:
                    continue
                sec_path = _push_section(section_stack, level if level is not None else 1, text)
                blocks.append(ParsedBlock("heading", text, sec_path, page_number, bbox))
            elif label == "table":
                md_table = text
                if hasattr(item, "export_to_markdown"):
                    try:
                        md_table = item.export_to_markdown(doc=doc)
                    except TypeError:
                        md_table = item.export_to_markdown()
                md_table = (md_table or text).strip()
                if not md_table:
                    continue
                sec_path = " > ".join(t for _, t in section_stack) or "表格"
                blocks.append(
                    ParsedBlock("table", text or md_table, sec_path, page_number, bbox, markdown_table=md_table)
                )
            elif text:
                sec_path = " > ".join(t for _, t in section_stack) or "正文"
                blocks.append(ParsedBlock("text", text, sec_path, page_number, bbox))

        return ParsedDocument(page_count=len(doc.pages) if hasattr(doc, "pages") else 1, blocks=blocks)


class MinerUAPIParser:
    """MinerU 云端 API 解析适配器：申请预签名上传地址 -> PUT 文件 -> 轮询 -> 下载解析结果 ZIP。"""

    def __init__(self) -> None:
        self.base_url = settings.mineru_api_base_url.rstrip("/")
        self.api_key = settings.mineru_api_key
        self.poll_interval = settings.mineru_api_poll_interval_seconds
        self.poll_timeout = settings.mineru_api_poll_timeout_seconds
        self.max_pages_per_file = settings.mineru_max_pages_per_file

    async def parse(self, file_path: str) -> ParsedDocument:
        is_pdf = Path(file_path).suffix.lower().lstrip(".") == "pdf"
        if not is_pdf:
            return await self._parse_single_file(file_path)

        total_pages = await asyncio.to_thread(self._count_pages, file_path)
        if total_pages <= self.max_pages_per_file:
            return await self._parse_single_file(file_path)

        logger.info(
            "mineru_pdf_exceeds_limit_splitting",
            file_path=file_path,
            total_pages=total_pages,
            max_pages_per_file=self.max_pages_per_file,
        )
        tmp_dir, split_paths_with_offset = await asyncio.to_thread(self._split_pdf, file_path, total_pages)
        try:
            merged_blocks: list[ParsedBlock] = []
            # 跨子文件共享章节栈，确保第 201 页之后的正文延续上一分片的章节路径
            shared_section_stack: list[tuple[int, str]] = []
            for split_path, page_offset in split_paths_with_offset:
                part_doc = await self._parse_single_file(split_path, section_stack=shared_section_stack)
                for block in part_doc.blocks:
                    block.page_number += page_offset
                    if block.bbox:
                        block.bbox["page"] = block.bbox.get("page", block.page_number - page_offset) + page_offset
                    merged_blocks.append(block)
                logger.info(
                    "mineru_split_part_parsed",
                    file_path=file_path,
                    part_path=split_path,
                    page_offset=page_offset,
                    block_count=len(part_doc.blocks),
                )
            return ParsedDocument(page_count=total_pages, blocks=merged_blocks)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def _count_pages(self, file_path: str) -> int:
        import pymupdf

        with pymupdf.open(file_path) as doc:
            return doc.page_count

    def _split_pdf(self, file_path: str, total_pages: int) -> tuple[Path, list[tuple[str, int]]]:
        import pymupdf

        chunk_size = self.max_pages_per_file
        original = Path(file_path)
        tmp_dir = Path(tempfile.mkdtemp(prefix="mineru_split_"))
        results: list[tuple[str, int]] = []

        with pymupdf.open(file_path) as src_doc:
            for start in range(0, total_pages, chunk_size):
                end = min(start + chunk_size, total_pages) - 1
                part_doc = pymupdf.open()
                part_doc.insert_pdf(src_doc, from_page=start, to_page=end)
                part_path = tmp_dir / f"{original.stem}_part{start + 1}-{end + 1}{original.suffix}"
                part_doc.save(str(part_path))
                part_doc.close()
                results.append((str(part_path), start))
        return tmp_dir, results

    async def _parse_single_file(
        self, file_path: str, *, section_stack: list[tuple[int, str]] | None = None
    ) -> ParsedDocument:
        await _mineru_submit_rate_limiter.acquire_blocking(max_wait_seconds=600)

        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=60.0) as client:
            batch_id, upload_url = await self._apply_upload_url(client, headers, file_path)
            await self._upload_file(client, upload_url, file_path)
            zip_url = await self._poll_until_done(client, headers, batch_id, Path(file_path).name)
            zip_bytes = await self._download_result(client, zip_url)
        return await asyncio.to_thread(self._parse_result_zip, zip_bytes, section_stack)

    async def _apply_upload_url(self, client: httpx.AsyncClient, headers: dict, file_path: str) -> tuple[str, str]:
        payload = {
            "files": [{"name": Path(file_path).name, "is_ocr": True, "data_id": Path(file_path).stem}],
            "model_version": "vlm",
        }
        resp = await client.post(f"{self.base_url}/file-urls/batch", headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") not in (0, None):
            raise RuntimeError(f"MinerU 申请上传地址失败：{data.get('msg')}")
        body = data.get("data", {})
        batch_id = body.get("batch_id")
        file_urls = body.get("file_urls") or []
        if not batch_id or not file_urls:
            raise RuntimeError(f"MinerU 申请上传地址返回异常：{data}")
        return batch_id, file_urls[0]

    async def _upload_file(self, client: httpx.AsyncClient, upload_url: str, file_path: str) -> None:
        with open(file_path, "rb") as f:
            content = f.read()
        resp = await client.put(upload_url, content=content, timeout=120.0)
        resp.raise_for_status()

    async def _poll_until_done(self, client: httpx.AsyncClient, headers: dict, batch_id: str, file_name: str) -> str:
        deadline = time.monotonic() + self.poll_timeout
        while time.monotonic() < deadline:
            resp = await client.get(f"{self.base_url}/extract-results/batch/{batch_id}", headers=headers)
            resp.raise_for_status()
            data = resp.json().get("data", {})
            results = data.get("extract_result")
            results = results if isinstance(results, list) else [results] if results else []
            match = next((r for r in results if r.get("file_name") == file_name), results[0] if results else None)
            if not match:
                raise RuntimeError(f"MinerU 批处理结果中未找到文件：{file_name}")
            state = match.get("state")
            if state == "done":
                return match["full_zip_url"]
            if state == "failed":
                raise RuntimeError(f"MinerU 解析任务失败：{match.get('err_msg')}")
            await asyncio.sleep(self.poll_interval)
        raise TimeoutError(f"MinerU 批处理 {batch_id} 超时未完成")

    async def _download_result(self, client: httpx.AsyncClient, zip_url: str) -> bytes:
        resp = await client.get(zip_url, timeout=120.0)
        resp.raise_for_status()
        return resp.content

    def _parse_result_zip(
        self, zip_bytes: bytes, section_stack: list[tuple[int, str]] | None = None
    ) -> ParsedDocument:
        import io
        import json
        import zipfile

        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            content_list_name = next((n for n in zf.namelist() if n.endswith("content_list.json")), None)
            if content_list_name is None:
                raise RuntimeError("MinerU 结果 ZIP 中未找到 content_list.json")
            content_list = json.loads(zf.read(content_list_name).decode("utf-8"))

        return self._convert_result(
            {"content_list": content_list, "page_count": self._estimate_page_count(content_list)},
            section_stack=section_stack,
        )

    def _estimate_page_count(self, content_list: list) -> int:
        page_indices = [item.get("page_idx", 0) for item in content_list if isinstance(item, dict)]
        return (max(page_indices) + 1) if page_indices else 1

    def _convert_result(
        self, data: dict, *, section_stack: list[tuple[int, str]] | None = None
    ) -> ParsedDocument:
        """将 MinerU content_list.json 转换为 ParsedDocument，支持 HTML 表格转 Markdown 与多级章节栈。"""
        blocks: list[ParsedBlock] = []
        content_list = data.get("content_list", [])
        page_count = data.get("page_count", 1)
        stack = section_stack if section_stack is not None else []

        for item in content_list if isinstance(content_list, list) else []:
            if not isinstance(item, dict):
                continue
            page_number = item.get("page_idx", 0) + 1
            block_type = item.get("type", "text")
            text = (item.get("text", "") or item.get("content", "") or "").strip()
            bbox_raw = item.get("bbox")
            bbox = None
            if bbox_raw and len(bbox_raw) == 4:
                bbox = {
                    "page": page_number,
                    "x0": bbox_raw[0],
                    "y0": bbox_raw[1],
                    "x1": bbox_raw[2],
                    "y1": bbox_raw[3],
                    "coord_system": "norm_1000",
                }

            text_level = item.get("text_level")
            if block_type in {"title", "heading"} or (isinstance(text_level, int) and text_level > 0):
                if not text:
                    continue
                sec_path = _push_section(stack, text_level or 1, text)
                blocks.append(ParsedBlock("heading", text, sec_path, page_number, bbox))
            elif block_type == "table":
                caption = _join_list_or_str(item.get("table_caption"))
                footnote = _join_list_or_str(item.get("table_footnote"))
                raw_body = item.get("table_body") or text
                md_body = html_table_to_markdown(raw_body)
                parts = [p for p in [caption, md_body, footnote] if p]
                combined = "\n".join(parts).strip()
                if not combined:
                    continue
                sec_path = " > ".join(t for _, t in stack) or "表格"
                blocks.append(
                    ParsedBlock(
                        "table",
                        combined,
                        sec_path,
                        page_number,
                        bbox,
                        markdown_table=md_body or combined,
                    )
                )
            elif block_type == "image":
                caption = _join_list_or_str(item.get("img_caption") or item.get("image_caption"))
                footnote = _join_list_or_str(item.get("img_footnote") or item.get("image_footnote"))
                combined = " ".join(p for p in [caption, footnote, text] if p).strip()
                if combined:
                    sec_path = " > ".join(t for _, t in stack) or "图表"
                    blocks.append(ParsedBlock("text", combined, sec_path, page_number, bbox))
            elif text:
                sec_path = " > ".join(t for _, t in stack) or "正文"
                blocks.append(ParsedBlock("text", text, sec_path, page_number, bbox))

        return ParsedDocument(page_count=page_count, blocks=blocks)


def get_supported_extensions() -> set[str]:
    if settings.document_parser_engine == "mineru_api":
        return MINERU_SUPPORTED_EXTENSIONS
    return DOCLING_SUPPORTED_EXTENSIONS


def get_document_parser() -> DocumentParser:
    if settings.document_parser_engine == "mineru_api":
        return MinerUAPIParser()
    return DoclingParser()
