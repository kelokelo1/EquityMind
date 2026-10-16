"""Text2SQL 执行引擎：生成 SQL -> AST 安全校验 -> 只读连接池执行 -> 失败自愈重试 -> 生成 ECharts 配置。"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.database import get_readonly_session
from app.core.llm import chat_complete
from app.core.logging import get_logger
from app.services.text2sql.semantic import build_text2sql_system_prompt
from app.services.text2sql.validator import SQLValidationError, validate_and_enforce_limit

logger = get_logger(__name__)

MAX_SELF_HEAL_RETRIES = 3


@dataclass
class Text2SQLResult:
    sql: str
    columns: list[str]
    rows: list[dict]
    echarts_option: dict | None
    attempts: int


async def run_text2sql(question: str) -> Text2SQLResult:
    system_prompt = build_text2sql_system_prompt()
    messages = [{"role": "system", "content": system_prompt}, {"role": "user", "content": question}]

    last_error: str | None = None
    for attempt in range(1, MAX_SELF_HEAL_RETRIES + 1):
        if last_error:
            messages.append(
                {
                    "role": "user",
                    "content": f"上一次生成的 SQL 执行失败，错误信息：{last_error}\n请修正后重新只输出 SQL。",
                }
            )
        raw_sql, _usage = await chat_complete(messages, fast=True, temperature=0.0)
        candidate_sql = _strip_markdown_fence(raw_sql)

        try:
            safe_sql = validate_and_enforce_limit(candidate_sql)
        except SQLValidationError as exc:
            last_error = f"安全校验未通过：{exc}"
            logger.warning("text2sql_validation_failed", attempt=attempt, error=str(exc), sql=candidate_sql)
            continue

        try:
            columns, rows = await _execute_readonly(safe_sql)
        except DBAPIError as exc:
            last_error = str(exc.orig) if exc.orig else str(exc)
            logger.warning("text2sql_execution_failed", attempt=attempt, error=last_error, sql=safe_sql)
            continue

        echarts_option = build_echarts_option(columns, rows)
        return Text2SQLResult(sql=safe_sql, columns=columns, rows=rows, echarts_option=echarts_option, attempts=attempt)

    raise RuntimeError(f"Text2SQL 在 {MAX_SELF_HEAL_RETRIES} 次重试后仍未生成可执行 SQL，最后错误：{last_error}")


def _strip_markdown_fence(raw: str) -> str:
    text_ = raw.strip()
    if text_.startswith("```"):
        lines = text_.splitlines()
        lines = [ln for ln in lines if not ln.strip().startswith("```")]
        text_ = "\n".join(lines)
    return text_.strip()


async def _execute_readonly(sql: str) -> tuple[list[str], list[dict]]:
    async with get_readonly_session() as session:
        result = await session.execute(text(sql))
        columns = list(result.keys())
        rows = [dict(zip(columns, row)) for row in result.fetchall()]
        return columns, rows


def build_echarts_option(columns: list[str], rows: list[dict]) -> dict | None:
    """根据返回列的数据类型自动生成折线图/柱状图配置：
    第一列（通常是日期/期间/股票代码）作为 X 轴分类，其余数值列作为多系列。
    """
    if not rows or not columns:
        return None

    category_col = columns[0]
    numeric_cols = [c for c in columns[1:] if all(isinstance(r.get(c), (int, float)) or r.get(c) is None for r in rows)]
    if not numeric_cols:
        return None

    categories = [str(r.get(category_col)) for r in rows]
    series = [
        {
            "name": col,
            "type": "line" if len(rows) > 1 else "bar",
            "data": [r.get(col) for r in rows],
        }
        for col in numeric_cols
    ]
    return {
        "title": {"text": "查询结果"},
        "tooltip": {"trigger": "axis"},
        "legend": {"data": numeric_cols},
        "xAxis": {"type": "category", "data": categories},
        "yAxis": {"type": "value"},
        "series": series,
    }
