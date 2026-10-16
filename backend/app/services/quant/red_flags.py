"""财务排雷规则引擎：基于确定性规则（非 LLM 判断）识别 8 项经典 A 股/通用财务风险信号，
输出结构化红/黄/绿灯体检报告（含精确触发指标值、阈值与历史趋势）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class FlagLevel(str, Enum):
    RED = "red"
    YELLOW = "yellow"
    GREEN = "green"


@dataclass
class RedFlagResult:
    rule_name: str
    level: FlagLevel
    message: str
    triggered_value: float | None = None
    threshold: float | None = None
    trend: list[float] = field(default_factory=list)


def check_high_debt_and_cash(cash_and_equivalents: float | None, short_term_debt: float | None, long_term_debt: float | None) -> RedFlagResult:
    """规则 1：存贷双高——账面现金充裕却同时背负大量有息负债，可能存在资金占用/财务造假嫌疑。"""
    total_debt = (short_term_debt or 0) + (long_term_debt or 0)
    if cash_and_equivalents and total_debt and cash_and_equivalents > total_debt * 0.8 and total_debt > 0:
        ratio = cash_and_equivalents / total_debt
        return RedFlagResult("存贷双高", FlagLevel.RED, f"货币资金/有息负债 = {ratio:.2f}，账面现金远高于负债规模，需警惕资金占用风险", ratio, 0.8)
    return RedFlagResult("存贷双高", FlagLevel.GREEN, "货币资金与有息负债规模匹配，未见异常")


def check_ocf_below_net_profit_long_term(ocf_history: list[float], net_profit_history: list[float]) -> RedFlagResult:
    """规则 2：经营现金流长期低于净利润——利润质量差，可能存在激进收入确认。"""
    if len(ocf_history) < 3 or len(net_profit_history) < 3:
        return RedFlagResult("经营现金流与净利润背离", FlagLevel.GREEN, "数据不足，暂无法判断")
    periods_below = sum(1 for ocf, np_ in zip(ocf_history, net_profit_history) if np_ and ocf < np_)
    if periods_below >= 3:
        return RedFlagResult(
            "经营现金流与净利润背离", FlagLevel.RED,
            f"最近 {len(ocf_history)} 期中有 {periods_below} 期经营现金流低于净利润，利润含金量低", float(periods_below), 3.0, ocf_history,
        )
    return RedFlagResult("经营现金流与净利润背离", FlagLevel.GREEN, "经营现金流与净利润基本匹配")


def check_receivable_growth_outpace_revenue(receivable_yoy: float | None, revenue_yoy: float | None) -> RedFlagResult:
    """规则 3：应收账款增速显著高于营收增速——可能通过放宽信用政策虚增收入。"""
    if receivable_yoy is None or revenue_yoy is None:
        return RedFlagResult("应收增速异常", FlagLevel.GREEN, "数据不足，暂无法判断")
    gap = receivable_yoy - revenue_yoy
    if gap > 0.2:
        return RedFlagResult("应收增速异常", FlagLevel.RED, f"应收账款同比增速({receivable_yoy:.1%})显著高于营收增速({revenue_yoy:.1%})，差值 {gap:.1%}", gap, 0.2)
    if gap > 0.1:
        return RedFlagResult("应收增速异常", FlagLevel.YELLOW, f"应收账款增速略高于营收增速，差值 {gap:.1%}，建议关注", gap, 0.1)
    return RedFlagResult("应收增速异常", FlagLevel.GREEN, "应收账款增速与营收增速基本匹配")


def check_inventory_turnover_anomaly(turnover_history: list[float]) -> RedFlagResult:
    """规则 4：存货周转率异常恶化——可能存在存货积压或虚增存货。"""
    if len(turnover_history) < 2:
        return RedFlagResult("存货周转异常", FlagLevel.GREEN, "数据不足，暂无法判断")
    latest, prior = turnover_history[-1], turnover_history[-2]
    if prior and latest < prior * 0.6:
        decline = (prior - latest) / prior
        return RedFlagResult("存货周转异常", FlagLevel.RED, f"存货周转率同比骤降 {decline:.1%}，需关注存货积压风险", latest, prior * 0.6, turnover_history)
    return RedFlagResult("存货周转异常", FlagLevel.GREEN, "存货周转率变化正常")


def check_goodwill_to_net_assets_ratio(goodwill: float | None, total_equity: float | None) -> RedFlagResult:
    """规则 5：商誉占净资产比例过高——未来大额商誉减值风险。"""
    if not goodwill or not total_equity:
        return RedFlagResult("商誉占比过高", FlagLevel.GREEN, "无商誉或数据不足")
    ratio = goodwill / total_equity
    if ratio > 0.3:
        return RedFlagResult("商誉占比过高", FlagLevel.RED, f"商誉/净资产 = {ratio:.1%}，远高于安全阈值 30%，存在大额减值风险", ratio, 0.3)
    if ratio > 0.15:
        return RedFlagResult("商誉占比过高", FlagLevel.YELLOW, f"商誉/净资产 = {ratio:.1%}，建议持续关注商誉减值测试结果", ratio, 0.15)
    return RedFlagResult("商誉占比过高", FlagLevel.GREEN, f"商誉/净资产 = {ratio:.1%}，占比健康")


def check_gross_margin_volatility(margin_history: list[float]) -> RedFlagResult:
    """规则 6：毛利率剧烈异动——偏离行业正常波动范围，可能存在成本/收入跨期调节。"""
    if len(margin_history) < 2:
        return RedFlagResult("毛利率剧烈异动", FlagLevel.GREEN, "数据不足，暂无法判断")
    latest, prior = margin_history[-1], margin_history[-2]
    change = abs(latest - prior)
    if change > 0.1:
        return RedFlagResult("毛利率剧烈异动", FlagLevel.RED, f"毛利率环比变动 {change:.1%}，波动幅度显著，建议核查原因", change, 0.1, margin_history)
    return RedFlagResult("毛利率剧烈异动", FlagLevel.GREEN, "毛利率变化平稳")


def check_debt_to_asset_warning(debt_to_asset_history: list[float]) -> RedFlagResult:
    """规则 7：资产负债率预警——绝对水平过高或快速攀升。"""
    if not debt_to_asset_history:
        return RedFlagResult("资产负债率预警", FlagLevel.GREEN, "数据不足，暂无法判断")
    latest = debt_to_asset_history[-1]
    if latest > 0.7:
        return RedFlagResult("资产负债率预警", FlagLevel.RED, f"资产负债率 {latest:.1%}，超过 70% 警戒线", latest, 0.7, debt_to_asset_history)
    if latest > 0.6:
        return RedFlagResult("资产负债率预警", FlagLevel.YELLOW, f"资产负债率 {latest:.1%}，接近警戒水平", latest, 0.6, debt_to_asset_history)
    return RedFlagResult("资产负债率预警", FlagLevel.GREEN, f"资产负债率 {latest:.1%}，处于合理区间")


def check_deducted_profit_deviation(net_profit: float | None, net_profit_deducted: float | None) -> RedFlagResult:
    """规则 8：扣非净利润与归母净利润大幅背离——利润质量受非经常性损益影响较大。"""
    if net_profit is None or net_profit_deducted is None or net_profit == 0:
        return RedFlagResult("扣非利润背离", FlagLevel.GREEN, "数据不足，暂无法判断")
    deviation = abs(net_profit - net_profit_deducted) / abs(net_profit)
    if deviation > 0.5:
        return RedFlagResult("扣非利润背离", FlagLevel.RED, f"扣非净利润与归母净利润差异 {deviation:.1%}，利润主要来自非经常性损益", deviation, 0.5)
    if deviation > 0.3:
        return RedFlagResult("扣非利润背离", FlagLevel.YELLOW, f"扣非净利润与归母净利润差异 {deviation:.1%}，建议关注非经常性损益明细", deviation, 0.3)
    return RedFlagResult("扣非利润背离", FlagLevel.GREEN, "扣非净利润与归母净利润基本一致")


def run_all_red_flag_checks(financial_bundle: dict) -> list[RedFlagResult]:
    """统一入口：传入标准化后的财务数据字典（含历史序列），依次执行全部 8 项规则。"""
    return [
        check_high_debt_and_cash(
            financial_bundle.get("cash_and_equivalents"), financial_bundle.get("short_term_debt"), financial_bundle.get("long_term_debt")
        ),
        check_ocf_below_net_profit_long_term(financial_bundle.get("ocf_history", []), financial_bundle.get("net_profit_history", [])),
        check_receivable_growth_outpace_revenue(financial_bundle.get("receivable_yoy"), financial_bundle.get("revenue_yoy")),
        check_inventory_turnover_anomaly(financial_bundle.get("inventory_turnover_history", [])),
        check_goodwill_to_net_assets_ratio(financial_bundle.get("goodwill"), financial_bundle.get("total_equity")),
        check_gross_margin_volatility(financial_bundle.get("gross_margin_history", [])),
        check_debt_to_asset_warning(financial_bundle.get("debt_to_asset_history", [])),
        check_deducted_profit_deviation(financial_bundle.get("net_profit"), financial_bundle.get("net_profit_deducted")),
    ]
