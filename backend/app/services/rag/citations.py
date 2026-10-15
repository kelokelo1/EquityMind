"""可验证溯源协议：校验模型回答中的 `[1][2]` 引用编号确实对应本次召回上下文，
并组装结构化 citations 数组推送给前端用于 PDF bbox 高亮定位。"""
from __future__ import annotations

import re

CITATION_PATTERN = re.compile(r"\[(\d+)\]")


def build_citation_prompt_context(retrieved: list[dict]) -> str:
    """把检索结果编号拼接为 Prompt 上下文，强制模型在每个事实后标注对应编号。"""
    parts = []
    for idx, item in enumerate(retrieved, start=1):
        parts.append(f"[{idx}] (第{item['page_number']}页 · {item['section_path']})\n{item['content']}")
    return "\n\n".join(parts)


def extract_and_validate_citations(answer_text: str, retrieved: list[dict]) -> list[dict]:
    """从模型回答中提取 `[1]`、`[2]` 等引用编号，校验编号确实落在本次召回范围内，
    过滤掉模型幻觉出的无效编号，返回结构化 citations 数组（前端据此做 PDF 高亮跳转）。
    """
    used_indices = {int(m.group(1)) for m in CITATION_PATTERN.finditer(answer_text)}
    citations = []
    for idx in sorted(used_indices):
        if idx < 1 or idx > len(retrieved):
            continue  # 模型引用了超出召回范围的编号，视为幻觉引用，直接丢弃
        item = retrieved[idx - 1]
        citations.append(
            {
                "index": idx,
                "doc_id": item.get("document_id"),
                "chunk_id": item["chunk_id"],
                "page": item["page_number"],
                "bbox": item["bbox_json"],
                "section_path": item["section_path"],
                "snippet": item["content"][:200],
            }
        )
    return citations
