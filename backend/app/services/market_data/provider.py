"""市场数据统一抽象层：MarketDataProvider。

同时封装 AkShare（A 股核心数据源：三张报表、财务指标、历史估值、公司公告/
基础信息）与 yfinance（港股/美股补充数据源），对上层业务代码隐藏数据源差异，
统一返回 pandas.DataFrame，并在每次外部请求上加入限流、重试与超时控制。
"""
from __future__ import annotations

import asyncio
from datetime import date, datetime
from typing import Literal

import akshare as ak
import pandas as pd
import yfinance as yf
from tenacity import retry, stop_after_attempt, wait_exponential

from app.core.config import settings
from app.core.logging import get_logger
from app.core.redis import RateLimiter

logger = get_logger(__name__)

_market_rate_limiter = RateLimiter("market_data_calls", max_calls=settings.market_data_rate_limit_per_minute, window_seconds=60)

Market = Literal["CN", "HK", "US"]


def infer_market(stock_code: str) -> Market:
    if stock_code.endswith(".SH") or stock_code.endswith(".SZ") or stock_code.endswith(".BJ"):
        return "CN"
    if stock_code.endswith(".HK"):
        return "HK"
    return "US"


def to_ak_symbol(stock_code: str) -> str:
    """600519.SH -> sh600519，300750.SZ -> sz300750，用于 AkShare 接口的代码格式。"""
    code, _, suffix = stock_code.partition(".")
    return f"{suffix.lower()}{code}"


def _to_number(value) -> float | None:
    """AkShare 摘要接口的数值列有时混入字符串（如 '--' 表示缺失），统一安全转换为 float。"""
    try:
        import numpy as np

        if value is None or (isinstance(value, float) and np.isnan(value)):
            return None
        if isinstance(value, str) and value.strip() in {"", "--", "-"}:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


