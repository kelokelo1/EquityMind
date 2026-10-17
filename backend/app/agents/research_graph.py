"""LangGraph 多 Agent 深度研报图：大纲规划 + Human-in-the-Loop 中断确认 +
并行子 Agent（Send Fan-out）+ 总编撰写 + 数字一致性核验。

全程挂载 AsyncPostgresSaver Checkpoint，`interrupt()` 挂起后数据库状态
同步为 awaiting_approval，前端确认后调用 `resume_research_graph` 传入
`Command(resume=...)` 从断点恢复执行。
"""
from __future__ import annotations

import re
from typing import Any

from langgraph.graph import END, StateGraph
from langgraph.types import Command, Send, interrupt

from app.agents.state import ResearchState, get_checkpointer
from app.core.llm import chat_complete
from app.services.quant.bundle import build_financial_bundle
from app.services.quant.red_flags import run_all_red_flag_checks
from app.services.rag.retriever import RetrievalFilter, hybrid_retrieve

OUTLINE_SYSTEM_PROMPT = """你是资深投研分析师。请根据标的信息与用户研究视角，生成一份结构化深度研报大纲（JSON），
字段：{{"sections": [{{"id": "s1", "title": "...", "focus": "..."}}]}}。
常见视角包括：护城河与价值分析、财务风险深度排雷、成长性跟踪。大纲章节数量 4~7 个。只输出 JSON。"""


async def outline_planner_node(state: ResearchState) -> ResearchState:
    prompt = f"标的：{state['stock_code']}；研究视角：{state['perspective']}"
    raw, _usage = await chat_complete([{"role": "system", "content": OUTLINE_SYSTEM_PROMPT}, {"role": "user", "content": prompt}], temperature=0.4)
    outline = _safe_parse_json(raw) or {"sections": [{"id": "s1", "title": "综合分析", "focus": state["perspective"]}]}
    return {**state, "outline": outline}


async def human_approval_node(state: ResearchState) -> ResearchState:
    """挂起等待用户在前端增删章节或补充自定义指令，resume 时传入 {"outline": ..., "feedback": "..."}。"""
    decision = interrupt({"type": "outline_approval", "outline": state["outline"]})
    outline = decision.get("outline", state["outline"]) if isinstance(decision, dict) else state["outline"]
    feedback = decision.get("feedback") if isinstance(decision, dict) else None
    return {**state, "outline": outline, "user_feedback": feedback, "approved": True}


def fan_out_sub_agents(state: ResearchState) -> list[Send]:
    """LangGraph Send Fan-out：并行派发给 3 个子 Agent。"""
    return [Send("quant_agent", state), Send("filing_analyst_agent", state), Send("external_context_agent", state)]


async def quant_agent_node(state: ResearchState) -> dict:
    from app.core.database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        bundle = await build_financial_bundle(db, state["stock_code"])
        red_flags = run_all_red_flag_checks(bundle)
    return {
        "quant_result": {
            "bundle": {k: v for k, v in bundle.items() if not isinstance(v, list)},
            "red_flags": [
                {"rule_name": r.rule_name, "level": r.level.value, "message": r.message, "triggered_value": r.triggered_value, "threshold": r.threshold}
                for r in red_flags
            ],
        }
    }


async def filing_analyst_agent_node(state: ResearchState) -> dict:
    from app.core.database import AsyncSessionLocal

    sections = (state.get("outline") or {}).get("sections", [])
    doc_ids = state.get("document_ids") or []
    async with AsyncSessionLocal() as db:
        filters = RetrievalFilter(
            stock_codes=[state["stock_code"]],
            document_ids=doc_ids if doc_ids else None,
        )
        section_findings = []
        for section in sections:
            results = await hybrid_retrieve(db, f"{state['stock_code']} {section['title']} {section.get('focus', '')}", filters=filters, final_top_k=5)
            section_findings.append({"section_id": section["id"], "title": section["title"], "evidence": results})
    return {"filing_result": {"section_findings": section_findings}}


async def external_context_agent_node(state: ResearchState) -> dict:
    """联网搜索与实时新闻补充：支持 Tavily/博查搜索 + 免 Key 的东方财富实时个股新闻。"""
    import asyncio
    import httpx
    from app.core.config import settings

    stock_code = state["stock_code"]
    items: list[dict] = []

    # 1. 可选外部搜索引擎（Tavily）
    if settings.web_search_provider == "tavily" and settings.web_search_api_key:
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    "https://api.tavily.com/search",
                    json={
                        "api_key": settings.web_search_api_key,
                        "query": f"{stock_code} {state.get('perspective', '')} 最新动态 业绩",
                        "max_results": 5,
                    },
                )
                resp.raise_for_status()
                for r in resp.json().get("results", []):
                    items.append(
                        {
                            "title": r.get("title", ""),
                            "summary": (r.get("content") or "")[:300],
                            "source": "Tavily",
                            "url": r.get("url", ""),
                            "published_at": r.get("published_date", ""),
                        }
                    )
        except Exception:  # noqa: BLE001
            pass

    # 2. 免 Key 的东方财富实时个股新闻（A 股默认启用）
    if stock_code.endswith((".SH", ".SZ", ".BJ")):
        def _fetch_em_news(sym: str) -> list[dict]:
            import akshare as ak

            df = ak.stock_news_em(symbol=sym)
            out = []
            for _, r in df.head(8).iterrows():
                out.append(
                    {
                        "title": str(r.get("新闻标题", "")),
                        "summary": str(r.get("新闻内容", ""))[:260],
                        "source": str(r.get("文章来源", "东方财富")),
                        "url": str(r.get("新闻链接", "")),
                        "published_at": str(r.get("发布时间", "")),
                    }
                )
            return out

        try:
            news_list = await asyncio.to_thread(_fetch_em_news, stock_code.split(".")[0])
            items.extend(news_list)
        except Exception:  # noqa: BLE001
            pass

    return {"external_result": {"skipped": len(items) == 0, "items": items}}


