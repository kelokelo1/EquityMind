"""个股 AI 速览：用库里的财务数据、估值、排雷结果、跟踪指标和已上传文档原文，生成一页短评。"""
from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.llm import chat_complete
from app.core.logging import get_logger
from app.models.documents import Document
from app.models.financials import FinancialMetric, FinancialStatement, ValuationHistory
from app.models.ops import AlertRule
from app.models.watchlist import Stock
from app.services.quant.bundle import build_financial_bundle
from app.services.quant.red_flags import FlagLevel, run_all_red_flag_checks

logger = get_logger(__name__)

SYSTEM = """你是买方研究员，给基金经理写个股速览。要求：
- 只用下面给出的数据和原文，不要编造任何数字；数据缺失就直说「库里没有」。
- 中文，600 字以内，Markdown，只用这五个二级标题，标题文字原样照写，不加括号说明：
  ## 一句话结论
  ## 业绩与盈利
  ## 估值位置
  ## 风险信号
  ## 接下来盯什么
- 各节写法：业绩与盈利看趋势和拐点、带具体数字；估值位置写 PE/PB 与 5 年分位；风险信号写排雷红黄灯和原文里的风险；
  接下来盯什么列 2-3 条可量化指标，写成「指标 比较符 数值」，方便直接设成跟踪指标。
- 引用原文时在句末标 [编号]，编号对应「原文证据」。没有原文证据就不要标。"""


def _pct(v):
    return f"{float(v) * 100:.1f}%" if v is not None else "—"


def _yi(v):
    return f"{float(v) / 1e8:.1f}亿" if v is not None else "—"


async def generate_brief(db: AsyncSession, stock_code: str) -> tuple[str, list[dict]]:
    stock = (await db.execute(select(Stock).where(Stock.code == stock_code))).scalar_one_or_none()
    name = stock.name if stock and stock.name and stock.name != stock_code else stock_code

    metrics = (
        await db.execute(select(FinancialMetric).where(FinancialMetric.stock_code == stock_code).order_by(FinancialMetric.report_date.desc()).limit(8))
    ).scalars().all()
    incomes = (
        await db.execute(
            select(FinancialStatement)
            .where(FinancialStatement.stock_code == stock_code, FinancialStatement.statement_type == "income")
            .order_by(FinancialStatement.report_date.desc()).limit(8)
        )
    ).scalars().all()
    val = (
        await db.execute(select(ValuationHistory).where(ValuationHistory.stock_code == stock_code).order_by(ValuationHistory.trade_date.desc()).limit(1))
    ).scalar_one_or_none()
    flags = run_all_red_flag_checks(await build_financial_bundle(db, stock_code))
    tracks = (
        await db.execute(select(AlertRule).where(AlertRule.stock_code == stock_code, AlertRule.rule_type == "metric_check"))
    ).scalars().all()

    lines = [f"标的：{name}（{stock_code}），行业：{getattr(stock, 'industry', None) or '未知'}，今天 {date.today()}"]
    if metrics:
        lines.append("\n财务指标（报告期 | ROE | 毛利率 | 净利率 | 营收同比 | 净利同比 | 负债率 | 经营现金流/净利润）：")
        for m in metrics:
            lines.append(
                f"{m.report_year}{m.report_period} | {_pct(m.roe)} | {_pct(m.gross_margin)} | {_pct(m.net_margin)} | {_pct(m.revenue_yoy)} | "
                f"{_pct(m.net_profit_yoy)} | {_pct(m.debt_to_asset)} | {float(m.ocf_to_net_profit):.2f}" if m.ocf_to_net_profit is not None else
                f"{m.report_year}{m.report_period} | {_pct(m.roe)} | {_pct(m.gross_margin)} | {_pct(m.net_margin)} | {_pct(m.revenue_yoy)} | {_pct(m.net_profit_yoy)} | {_pct(m.debt_to_asset)} | —"
            )
    else:
        lines.append("\n财务指标：库里没有")
    if incomes:
        lines.append("\n利润表（报告期 | 营收 | 净利润 | 扣非净利润）：")
        for s in incomes:
            lines.append(f"{s.report_year}{s.report_period} | {_yi(s.revenue)} | {_yi(s.net_profit)} | {_yi(s.net_profit_deducted)}")
    if val:
        parts = []
        for label, v, pct in [("收盘", val.close_price, False), ("PE-TTM", val.pe_ttm, False), ("PB", val.pb, False),
                              ("PE 5年分位", val.pe_percentile_5y, True), ("PB 5年分位", val.pb_percentile_5y, True),
                              ("股息率", val.dividend_yield, True)]:
            if v is not None:
                shown = _pct(v) if pct else "%.2f" % float(v)
                parts.append(f"{label} {shown}")
        lines.append(f"\n估值（{val.trade_date}）：" + ("，".join(parts) or "数据不全"))
    else:
        lines.append("\n估值：库里没有")
    lines.append("\n财务排雷：" + ("；".join(f"{f.rule_name}[{f.level.value}] {f.message}" for f in flags if f.level != FlagLevel.GREEN) or "全部绿灯"))
    if tracks:
        lines.append("\n用户已在跟踪：" + "；".join(f"{(t.threshold_json or {}).get('metric')} {(t.threshold_json or {}).get('op')} {(t.threshold_json or {}).get('value')}" for t in tracks))

    evidence: list[dict] = []
    has_docs = (
        await db.execute(select(Document.id).where(Document.stock_code == stock_code, Document.parse_status == "indexed").limit(1))
    ).first()
    if has_docs:
        try:
            from app.services.rag.retriever import RetrievalFilter, hybrid_retrieve

            evidence = await hybrid_retrieve(
                db, "经营情况 业绩变化原因 主要风险 未来展望", filters=RetrievalFilter(stock_codes=[stock_code]), final_top_k=5
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("brief_retrieve_failed", stock_code=stock_code, error=str(exc))
    if evidence:
        lines.append("\n原文证据：")
        for i, e in enumerate(evidence):
            lines.append(f"[{i + 1}]（第{e['page_number']}页）{(e['content'] or '')[:900]}")

    content, _ = await chat_complete(
        [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "\n".join(lines)}], temperature=0.2
    )
    citations = [
        {"index": i + 1, "document_id": e["document_id"], "page": e["page_number"], "section_path": e.get("section_path")}
        for i, e in enumerate(evidence)
        if f"[{i + 1}]" in content
    ]
    return content.strip(), citations
