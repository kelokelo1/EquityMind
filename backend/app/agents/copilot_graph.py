"""LangGraph 双栏问答 Copilot 图：意图路由 + 多路并行工具调用 + 融合生成答案。

每次调用 `build_copilot_graph(emit)` 用一个 SSE 事件发射回调函数构建一个
绑定好的图实例（emit 通过闭包捕获，不进入 LangGraph State，避免污染
Checkpoint 持久化内容）。支持多路工具并行（rag_search / text2sql_query /
python_calculator / filing_diff），路由节点可以同时选中多条路径。
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

from langgraph.graph import END, StateGraph

from app.agents.state import CopilotState
from app.core.llm import chat_complete
from app.services.rag.citations import build_citation_prompt_context, extract_and_validate_citations
from app.services.rag.retriever import RetrievalFilter, hybrid_retrieve
from app.services.text2sql.engine import run_text2sql

EmitFn = Callable[[str, dict[str, Any]], Awaitable[None]]

ROUTER_SYSTEM_PROMPT = """你是投研助手的意图路由器。根据用户问题判断需要调用哪些工具，可以多选：
- rag_search：涉及财报原文、管理层讨论、风险条款、细节注解
- text2sql_query：涉及财务趋势、估值分位、多公司指标对比、需要画图
- python_calculator：涉及确定性计算（增速、CAGR、估值测算、杜邦分解），禁止自己心算
- filing_diff：涉及跨年份/跨公司对比同一章节（如"主要风险因素"）的结构化差异