class MarketDataProvider:
    """统一的行情/财务数据采集入口，所有 Worker 任务都应通过本类获取数据，
    禁止在业务代码里直接调用 akshare/yfinance，便于统一限流、重试与数据源切换。"""

    @retry(wait=wait_exponential(multiplier=1, min=2, max=20), stop=stop_after_attempt(3))
    async def fetch_stock_basic_info(self, stock_code: str) -> dict:
        await _market_rate_limiter.acquire()
        market = infer_market(stock_code)
        if market == "CN":
            return await asyncio.to_thread(self._ak_basic_info, stock_code)
        return await asyncio.to_thread(self._em_ushk_basic_info, stock_code)

    @retry(wait=wait_exponential(multiplier=1, min=2, max=20), stop=stop_after_attempt(3))
    async def fetch_financial_statements(self, stock_code: str, years: int = 10) -> pd.DataFrame:
        """拉取近 N 年三张财报（利润表/资产负债表/现金流量表），返回已标准化长表。"""
        await _market_rate_limiter.acquire()
        market = infer_market(stock_code)
        if market == "CN":
            return await asyncio.to_thread(self._ak_financial_statements, stock_code, years)
        return await asyncio.to_thread(self._em_ushk_financial_statements, stock_code, years)

    @retry(wait=wait_exponential(multiplier=1, min=2, max=20), stop=stop_after_attempt(3))
    async def fetch_valuation_history(self, stock_code: str, years: int = 5) -> pd.DataFrame:
        """拉取近 N 年日频估值数据（PE/PB/PS/股息率/收盘价/市值），用于计算历史分位。"""
        await _market_rate_limiter.acquire()
        market = infer_market(stock_code)
        if market == "CN":
            return await asyncio.to_thread(self._ak_valuation_history, stock_code, years)
        return await asyncio.to_thread(self._em_ushk_valuation_history, stock_code, years)

    # ---------------- AkShare 实现（A 股） ----------------
    def _ak_basic_info(self, stock_code: str) -> dict:
        code = stock_code.split(".")[0]
        try:
            df = ak.stock_individual_info_em(symbol=code)
            info = dict(zip(df["item"], df["value"]))
            return {
                "code": stock_code,
                "name": info.get("股票简称", stock_code),
                "industry": info.get("行业"),
                "market": "CN",
                "currency": "CNY",
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("ak_basic_info_failed", stock_code=stock_code, error=str(exc))
            return {"code": stock_code, "name": stock_code, "industry": None, "market": "CN", "currency": "CNY"}

    def _ak_financial_statements(self, stock_code: str, years: int) -> pd.DataFrame:
        """使用 AkShare 的同花顺财务摘要接口（常用指标分类），该接口已直接提供单季/单年
        主要财务科目的宽表（列为报告期，行为指标名称）。本方法将其转换为长表：
        每行对应一个报告期，列为我们模型字段名的英文列（revenue/net_profit/...），
        同时携带 AkShare 已经计算好的 ROE/毛利率/净利率/资产负债率等比率指标，
        避免我们自己再次用不完整的科目重新推导。
        """
        code = stock_code.split(".")[0]
        try:
            raw = ak.stock_financial_abstract(symbol=code)
        except Exception as exc:  # noqa: BLE001
            logger.warning("ak_financial_abstract_failed", stock_code=stock_code, error=str(exc))
            return pd.DataFrame()

        common = raw[raw["选项"] == "常用指标"].drop(columns=["选项"]).set_index("指标")
        date_columns = [c for c in common.columns if str(c).isdigit() and len(str(c)) == 8]
        cutoff_year = datetime.now().year - years
        date_columns = [c for c in date_columns if int(str(c)[:4]) >= cutoff_year]
        if not date_columns:
            return pd.DataFrame()

        name_map = {
            "营业总收入": "revenue",
            "归母净利润": "net_profit",
            "扣非净利润": "net_profit_deducted",
            "营业成本": "operating_cost",
            "经营现金流量净额": "operating_cash_flow",
            "股东权益合计(净资产)": "total_equity",
            "商誉": "goodwill",
            "净资产收益率(ROE)": "roe",
            "总资产报酬率(ROA)": "roa",
            "毛利率": "gross_margin_pct",
            "销售净利率": "net_margin_pct",
            "资产负债率": "debt_to_asset_pct",
        }

        rows = []
        for date_col in date_columns:
            report_date = pd.to_datetime(str(date_col), format="%Y%m%d", errors="coerce")
            if pd.isna(report_date):
                continue
            record: dict = {"report_date_raw": report_date}
            for cn_name, field in name_map.items():
                if cn_name in common.index:
                    record[field] = _to_number(common.loc[cn_name, date_col])
            if "revenue" in record and "operating_cost" in record and record.get("revenue") is not None and record.get("operating_cost") is not None:
                record["gross_profit"] = record["revenue"] - record["operating_cost"]
            rows.append(record)

        df = pd.DataFrame(rows)
        if not df.empty:
            df["statement_type"] = "income"  # AkShare 摘要为混合口径，统一落入 income 分类，详见 raw_items 保留全量字段
        return df

    def _ak_valuation_history(self, stock_code: str, years: int) -> pd.DataFrame:
        """使用百度估值接口（AkShare 封装）获取个股近 N 年 PE/PB 历史序列。"""
        code = stock_code.split(".")[0]
        try:
            pe_df = ak.stock_zh_valuation_baidu(symbol=code, indicator="市盈率(TTM)", period="全部")
            pb_df = ak.stock_zh_valuation_baidu(symbol=code, indicator="市净率", period="全部")
        except Exception as exc:  # noqa: BLE001
            logger.warning("ak_valuation_history_failed", stock_code=stock_code, error=str(exc))
            return pd.DataFrame()

        if pe_df.empty:
            return pd.DataFrame()
        pe_df = pe_df.rename(columns={"date": "trade_date", "value": "pe_ttm"})
        if not pb_df.empty:
            pb_df = pb_df.rename(columns={"date": "trade_date", "value": "pb"})
            merged = pd.merge(pe_df[["trade_date", "pe_ttm"]], pb_df[["trade_date", "pb"]], on="trade_date", how="outer")
        else:
            merged = pe_df[["trade_date", "pe_ttm"]]

        merged["trade_date"] = pd.to_datetime(merged["trade_date"], errors="coerce")
        cutoff = pd.Timestamp.now() - pd.DateOffset(years=years)
        merged = merged[merged["trade_date"] >= cutoff].dropna(subset=["trade_date"])
        return merged


    # ---------------- 东方财富 + 新浪实现（港股 / 美股，国内服务器直连可用） ----------------
    def _fetch_ushk_indicator_df(self, stock_code: str) -> pd.DataFrame:
        market = infer_market(stock_code)
        try:
            if market == "HK":
                sym = stock_code.split(".")[0].zfill(5)
                return ak.stock_financial_hk_analysis_indicator_em(symbol=sym, indicator="年度")
            us_sym = stock_code.replace(".US", "").replace("$", ".").upper()
            return ak.stock_financial_us_analysis_indicator_em(symbol=us_sym, indicator="年报")
        except Exception as exc:  # noqa: BLE001
            logger.warning("em_ushk_indicator_failed", stock_code=stock_code, error=str(exc))
            return pd.DataFrame()

    def _em_ushk_basic_info(self, stock_code: str) -> dict:
        market = infer_market(stock_code)
        currency = "HKD" if market == "HK" else "USD"
        df = self._fetch_ushk_indicator_df(stock_code)
        if not df.empty:
            name = str(df.iloc[0].get("SECURITY_NAME_ABBR") or stock_code).strip()
            return {"code": stock_code, "name": name, "market": market, "industry": None, "currency": currency}
        return {"code": stock_code, "name": stock_code, "market": market, "industry": None, "currency": currency}

    def _em_ushk_financial_statements(self, stock_code: str, years: int) -> pd.DataFrame:
        market = infer_market(stock_code)
        df = self._fetch_ushk_indicator_df(stock_code)
        if df.empty:
            return pd.DataFrame()
        profit_col = "HOLDER_PROFIT" if market == "HK" else "PARENT_HOLDER_NETPROFIT"
        rows = []
        for _, r in df.head(max(years, 10)).iterrows():
            dt = r.get("STD_REPORT_DATE") or r.get("REPORT_DATE")
            if pd.isna(dt):
                continue
            rows.append(
                {
                    "date": str(dt)[:10],
                    "statement_type": "income",
                    "revenue": _to_number(r.get("OPERATE_INCOME")),
                    "gross_profit": _to_number(r.get("GROSS_PROFIT")),
                    "net_profit": _to_number(r.get(profit_col)),
                    "roe": _to_number(r.get("ROE_AVG")),
                    "roa": _to_number(r.get("ROA")),
                    "gross_margin_pct": _to_number(r.get("GROSS_PROFIT_RATIO")),
                    "net_margin_pct": _to_number(r.get("NET_PROFIT_RATIO")),
                    "debt_to_asset_pct": _to_number(r.get("DEBT_ASSET_RATIO")),
                    "eps": _to_number(r.get("BASIC_EPS")),
                    "bps": _to_number(r.get("BPS")),
                }
            )
        return pd.DataFrame(rows)

    def _em_ushk_valuation_history(self, stock_code: str, years: int) -> pd.DataFrame:
        from app.api.v1.market import _V8_LOCK

        market = infer_market(stock_code)
        try:
            with _V8_LOCK:
                if market == "HK":
                    kdf = ak.stock_hk_hist_sina(symbol=stock_code.split(".")[0].zfill(5), adjust="qfq")
                else:
                    kdf = ak.stock_us_hist_sina(symbol=stock_code.replace(".US", "").replace("$", ".").upper(), adjust="qfq")
        except Exception as exc:  # noqa: BLE001
            logger.warning("ushk_val_kline_failed", stock_code=stock_code, error=str(exc))
            return pd.DataFrame()
        if kdf is None or kdf.empty:
            return pd.DataFrame()

        cutoff = date(date.today().year - years, date.today().month, min(date.today().day, 28)).isoformat()
        kdf = kdf.copy()
        kdf["d_str"] = kdf["date"].astype(str).str.slice(0, 10)
        kdf = kdf[kdf["d_str"] >= cutoff]
        if kdf.empty:
            return pd.DataFrame()

        ind = self._fetch_ushk_indicator_df(stock_code)
        eps_points: list[tuple[str, float | None, float | None]] = []
        if not ind.empty:
            for _, r in ind.iterrows():
                dt = str(r.get("STD_REPORT_DATE") or r.get("REPORT_DATE") or "")[:10]
                eps = _to_number(r.get("BASIC_EPS"))
                bps = _to_number(r.get("BPS"))
                roe = _to_number(r.get("ROE_AVG"))
                if bps is None and eps and roe and roe > 0:
                    bps = eps / (roe / 100.0)
                if dt:
                    eps_points.append((dt, eps, bps))
            eps_points.sort(key=lambda x: x[0])

        out = []
        for _, r in kdf.iterrows():
            d_str = r["d_str"]
            close = _to_number(r.get("close"))
            if close is None or close <= 0:
                continue
            eps = bps = None
            for dt, e, b in eps_points:
                if dt <= d_str:
                    eps, bps = e, b
            if eps is None and eps_points:
                eps, bps = eps_points[0][1], eps_points[0][2]
            pe = (close / eps) if eps and eps > 0 else None
            pb = (close / bps) if bps and bps > 0 else None
            out.append({"date": d_str, "close": close, "pe": pe, "pb": pb})
        return pd.DataFrame(out)

    # ---------------- yfinance 实现（港股/美股） ----------------
    def _yf_basic_info(self, stock_code: str) -> dict:
        ticker = yf.Ticker(stock_code)
        info = ticker.info or {}
        return {
            "code": stock_code,
            "name": info.get("shortName", stock_code),
            "industry": info.get("industry"),
            "market": infer_market(stock_code),
            "currency": info.get("currency", "USD"),
        }

    def _yf_financial_statements(self, stock_code: str, years: int) -> pd.DataFrame:
        ticker = yf.Ticker(stock_code)
        income = ticker.financials.T if ticker.financials is not None else pd.DataFrame()
        balance = ticker.balance_sheet.T if ticker.balance_sheet is not None else pd.DataFrame()
        cashflow = ticker.cashflow.T if ticker.cashflow is not None else pd.DataFrame()
        income["statement_type"], balance["statement_type"], cashflow["statement_type"] = "income", "balance", "cashflow"
        combined = pd.concat([income, balance, cashflow], axis=0)
        return combined.tail(years * 4)

    def _yf_valuation_history(self, stock_code: str, years: int) -> pd.DataFrame:
        ticker = yf.Ticker(stock_code)
        hist = ticker.history(period=f"{years}y")
        hist = hist.reset_index().rename(columns={"Date": "trade_date", "Close": "close_price"})
        return hist


market_data_provider = MarketDataProvider()
