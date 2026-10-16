"""Text2SQL 语义层：财务表 Schema 描述、单位换算说明、常用指标计算模板与 Few-Shot 示例。

本模块的字符串会被注入到生成 SQL 的 Prompt 中，是 Text2SQL 准确率的核心
保障——必须让 LLM 清楚知道表结构、列的真实业务含义与单位，而不是让它瞎猜。
"""
from __future__ import annotations

FINANCIAL_SCHEMA_DESCRIPTION = """
可查询的只读财务表（equity_readonly 角色，仅能执行 SELECT，禁止访问其他表）：

1. stocks（标的基础信息）
   - code (PK, 如 '600519.SH'/'300750.SZ'/'AAPL')
   - name, market(CN/HK/US), industry, sector, currency

2. financial_statements（财务三表，统一单位：元）
   - stock_code, report_date, report_year, report_period(Q1/H1/Q3/FY), statement_type(income/balance/cashflow)
   - revenue, net_profit, net_profit_deducted, gross_profit（利润表）
   - operating_cash_flow, free_cash_flow, capex（现金流量表）
   - total_assets, total_liabilities, total_equity, cash_and_equivalents,
     short_term_debt, long_term_debt, accounts_receivable, inventory, goodwill, rd_expense（资产负债表）
   - 注意：revenue/net_profit 等金额单位为"元"，如需按"亿元"展示需要 /1e8，按"万元"需要 /1e4

3. financial_metrics（派生财务比率指标，均为小数形式的比率，如 0.15 代表 15%）
   - stock_code, report_date, report_year, report_period
   - roe, roa, gross_margin, net_margin, debt_to_asset, current_ratio, ocf_to_net_profit
   - revenue_yoy, net_profit_yoy（同比增速）, rd_ratio, receivable_yoy, inventory_turnover

4. valuation_history（每日估值历史）
   - stock_code, trade_date, close_price, pe_ttm, pb, ps_ttm, dividend_yield, market_cap
   - pe_percentile_5y, pb_percentile_5y（0~1 之间，代表当前估值在过去 5 年中所处的分位）

硬性规则：
  - 只能生成单条 SELECT 或 WITH ... SELECT 语句，禁止任何 DDL/DML。
  - 禁止查询 pg_catalog / information_schema 等系统表。
  - 查询需要带 LIMIT（不超过 200 行）。
  - 涉及同比/环比时优先直接使用 financial_metrics 里已经计算好的 revenue_yoy / net_profit_yoy 列，
    不要用窗口函数重复计算，除非用户问的指标不在预计算列中。
"""

FEW_SHOT_EXAMPLES = """
示例 1：
问题：贵州茅台最近 5 年营收和净利润趋势
SQL：
SELECT report_year, report_period, revenue, net_profit
FROM financial_statements
WHERE stock_code = '600519.SH' AND statement_type = 'income' AND report_period = 'FY'
ORDER BY report_year DESC
LIMIT 5;

示例 2：
问题：宁德时代当前 PE 处于过去 5 年什么分位
SQL：
SELECT trade_date, pe_ttm, pe_percentile_5y
FROM valuation_history
WHERE stock_code = '300750.SZ'
ORDER BY trade_date DESC
LIMIT 1;

示例 3（存贷双高判断，用于解释口径，实际红旗判断在代码层 red_flags.py 中实现）：
问题：贵州茅台最新一期的资产负债率和流动比率
SQL：
SELECT report_year, report_period, debt_to_asset, current_ratio
FROM financial_metrics
WHERE stock_code = '600519.SH'
ORDER BY report_date DESC
LIMIT 1;
"""


def build_text2sql_system_prompt() -> str:
    return (
        "你是一名财务数据库 SQL 专家。请严格依据下方 Schema 为用户问题生成一条只读 PostgreSQL SELECT 语句。\n\n"
        f"{FINANCIAL_SCHEMA_DESCRIPTION}\n{FEW_SHOT_EXAMPLES}\n"
        "只输出 SQL 语句本身，不要输出任何解释文字，不要使用 Markdown 代码块包裹。"
    )