只输出以逗号分隔的工具名（从上述 4 个中选择 1 个或多个），不要输出任何解释。"""


async def _router_node(state: CopilotState, emit: EmitFn) -> CopilotState:
    await emit("status", {"step": "routing", "message": "正在分析问题意图..."})
    raw, _usage = await chat_complete(
        [{"role": "system", "content": ROUTER_SYSTEM_PROMPT}, {"role": "user", "content": state["question"]}], fast=True, temperature=0.0
    )
    candidates = {"rag_search", "text2sql_query", "python_calculator", "filing_diff"}
    route = [tool.strip() for tool in raw.split(",") if tool.strip() in candidates]
    if not route:
        route = ["rag_search"]
    # 在财报精读里针对具体文档提问时，原文永远是第一手依据：即使路由判成"画图/趋势"走 Text2SQL，也要同时检索文档
    if state.get("scope_document_ids") and "rag_search" not in route:
        route = ["rag_search", *route]
    return {**state, "route": route}


async def _tools_node(state: CopilotState, emit: EmitFn) -> CopilotState:
    route = state.get("route", [])
    tasks = {}
    if "rag_search" in route:
        tasks["rag_search"] = _run_rag_search(state, emit)
    if "text2sql_query" in route:
        tasks["text2sql_query"] = _run_text2sql(state, emit)
    if "python_calculator" in route:
        tasks["python_calculator"] = _run_calculator(state, emit)
    if "filing_diff" in route:
        tasks["filing_diff"] = _run_filing_diff(state, emit)

    results = await asyncio.gather(*tasks.values(), return_exceptions=True)
    updates: dict[str, Any] = {}
    for name, result in zip(tasks.keys(), results):
        if isinstance(result, Exception):
            await emit("status", {"step": "tool_error", "message": f"{name} 执行失败：{result}"})
            continue
        updates.update(result)
    return {**state, **updates}


async def _run_rag_search(state: CopilotState, emit: EmitFn) -> dict:
    await emit("tool_start", {"tool": "rag_search", "input": {"question": state["question"]}})
    from app.core.database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        filters = RetrievalFilter(stock_codes=state.get("scope_stock_codes"), document_ids=state.get("scope_document_ids"))
        results = await hybrid_retrieve(db, state["question"], filters=filters)
    await emit("tool_end", {"tool": "rag_search", "summary": f"召回 {len(results)} 个相关片段"})
    return {"rag_results": results}


async def _run_text2sql(state: CopilotState, emit: EmitFn) -> dict:
    await emit("tool_start", {"tool": "text2sql_query", "input": {"question": state["question"]}})
    scope_codes = [c for c in (state.get("scope_stock_codes") or []) if c]
    sql_question = state["question"]
    if scope_codes:
        # 在某只股票的财报里提问时，SQL 也必须限定这只股票，否则可能查出不相关公司的数据
        sql_question += f"\n（只查询以下股票代码：{', '.join(scope_codes)}）"
    result = await run_text2sql(sql_question)
    if scope_codes and result.rows:
        flat = json.dumps(result.rows, ensure_ascii=False, default=str)
        if not any(code.split(".")[0] in flat for code in scope_codes):
            result.echarts_option = None  # 查出来的不是这只股票，不画图，避免误导
    await emit("sql_result", {"sql": result.sql, "columns": result.columns, "rows": result.rows})
    if result.echarts_option:
        await emit("chart", {"title": "查询结果", "echarts_option": result.echarts_option})
    await emit("tool_end", {"tool": "text2sql_query", "summary": f"查询到 {len(result.rows)} 行结果"})
    return {"sql_result": {"sql": result.sql, "rows": result.rows}, "charts": [result.echarts_option] if result.echarts_option else []}


async def _run_calculator(state: CopilotState, emit: EmitFn) -> dict:
    await emit("tool_start", {"tool": "python_calculator", "input": {"question": state["question"]}})
    # 具体计算函数的选择留给生成答案阶段的 LLM 做二次工具调用；此处先占位返回空结果，
    # 实际计算必须调用 services/quant/calculator.py 的纯函数，不允许 LLM 自行心算。
    await emit("tool_end", {"tool": "python_calculator", "summary": "计算器已就绪"})
    return {"calc_result": {}}


async def _run_filing_diff(state: CopilotState, emit: EmitFn) -> dict:
    await emit("tool_start", {"tool": "filing_diff", "input": {"question": state["question"]}})
    from app.core.database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        filters = RetrievalFilter(stock_codes=state.get("scope_stock_codes"))
        results = await hybrid_retrieve(db, state["question"] + " 主要风险因素 主营业务构成", filters=filters, final_top_k=12)
    await emit("tool_end", {"tool": "filing_diff", "summary": f"召回 {len(results)} 个待对比片段"})
    return {"diff_result": {"chunks": results}}


async def _answer_node(state: CopilotState, emit: EmitFn) -> CopilotState:
    await emit("status", {"step": "generating", "message": "正在生成回答..."})
    rag_results = state.get("rag_results", [])
    context_text = build_citation_prompt_context(rag_results) if rag_results else ""

    sql_context = ""
    if state.get("sql_result"):
        sql_context = f"\n\nText2SQL 查询结果：{state['sql_result']['rows'][:20]}"

    system_prompt = (
        "你是专业的投研分析助手。请基于下方上下文回答用户问题，每条关键事实后用 [编号] 标注引用来源，"
        "编号必须对应上下文中的序号，禁止编造不存在的编号；若上下文不足以回答，请明确说明。\n"
        "输出格式：使用 Markdown（小标题、列表、加粗关键数字）；多期或多项数据对比优先用 Markdown 表格；"
        "当数据适合画图（如多年营收/利润/毛利率趋势、结构占比）时，可以额外输出一个 ```echarts 代码块，"
        "内容是一个合法的 ECharts option JSON（只用 title/tooltip/legend/xAxis/yAxis/series 等基础字段，"
        "不要写函数或注释，数据必须来自上下文）；不需要图时不要硬加。"
    )
    user_prompt = f"问题：{state['question']}\n\n上下文：\n{context_text}{sql_context}"

    full_text = ""
    from app.core.llm import chat_stream

    async for delta in chat_stream([{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}]):
        full_text += delta
        await emit("token", {"content": delta})

    citations = extract_and_validate_citations(full_text, rag_results) if rag_results else []
    if citations:
        await emit("citation", {"citations": citations})

    return {**state, "answer_text": full_text, "citations": citations}


def build_copilot_graph(emit: EmitFn):
    async def router(state: CopilotState) -> CopilotState:
        return await _router_node(state, emit)

    async def tools(state: CopilotState) -> CopilotState:
        return await _tools_node(state, emit)

    async def answer(state: CopilotState) -> CopilotState:
        return await _answer_node(state, emit)

    graph = StateGraph(CopilotState)
    graph.add_node("router", router)
    graph.add_node("tools", tools)
    graph.add_node("answer", answer)

    graph.set_entry_point("router")
    graph.add_edge("router", "tools")
    graph.add_edge("tools", "answer")
    graph.add_edge("answer", END)

    return graph.compile()


async def run_copilot_turn(initial_state: CopilotState, emit: EmitFn) -> CopilotState:
    graph = build_copilot_graph(emit)
    final_state = await graph.ainvoke(initial_state)
    await emit("done", {"message_id": final_state.get("session_id"), "trace_id": final_state.get("trace_id")})
    return final_state