REPORT_EDITOR_SYSTEM_PROMPT = """你是投研报告总编。请基于量化排雷结果、财报原文证据与外部上下文，
撰写一份结构清晰的 Markdown 深度研报，每个关键数据后用 [编号] 标注来源（编号对应财报原文证据的序号）。"""


async def report_editor_node(state: ResearchState) -> dict:
    sections = (state.get("outline") or {}).get("sections", [])
    filing_findings = (state.get("filing_result") or {}).get("section_findings", [])
    quant = state.get("quant_result") or {}

    evidence_blocks = []
    counter = 1
    citation_map: dict[int, dict] = {}
    for finding in filing_findings:
        for item in finding["evidence"]:
            evidence_blocks.append(f"[{counter}] (第{item['page_number']}页 · {item['section_path']})\n{item['content']}")
            citation_map[counter] = item
            counter += 1

    red_flags_text = "\n".join(f"- {f['rule_name']}（{f['level']}）：{f['message']}" for f in quant.get("red_flags", []))
    ext_items = (state.get("external_result") or {}).get("items", [])
    external_text = "\n".join(
        f"- [{it.get('published_at', '')}] {it.get('title', '')}（{it.get('source', '')}）：{it.get('summary', '')}"
        for it in ext_items[:8]
    )

    user_prompt = (
        f"标的：{state['stock_code']}\n研究视角：{state['perspective']}\n大纲：{sections}\n\n"
        f"财务排雷结果：\n{red_flags_text}\n\n"
        f"最新实时新闻与市场动态：\n{external_text or '无'}\n\n"
        f"财报原文证据：\n" + "\n\n".join(evidence_blocks)
    )
    content, _usage = await chat_complete(
        [{"role": "system", "content": REPORT_EDITOR_SYSTEM_PROMPT}, {"role": "user", "content": user_prompt}], temperature=0.4
    )
    citations = [
        {
            "index": idx,
            "doc_id": item.get("document_id"),
            "page": item["page_number"],
            "bbox": item["bbox_json"],
            "section_path": item["section_path"],
            "snippet": (item.get("content") or "")[:160],
        }
        for idx, item in citation_map.items()
        if f"[{idx}]" in content
    ]
    return {"content_markdown": content, "red_flag_audit": quant, "citations": citations, "_citation_map": citation_map}


NUMBER_PATTERN = re.compile(r"[-+]?\d[\d,]*\.?\d*%?")


async def numerical_verifier_node(state: dict) -> dict:
    """从报告草稿中抽取数字，与 QuantAgent 落库的真实数值做交叉比对，生成核验报告。"""
    content = state.get("content_markdown", "")
    quant_bundle = (state.get("quant_result") or {}).get("bundle", {})

    numbers_in_report = set(NUMBER_PATTERN.findall(content))
    verified_items = []
    mismatch_items = []
    for key, value in quant_bundle.items():
        if value is None:
            continue
        formatted = f"{value:.2f}" if isinstance(value, float) else str(value)
        if formatted in content or any(formatted in n for n in numbers_in_report):
            verified_items.append({"field": key, "value": value, "status": "verified"})
        else:
            mismatch_items.append({"field": key, "value": value, "status": "not_found_in_report"})

    verification_report = {
        "verified_count": len(verified_items),
        "mismatch_count": len(mismatch_items),
        "verified_items": verified_items,
        "mismatch_items": mismatch_items,
    }
    return {"verification_report": verification_report}


def build_research_graph():
    graph = StateGraph(ResearchState)
    graph.add_node("outline_planner", outline_planner_node)
    graph.add_node("human_approval", human_approval_node)
    graph.add_node("quant_agent", quant_agent_node)
    graph.add_node("filing_analyst_agent", filing_analyst_agent_node)
    graph.add_node("external_context_agent", external_context_agent_node)
    graph.add_node("report_editor", report_editor_node)
    graph.add_node("numerical_verifier", numerical_verifier_node)

    graph.set_entry_point("outline_planner")
    graph.add_edge("outline_planner", "human_approval")
    graph.add_conditional_edges("human_approval", fan_out_sub_agents, ["quant_agent", "filing_analyst_agent", "external_context_agent"])
    graph.add_edge("quant_agent", "report_editor")
    graph.add_edge("filing_analyst_agent", "report_editor")
    graph.add_edge("external_context_agent", "report_editor")
    graph.add_edge("report_editor", "numerical_verifier")
    graph.add_edge("numerical_verifier", END)
    return graph


async def start_research_graph(thread_id: str, initial_state: ResearchState) -> dict[str, Any]:
    checkpointer = await get_checkpointer()
    graph = build_research_graph().compile(checkpointer=checkpointer)
    config = {"configurable": {"thread_id": thread_id}}
    result = await graph.ainvoke(initial_state, config=config)
    return result


async def resume_research_graph(thread_id: str, resume_payload: dict) -> dict[str, Any]:
    checkpointer = await get_checkpointer()
    graph = build_research_graph().compile(checkpointer=checkpointer)
    config = {"configurable": {"thread_id": thread_id}}
    result = await graph.ainvoke(Command(resume=resume_payload), config=config)
    return result


def _safe_parse_json(raw: str) -> dict | None:
    import json

    text_ = raw.strip()
    if text_.startswith("```"):
        text_ = "\n".join(ln for ln in text_.splitlines() if not ln.strip().startswith("```"))
    try:
        return json.loads(text_)
    except json.JSONDecodeError:
        return None
