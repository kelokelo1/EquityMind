"""父子混合分块器（Parent-Child Chunking）。

将 ParsedDocument 的 Block 列表组织为：
  - 父块（Parent Chunk）：按自然章节或完整表格组织，约 1200~1800 tokens，
    不跨章节合并；单个超大正文块会自动拆分，避免撑爆 LLM 上下文。
  - 子块（Child Chunk）：用于高精度检索的细粒度切片，严格不超过 target_tokens
    （默认 380 tokens，重叠 50 tokens），避免触发 embedding 模型的 512 token 上限；
    每个子块精确记录自身覆盖的页码与 bbox；表格子块保留表头与关键数据行文本，
    检索回填时返回完整 Markdown 表格父块。
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from app.services.rag.parser import ParsedBlock, ParsedDocument

PARENT_TARGET_TOKENS = 1500
PARENT_MAX_TOKENS = 1800
CHILD_TARGET_TOKENS = 380
CHILD_OVERLAP_TOKENS = 50

# 中文、全角标点按 1 字 ≈ 1 token；数字密集串在 BERT/BGE 分词器中每 2~3 位 ≈ 1 token；英文按 4 字符 ≈ 1 token
_CJK_OR_FULLWIDTH_RE = re.compile(r"[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]")
_DIGIT_RE = re.compile(r"\d")
# 断句正则：中文句末标点、换行、以及“非小数点/非编号”的英文句末标点
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？\n])|(?<!\d)(?<=[\.\!\?])(?=\s|$)")


def _estimate_tokens(text: str) -> int:
    """估算中文/财务混合文本的 token 数（偏向保守，防止低估数字密集文本）。"""
    if not text:
        return 0
    cjk_chars = len(_CJK_OR_FULLWIDTH_RE.findall(text))
    digit_chars = len(_DIGIT_RE.findall(text))
    other_chars = max(0, len(text) - cjk_chars - digit_chars)
    return cjk_chars + (digit_chars + 1) // 2 + (other_chars + 3) // 4 + 1


@dataclass
class ChunkDraft:
    id: str
    parent_id: str | None
    is_parent: bool
    chunk_type: str
    section_path: str
    page_number: int
    bbox_json: list[dict] | None
    content: str
    markdown_table: str | None
    token_count: int


def build_chunks(document: ParsedDocument) -> list[ChunkDraft]:
    chunks: list[ChunkDraft] = []
    buffer_blocks: list[ParsedBlock] = []
    buffer_tokens = 0
    current_section: str | None = None

    def flush_text_buffer() -> None:
        nonlocal buffer_blocks, buffer_tokens, current_section
        if not buffer_blocks:
            return
        parent_id = str(uuid.uuid4())
        # 记录每个 block 在 full_text 中的字符区间，便于子块精确反查页码与 bbox
        parts: list[str] = []
        spans: list[tuple[int, int, ParsedBlock]] = []
        cursor = 0
        for idx, blk in enumerate(buffer_blocks):
            if idx > 0:
                parts.append("\n")
                cursor += 1
            start = cursor
            parts.append(blk.content)
            cursor += len(blk.content)
            spans.append((start, cursor, blk))

        full_text = "".join(parts)
        section_path = buffer_blocks[0].section_path
        page_number = buffer_blocks[0].page_number
        bbox_list = [b.bbox for b in buffer_blocks if b.bbox] or None

        chunks.append(
            ChunkDraft(
                parent_id,
                None,
                True,
                "text",
                section_path,
                page_number,
                bbox_list,
                full_text,
                None,
                _estimate_tokens(full_text),
            )
        )

        search_pos = 0
        for child_text in _split_with_overlap(full_text, CHILD_TARGET_TOKENS, CHILD_OVERLAP_TOKENS):
            # 定位子块在 full_text 中的起止位置（考虑 overlap，从略早于上一段末的位置查找）
            anchor = max(0, search_pos - len(child_text))
            pos = full_text.find(child_text, anchor)
            if pos == -1:
                pos = full_text.find(child_text)
            if pos != -1:
                c_start, c_end = pos, pos + len(child_text)
                search_pos = c_end
                covered_pairs = [
                    (min(e, c_end) - max(s, c_start), blk)
                    for s, e, blk in spans
                    if e > c_start and s < c_end
                ]
                covered = [blk for _, blk in covered_pairs]
                primary_blk = max(covered_pairs, key=lambda x: x[0])[1] if covered_pairs else None
            else:
                covered = buffer_blocks
                primary_blk = buffer_blocks[0] if buffer_blocks else None

            c_page = primary_blk.page_number if primary_blk else page_number
            c_bboxes = [b.bbox for b in covered if b.bbox] or None
            chunks.append(
                ChunkDraft(
                    str(uuid.uuid4()),
                    parent_id,
                    False,
                    "text",
                    section_path,
                    c_page,
                    c_bboxes,
                    child_text,
                    None,
                    _estimate_tokens(child_text),
                )
            )

        buffer_blocks = []
        buffer_tokens = 0
        current_section = None

    for block in document.blocks:
        if block.block_type == "table":
            flush_text_buffer()
            _append_table_chunks(chunks, block)
            continue

        if not (block.content or "").strip():
            continue

        # 遇到新标题或章节切换时先 flush，严禁跨章节合并父块
        if buffer_blocks and (block.block_type == "heading" or block.section_path != current_section):
            flush_text_buffer()

        # 单个超大正文块先按 PARENT_MAX_TOKENS 切分为若干子块再分别成父块
        sub_blocks = _split_oversized_block(block, PARENT_MAX_TOKENS)
        for sub in sub_blocks:
            sub_tokens = _estimate_tokens(sub.content)
            if buffer_tokens + sub_tokens > PARENT_MAX_TOKENS and buffer_blocks:
                flush_text_buffer()
            if not buffer_blocks:
                current_section = sub.section_path
            buffer_blocks.append(sub)
            buffer_tokens += sub_tokens
            if buffer_tokens >= PARENT_TARGET_TOKENS:
                flush_text_buffer()

    flush_text_buffer()
    return chunks


def _split_oversized_block(block: ParsedBlock, max_tokens: int) -> list[ParsedBlock]:
    if _estimate_tokens(block.content) <= max_tokens:
        return [block]
    pieces = _split_with_overlap(block.content, max_tokens, overlap_tokens=0)
    return [
        ParsedBlock(
            block_type=block.block_type,
            content=p,
            section_path=block.section_path,
            page_number=block.page_number,
            bbox=block.bbox,
        )
        for p in pieces
        if p.strip()
    ]


def _append_table_chunks(chunks: list[ChunkDraft], block: ParsedBlock) -> None:
    """表格作为独立父块；若表格过大则按行拆分并重复表头；子块包含表头与数据行便于关键词+语义检索。"""
    md_table = (block.markdown_table or block.content or "").strip()
    raw_content = (block.content or md_table).strip()
    if not md_table and not raw_content:
        return

    table_parts = _split_large_markdown_table(md_table, PARENT_MAX_TOKENS)
    for part_md in table_parts:
        parent_id = str(uuid.uuid4())
        parent_content = raw_content if len(table_parts) == 1 and raw_content else part_md
        chunks.append(
            ChunkDraft(
                parent_id,
                None,
                True,
                "table",
                block.section_path,
                block.page_number,
                [block.bbox] if block.bbox else None,
                parent_content,
                part_md,
                _estimate_tokens(part_md),
            )
        )

        # 为表格生成可检索子块：首块带章节/页码+表头+前若干行，大表格后续行也切成子块避免漏召回
        child_texts = _build_table_child_texts(block, part_md, CHILD_TARGET_TOKENS)
        for ct in child_texts:
            chunks.append(
                ChunkDraft(
                    str(uuid.uuid4()),
                    parent_id,
                    False,
                    "table",
                    block.section_path,
                    block.page_number,
                    [block.bbox] if block.bbox else None,
                    ct,
                    None,
                    _estimate_tokens(ct),
                )
            )


def _split_large_markdown_table(md_table: str, max_tokens: int) -> list[str]:
    if _estimate_tokens(md_table) <= max_tokens:
        return [md_table]
    lines = [ln for ln in md_table.splitlines() if ln.strip()]
    if len(lines) <= 3:
        return [md_table]
    # Markdown 表格前两行通常为表头与分隔行
    has_sep = len(lines) >= 2 and set(lines[1].replace("|", "").replace(":", "").replace("-", "").strip()) == set()
    header_lines = lines[:2] if has_sep else lines[:1]
    body_lines = lines[len(header_lines) :]
    header_text = "\n".join(header_lines)
    header_tokens = _estimate_tokens(header_text)

    parts: list[str] = []
    cur: list[str] = []
    cur_tokens = header_tokens
    for ln in body_lines:
        ln_tokens = _estimate_tokens(ln)
        if cur and cur_tokens + ln_tokens > max_tokens:
            parts.append("\n".join([*header_lines, *cur]))
            cur = []
            cur_tokens = header_tokens
        cur.append(ln)
        cur_tokens += ln_tokens
    if cur:
        parts.append("\n".join([*header_lines, *cur]))
    return parts or [md_table]


def _build_table_child_texts(block: ParsedBlock, md_table: str, target_tokens: int) -> list[str]:
    """将表格转为若干 <= target_tokens 的子块，保留章节、表头与每行数据，支持关键词与语义双路召回。"""
    prefix = f"章节「{block.section_path}」第{block.page_number}页表格："
    lines = [ln.strip() for ln in md_table.splitlines() if ln.strip()]
    # 过滤纯分隔行 |---|---|
    clean_lines = [
        ln for ln in lines if not (ln.startswith("|") and set(ln.replace("|", "").replace(":", "").replace("-", "").strip()) == set())
    ]
    if not clean_lines:
        return [f"{prefix}{md_table[:200]}"]

    header = clean_lines[0]
    data_rows = clean_lines[1:]
    if not data_rows:
        return _split_with_overlap(f"{prefix}{header}", target_tokens, overlap_tokens=0)

    base = f"{prefix}表头：{header}\n"
    base_tokens = _estimate_tokens(base)
    out: list[str] = []
    cur_rows: list[str] = []
    cur_tokens = base_tokens

    for row in data_rows:
        row_tokens = _estimate_tokens(row)
        if cur_rows and cur_tokens + row_tokens > target_tokens:
            out.append(base + "\n".join(cur_rows))
            cur_rows = []
            cur_tokens = base_tokens
        if base_tokens + row_tokens > target_tokens:
            # 单行超长时走硬切分兜底
            for piece in _hard_split_oversized_sentence(f"{prefix}{row}", target_tokens):
                out.append(piece)
            continue
        cur_rows.append(row)
        cur_tokens += row_tokens

    if cur_rows:
        out.append(base + "\n".join(cur_rows))
    return out


def _summarize_table_heuristically(block: ParsedBlock, md_table: str) -> str:
    """保留兼容函数名：返回首段表格摘要文本。"""
    return _build_table_child_texts(block, md_table, CHILD_TARGET_TOKENS)[0]


def _take_tail_within_tokens(text: str, max_tokens: int) -> str:
    """从文本末尾截取不超过 max_tokens 的后缀，尽量不从数字中间截断。"""
    if max_tokens <= 0 or not text:
        return ""
    if _estimate_tokens(text) <= max_tokens:
        return text
    # 二分找到最短起点 idx，使 text[idx:] 的估算 token <= max_tokens
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi) // 2
        if _estimate_tokens(text[mid:]) <= max_tokens:
            hi = mid
        else:
            lo = mid + 1
    idx = lo
    # 避免把数字或英文单词截成两半
    while idx < len(text) and idx > 0 and text[idx - 1].isalnum() and text[idx].isalnum():
        idx += 1
    return text[idx:]


def _split_with_overlap(text: str, target_tokens: int, overlap_tokens: int) -> list[str]:
    """按句子/段落边界切分文本为若干重叠子块，严格保证每个子块 <= target_tokens。"""
    if not text or not text.strip():
        return []

    # 限制 overlap 不超过 target 的 1/3，防止无限滚雪球
    effective_overlap = min(overlap_tokens, max(0, target_tokens // 3))

    raw_sentences = _SENTENCE_SPLIT_RE.split(text)
    sentences = [s for s in raw_sentences if s and s.strip()]
    sentences = [piece for s in sentences for piece in _hard_split_oversized_sentence(s, target_tokens)]
    if not sentences:
        return _hard_split_oversized_sentence(text, target_tokens)

    result: list[str] = []
    current: list[str] = []

    for sentence in sentences:
        candidate = "".join(current) + sentence
        if current and _estimate_tokens(candidate) > target_tokens:
            emitted = "".join(current)
            result.append(emitted)

            # 重叠：从已输出子块末尾提取不超过 effective_overlap 的内容，且与新句合并后不得超过 target_tokens
            if effective_overlap > 0:
                max_ov = min(effective_overlap, max(0, target_tokens - _estimate_tokens(sentence) - 2))
                tail = _take_tail_within_tokens(emitted, max_ov)
                current = [tail] if tail.strip() else []
            else:
                current = []

        current.append(sentence)

    if current:
        result.append("".join(current))
    return result


def _hard_split_oversized_sentence(sentence: str, target_tokens: int) -> list[str]:
    """若单个“句子”自身 token 数已超过 target_tokens，按安全 token 窗口硬切分，避开数字/小数点中间。"""
    if not sentence or _estimate_tokens(sentence) <= target_tokens:
        return [sentence] if sentence else []

    pieces: list[str] = []
    n = len(sentence)
    pos = 0
    # 留少量余量给估算误差
    safe_limit = max(16, target_tokens - 4)

    while pos < n:
        # 二分找到最大 end，使 sentence[pos:end] 的估算 token <= safe_limit
        lo, hi = pos + 1, n
        best = pos + 1
        while lo <= hi:
            mid = (lo + hi) // 2
            if _estimate_tokens(sentence[pos:mid]) <= safe_limit:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1

        end = best
        # 如果没到末尾，尽量回退到非数字/非小数点边界，防止把 1505.88 切成两段
        if end < n:
            back = end
            min_back = pos + max(1, (end - pos) // 2)
            while back > min_back and (
                (sentence[back - 1].isdigit() or sentence[back - 1] == ".")
                and (sentence[back].isdigit() or sentence[back] == ".")
            ):
                back -= 1
            if back > min_back:
                end = back

        pieces.append(sentence[pos:end])
        pos = end
    return pieces
