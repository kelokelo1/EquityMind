"""确定性财务计算器：同比/环比/CAGR/估值测算/杜邦分解。严禁让 LLM 心算这些数值，
LangGraph 的 python_calculator 工具节点只能调用本模块的纯函数。"""
from __future__ import annotations

from dataclasses import dataclass


def yoy_growth(current: float | None, prior_year_same_period: float | None) -> float | None:
    """同比增速 = (本期 - 去年同期) / |去年同期|。"""
    if current is None or prior_year_same_period in (None, 0):
        return None
    return (current - prior_year_same_period) / abs(prior_year_same_period)


def qoq_growth(current: float | None, prior_period: float | None) -> float | None:
    """环比增速 = (本期 - 上期) / |上期|。"""
    if current is None or prior_period in (None, 0):
        return None
    return (current - prior_period) / abs(prior_period)


def cagr(begin_value: float | None, end_value: float | None, years: float) -> float | None:
    """复合年均增长率 CAGR = (期末/期初)^(1/年数) - 1。"""
    if not begin_value or not end_value or begin_value <= 0 or end_value <= 0 or years <= 0:
        return None
    return (end_value / begin_value) ** (1 / years) - 1


@dataclass
class DupontDecomposition:
    net_margin: float | None
    asset_turnover: float | None
    equity_multiplier: float | None
    roe: float | None


def dupont_decompose(net_profit: float | None, revenue: float | None, total_assets: float | None, total_equity: float | None) -> DupontDecomposition:
    """杜邦分解：ROE = 净利率 × 总资产周转率 × 权益乘数。"""
    net_margin = (net_profit / revenue) if net_profit is not None and revenue else None
    asset_turnover = (revenue / total_assets) if revenue is not None and total_assets else None
    equity_multiplier = (total_assets / total_equity) if total_assets is not None and total_equity else None
    roe = None
    if net_margin is not None and asset_turnover is not None and equity_multiplier is not None:
        roe = net_margin * asset_turnover * equity_multiplier
    return DupontDecomposition(net_margin, asset_turnover, equity_multiplier, roe)


def dcf_fair_value_per_share(
    free_cash_flows: list[float],
    discount_rate: float,
    terminal_growth_rate: float,
    shares_outstanding: float,
    net_debt: float = 0.0,
) -> float | None:
    """简化版两阶段 DCF 估值：显性预测期现金流折现 + 永续增长终值折现。"""
    if not free_cash_flows or shares_outstanding <= 0 or discount_rate <= terminal_growth_rate:
        return None
    pv_explicit = sum(cf / ((1 + discount_rate) ** (i + 1)) for i, cf in enumerate(free_cash_flows))
    terminal_value = free_cash_flows[-1] * (1 + terminal_growth_rate) / (discount_rate - terminal_growth_rate)
    pv_terminal = terminal_value / ((1 + discount_rate) ** len(free_cash_flows))
    enterprise_value = pv_explicit + pv_terminal
    equity_value = enterprise_value - net_debt
    return equity_value / shares_outstanding


def percentile_rank(value: float, history: list[float]) -> float | None:
    """计算 value 在 history 序列中的历史分位（0~1）。"""
    if not history or value is None:
        return None
    below_or_equal = sum(1 for h in history if h <= value)
    return below_or_equal / len(history)
