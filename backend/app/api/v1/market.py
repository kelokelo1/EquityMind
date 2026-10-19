"""行情路由：股票搜索（快捷添加自选用）、K 线、批量迷你行情。

数据源：
  - 股票代码表：AkShare `stock_info_a_code_name`（全量约 5000+ 只，首次拉取约 20s），
    进程内存 + Redis 双层缓存 24h，并在应用启动时后台预热，搜索时不阻塞。
  - K 线：A 股优先东方财富 `stock_zh_a_hist_em`，失败兜底新浪 `stock_zh_a_hist_sina`；
    港美股走 yfinance。结果在 Redis 缓存 10 分钟。
  - 都失败时，用本地 `valuation_history.close_price` 退化成收盘价序列，保证图表不空。
"""
from __future__ import annotations

import asyncio
import threading
import json
import re
import time
from datetime import date, timedelta
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.logging import get_logger
from app.core.redis import get_redis
from app.models.financials import ValuationHistory
from app.models.watchlist import Stock, WatchlistItem
from app.services.market_data.provider import infer_market

logger = get_logger(__name__)

_V8_LOCK = threading.Lock()  # 见 _fetch_kline_sync：V8 不能并发初始化

router = APIRouter(prefix="/market", tags=["market"])

_CODE_LIST_CACHE_KEY = "market:code_list:v1"
_CODE_LIST_TTL = 24 * 3600
_KLINE_TTL = 4 * 3600

_code_list: list[dict] | None = None
_code_list_loaded_at = 0.0
_code_list_lock = asyncio.Lock()

# 搜索框为空时展示的热门标的，便于一键加入自选
POPULAR_STOCKS = [
    ("600519.SH", "贵州茅台"),
    ("300750.SZ", "宁德时代"),
    ("600036.SH", "招商银行"),
    ("002594.SZ", "比亚迪"),
    ("000333.SZ", "美的集团"),
    ("601318.SH", "中国平安"),
    ("000858.SZ", "五粮液"),
    ("600900.SH", "长江电力"),
]


def _a_share_suffix(code: str) -> str:
    if code.startswith(("6", "9")) and not code.startswith("92"):
        return "SH"
    if code.startswith(("4", "8", "92")):
        return "BJ"
    return "SZ"


def _fetch_code_list_sync() -> list[dict]:
    import akshare as ak

    df = ak.stock_info_a_code_name()
    rows = []
    for code, name in zip(df["code"], df["name"]):
        code = str(code).zfill(6)
        rows.append({"code": f"{code}.{_a_share_suffix(code)}", "name": str(name).replace(" ", "").replace("\u3000", "")})
    return rows


async def _get_code_list() -> list[dict]:
    global _code_list, _code_list_loaded_at
    if _code_list is not None and time.time() - _code_list_loaded_at < _CODE_LIST_TTL:
        return _code_list
    async with _code_list_lock:
        if _code_list is not None and time.time() - _code_list_loaded_at < _CODE_LIST_TTL:
            return _code_list
        client = get_redis()
        try:
            cached = await client.get(_CODE_LIST_CACHE_KEY)
            if cached:
                _code_list = json.loads(cached)
                _code_list_loaded_at = time.time()
                return _code_list
            rows = await asyncio.to_thread(_fetch_code_list_sync)
            await client.set(_CODE_LIST_CACHE_KEY, json.dumps(rows, ensure_ascii=False), ex=_CODE_LIST_TTL)
            _code_list = rows
            _code_list_loaded_at = time.time()
            return rows
        finally:
            await client.aclose()


async def warmup_code_list() -> None:
    """应用启动时后台预热代码表，失败只记日志（搜索会退化到本地 stocks 表）。"""
    try:
        rows = await _get_code_list()
        logger.info("market_code_list_ready", count=len(rows))
    except Exception as exc:  # noqa: BLE001
        logger.warning("market_code_list_warmup_failed", error=str(exc))
        return
    # 回填历史上「名称=代码」的标的（早期添加自选时未取到简称）
    try:
        from app.core.database import AsyncSessionLocal

        name_map = {r["code"]: r["name"] for r in rows}
        async with AsyncSessionLocal() as db:
            stocks = (await db.execute(select(Stock).where(Stock.name == Stock.code))).scalars().all()
            for s in stocks:
                if s.code in name_map:
                    s.name = name_map[s.code]
            await db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("stock_name_backfill_failed", error=str(exc))


def _normalize_query_code(q: str) -> str:
    return q.strip().upper()


@router.get("/search")
async def search_stocks(q: str = "", limit: int = Query(8, ge=1, le=30), db: AsyncSession = Depends(get_db)):
    """按代码前缀 / 名称模糊匹配。q 为空时返回热门标的。"""
    q = q.strip()
    if not q:
        stmt = (
            select(Stock.code, Stock.name, Stock.market)
            .join(WatchlistItem, WatchlistItem.stock_code == Stock.code)
            .order_by(WatchlistItem.added_at.desc())
        )
        rows = (await db.execute(stmt)).all()
        out, seen_wl = [], set()
        for code, name, market in rows:
            if code not in seen_wl:
                seen_wl.add(code)
                out.append({"code": code, "name": name, "market": market})
            if len(out) >= limit:
                break
        return out

    results: list[dict] = []
    seen: set[str] = set()
    qu = _normalize_query_code(q)

    code_list: list[dict] = []
    if _code_list is not None:
        code_list = _code_list
    else:
        # 代码表还在预热中：不阻塞请求，最多等 1.5s，否则先用本地表兜底
        try:
            code_list = await asyncio.wait_for(asyncio.shield(_get_code_list()), timeout=1.5)
        except Exception:  # noqa: BLE001
            code_list = []

    if code_list:
        prefix_hits = [r for r in code_list if r["code"].startswith(qu)]
        name_hits = [r for r in code_list if q in r["name"] and r not in prefix_hits]
        for r in prefix_hits + name_hits:
            if r["code"] not in seen:
                seen.add(r["code"])
                results.append({**r, "market": "CN"})
            if len(results) >= limit:
                break

    if len(results) < limit:
        stmt = select(Stock).where(or_(Stock.code.ilike(f"{qu}%"), Stock.name.ilike(f"%{q}%"))).limit(limit)
        for s in (await db.execute(stmt)).scalars():
            if s.code not in seen:
                seen.add(s.code)
                results.append({"code": s.code, "name": s.name, "market": s.market})

    # 补充港美股全球联想（支持直接搜「英伟达」「苹果」「腾讯」「NVDA」「AAPL」等）
    if len(results) < limit:
        try:
            from app.api.v1.quotes import _suggest_sync

            sugs = await asyncio.to_thread(_suggest_sync, q)
            for it in sugs:
                tab = it.get("tab")
                sym = it.get("symbol") or ""
                if tab == "us" and sym.startswith("gb_"):
                    c = sym[3:].replace("$", ".").upper()
                    mkt = "US"
                elif tab == "hk" and sym.startswith("hk") and sym[2:].isdigit():
                    c = sym[2:].zfill(5) + ".HK"
                    mkt = "HK"
                else:
                    continue
                if c not in seen:
                    seen.add(c)
                    results.append({"code": c, "name": it.get("name") or c, "market": mkt})
                if len(results) >= limit:
                    break
        except Exception:  # noqa: BLE001
            pass

    # 用户直接输入纯 ASCII 完整代码（如 AAPL、0700.HK）但联想里没有时，允许直接添加（禁止把中文名当代码）
    if not results and qu.isascii() and (qu.replace(".", "").isalnum()) and len(qu) >= 2:
        results.append({"code": qu, "name": qu, "market": infer_market(qu)})
    return results[:limit]


# ---------------------------------------------------------------- K 线

_PERIOD_MAP = {"daily": "daily", "weekly": "weekly", "monthly": "monthly"}


def _resample_kline(rows: list[dict], period: str) -> list[dict]:
    """将日线聚合为周K / 月K（新浪接口返回日线，前端切周K/月K时直接聚合）。"""
    if period == "daily" or not rows:
        return rows
    buckets: dict[str, list[dict]] = {}
    order: list[str] = []
    for r in rows:
        d = date.fromisoformat(r["date"])
        if period == "weekly":
            iso = d.isocalendar()
            key = f"{iso.year}-W{iso.week:02d}"
        else:
            key = r["date"][:7]
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(r)
    out: list[dict] = []
    prev_close: float | None = None
    for k in order:
        grp = buckets[k]
        o = grp[0]["open"]
        c = grp[-1]["close"]
        h = max(x["high"] for x in grp)
        l = min(x["low"] for x in grp)
        vol = sum(x.get("volume", 0.0) for x in grp)
        amt = sum(x.get("amount", 0.0) for x in grp)
        pct = round((c / prev_close - 1) * 100, 2) if prev_close else 0.0
        out.append(
            {
                "date": grp[-1]["date"],
                "open": o,
                "close": c,
                "high": h,
                "low": l,
                "volume": vol,
                "amount": amt,
                "pct": pct,
                "turnover": 0.0,
            }
        )
        prev_close = c
    return out


def _df_to_kline_rows(df, start: date, vol_div: float = 1.0) -> list[dict]:
    rows, prev = [], None
    start_iso = start.isoformat()
    for _, r in df.iterrows():
        dt = str(r["date"])[:10]
        if dt < start_iso:
            continue
        close = float(r["close"])
        rows.append(
            {
                "date": dt,
                "open": float(r["open"]),
                "close": close,
                "high": float(r["high"]),
                "low": float(r["low"]),
                "volume": float(r.get("volume", 0) or 0) / vol_div,
                "amount": float(r.get("amount", 0) or 0),
                "pct": round((close / prev - 1) * 100, 2) if prev else 0.0,
                "turnover": float(r.get("turnover", 0) or 0) * 100,
            }
        )
        prev = close
    return rows


def _is_cn_index(code: str) -> bool:
    c = code.upper()
    return (c.endswith(".SH") and c.startswith(("000", "880"))) or (c.endswith(".SZ") and c.startswith("399")) or (c.endswith(".BJ") and c.startswith("899"))


def _fetch_kline_sync(code: str, period: str, start: date) -> list[dict]:
    import akshare as ak

    code = code.strip().upper()
    market = infer_market(code)

    # 1) A 股指数（如 000001.SH / 000300.SH / 399006.SZ）
    if market == "CN" and _is_cn_index(code):
        symbol, suffix = code.split(".")[0], code.split(".")[-1].lower()
        with _V8_LOCK:
            df = ak.index_zh_daily_sina(symbol=f"{suffix}{symbol}")
        return _resample_kline(_df_to_kline_rows(df, start, vol_div=100.0), period)

    # 2) A 股个股
    if market == "CN":
        symbol = code.split(".")[0]
        start_str = start.strftime("%Y%m%d")
        try:
            df = ak.stock_zh_a_hist_em(symbol=symbol, period=period, start_date=start_str, adjust="qfq")
            return [
                {
                    "date": str(r["日期"])[:10],
                    "open": float(r["开盘"]),
                    "close": float(r["收盘"]),
                    "high": float(r["最高"]),
                    "low": float(r["最低"]),
                    "volume": float(r["成交量"]),
                    "amount": float(r["成交额"]),
                    "pct": float(r["涨跌幅"]),
                    "turnover": float(r["换手率"]),
                }
                for _, r in df.iterrows()
            ]
        except Exception as exc:  # noqa: BLE001
            logger.warning("kline_em_failed_fallback_sina", code=code, error=str(exc))
            suffix = code.split(".")[-1].lower()
            with _V8_LOCK:
                df = ak.stock_zh_a_hist_sina(symbol=f"{suffix}{symbol}", start_date=start_str, adjust="qfq")
            return _resample_kline(_df_to_kline_rows(df, start, vol_div=100.0), period)

    # 3) 港股（国内直连新浪 stock_hk_hist_sina）
    if market == "HK":
        sym5 = code.split(".")[0].zfill(5)
        try:
            with _V8_LOCK:
                df = ak.stock_hk_hist_sina(symbol=sym5, adjust="qfq")
            return _resample_kline(_df_to_kline_rows(df, start, vol_div=1.0), period)
        except Exception as exc:  # noqa: BLE001
            logger.warning("kline_hk_sina_failed", code=code, error=str(exc))

    # 4) 美股（国内直连新浪 stock_us_hist_sina）
    if market == "US":
        us_sym = code.replace(".US", "").replace("$", ".")
        try:
            with _V8_LOCK:
                df = ak.stock_us_hist_sina(symbol=us_sym, adjust="qfq")
            return _resample_kline(_df_to_kline_rows(df, start, vol_div=1.0), period)
        except Exception as exc:  # noqa: BLE001
            logger.warning("kline_us_sina_failed", code=code, error=str(exc))

    # 5) 兜底 yfinance
    import yfinance as yf

    interval = {"daily": "1d", "weekly": "1wk", "monthly": "1mo"}[period]
    df = yf.Ticker(code).history(start=start.isoformat(), interval=interval, auto_adjust=True)
    rows, prev = [], None
    for idx, r in df.iterrows():
        close = float(r["Close"])
        rows.append(
            {
                "date": idx.strftime("%Y-%m-%d"),
                "open": float(r["Open"]),
                "close": close,
                "high": float(r["High"]),
                "low": float(r["Low"]),
                "volume": float(r["Volume"]),
                "amount": 0.0,
                "pct": round((close / prev - 1) * 100, 2) if prev else 0.0,
                "turnover": 0.0,
            }
        )
        prev = close
    return rows


async def _get_kline(code: str, period: str, db: AsyncSession | None = None) -> tuple[list[dict], str]:
    """返回 (K 线列表, 数据来源)。带 Redis 缓存与本地估值表兜底。"""
    cache_key = f"market:kline:v1:{code}:{period}"
    client = get_redis()
    try:
        cached = await client.get(cache_key)
        if cached:
            payload = json.loads(cached)
            return payload["rows"], payload["source"]
        years = {"daily": 2, "weekly": 6, "monthly": 15}[period]
        start = date.today() - timedelta(days=365 * years)
        try:
            rows = await asyncio.to_thread(_fetch_kline_sync, code, period, start)
            source = "live"
        except Exception as exc:  # noqa: BLE001
            logger.warning("kline_fetch_failed", code=code, period=period, error=str(exc))
            rows, source = [], "none"
        if not rows and db is not None:
            rows = await _kline_from_valuation(db, code)
            source = "valuation_close" if rows else "none"
        if rows:
            await client.set(cache_key, json.dumps({"rows": rows, "source": source}), ex=_KLINE_TTL)
        return rows, source
    finally:
        await client.aclose()


async def _kline_from_valuation(db: AsyncSession, code: str) -> list[dict]:
    stmt = (
        select(ValuationHistory.trade_date, ValuationHistory.close_price)
        .where(ValuationHistory.stock_code == code, ValuationHistory.close_price.is_not(None))
        .order_by(ValuationHistory.trade_date.desc())
        .limit(500)
    )
    data = list(reversed((await db.execute(stmt)).all()))
    rows, prev = [], None
    for d, c in data:
        c = float(c)
        o = prev if prev is not None else c
        rows.append(
            {"date": d.isoformat(), "open": o, "close": c, "high": max(o, c), "low": min(o, c), "volume": 0.0,
             "amount": 0.0, "pct": round((c / prev - 1) * 100, 2) if prev else 0.0, "turnover": 0.0}
        )
        prev = c
    return rows


def _parse_live_date(time_str: str | None) -> str | None:
    if not time_str:
        return None
    d = time_str.strip().split(" ")[0].replace("/", "-")
    return d if len(d) == 10 and d[4] == "-" and d[7] == "-" else None


async def _fetch_live_quotes_map(codes: list[str]) -> dict[str, dict]:
    from app.api.v1.quotes import _code_to_sina, _quotes

    code_to_sym: dict[str, str] = {}
    syms: list[str] = []
    for c in codes:
        sym = _code_to_sina(c)
        if sym:
            code_to_sym[c] = sym
            syms.append(sym)
    if not syms:
        return {}
    try:
        items = await _quotes(syms)
    except Exception as exc:  # noqa: BLE001
        logger.warning("live_quotes_batch_failed", error=str(exc))
        return {}
    by_sym = {it["symbol"]: it for it in items if it.get("price") is not None}
    return {c: by_sym[sym] for c, sym in code_to_sym.items() if sym in by_sym}


def _merge_live_candle(rows: list[dict], live: dict | None) -> list[dict]:
    if not live or live.get("price") is None:
        return rows
    d = _parse_live_date(live.get("time"))
    if not d:
        return rows
    # 美股新浪 time 是北京时间（如盘后次日早 09:16），若历史最后一日价格与实时价完全一致且日期差 <= 1 天，沿用美东交易日
    price = float(live["price"])
    prev = float(live["prev"]) if live.get("prev") else (rows[-1]["close"] if rows else price)
    if live.get("symbol", "").startswith("gb_") and rows and abs(rows[-1]["close"] - price) < 1e-4:
        return rows
    candle = {
        "date": d,
        "open": float(live.get("open") or price),
        "close": price,
        "high": float(live.get("high") or price),
        "low": float(live.get("low") or price),
        "volume": float(live.get("volume") or 0.0),
        "amount": float(live.get("amount") or 0.0),
        "pct": round(float(live["pct"]), 2) if live.get("pct") is not None else (round((price / prev - 1) * 100, 2) if prev else 0.0),
        "turnover": rows[-1].get("turnover", 0.0) if rows and rows[-1]["date"] == d else 0.0,
    }
    out = list(rows)
    if out and out[-1]["date"] == d:
        out[-1] = {**out[-1], **candle}
    elif not out or d > out[-1]["date"]:
        out.append(candle)
    return out


@router.get("/{stock_code}/kline")
async def get_kline(stock_code: str, period: str = "daily", db: AsyncSession = Depends(get_db)):
    if period not in _PERIOD_MAP:
        raise HTTPException(400, "period 仅支持 daily / weekly / monthly")
    code = stock_code.upper()
    rows, source = await _get_kline(code, period, db)
    if period == "daily":
        live_map = await _fetch_live_quotes_map([code])
        if code in live_map:
            rows = _merge_live_candle(rows, live_map[code])
            source = "live"
    return {"code": code, "period": period, "source": source, "rows": rows}


def _summarize(code: str, rows: list[dict]) -> dict:
    if not rows:
        return {"code": code, "price": None, "change": None, "pct": None, "spark": [], "date": None}
    last = rows[-1]
    prev_close = rows[-2]["close"] if len(rows) > 1 else last["open"]
    change = last["close"] - prev_close
    return {
        "code": code,
        "price": last["close"],
        "change": round(change, 4),
        "pct": round(change / prev_close * 100, 2) if prev_close else None,
        "high": last["high"],
        "low": last["low"],
        "volume": last["volume"],
        "amount": last["amount"],
        "turnover": last.get("turnover"),
        "date": last["date"],
        "spark": [r["close"] for r in rows[-60:]],
        "high_52w": max(r["high"] for r in rows[-250:]),
        "low_52w": min(r["low"] for r in rows[-250:]),
    }


@router.get("/quotes")
async def get_quotes(codes: str, db: AsyncSession = Depends(get_db)):
    """批量迷你行情（直连实时现价 + 近 60 日历史走势图），实时价不走 Redis 缓存。"""
    code_list = [c.strip().upper() for c in codes.split(",") if c.strip()][:40]
    sem = asyncio.Semaphore(4)

    async def one_kline(code: str) -> list[dict]:
        async with sem:
            try:
                rows, _ = await _get_kline(code, "daily")
                return rows
            except Exception as exc:  # noqa: BLE001
                logger.warning("quote_kline_failed", code=code, error=str(exc))
                return []

    live_map, kline_lists = await asyncio.gather(
        _fetch_live_quotes_map(code_list),
        asyncio.gather(*(one_kline(c) for c in code_list)),
    )

    results: list[dict] = []
    for code, rows in zip(code_list, kline_lists):
        live = live_map.get(code)
        merged_rows = _merge_live_candle(rows, live)
        summary = _summarize(code, merged_rows)
        if live and live.get("price") is not None:
            price = float(live["price"])
            summary["price"] = price
            if live.get("chg") is not None:
                summary["change"] = round(float(live["chg"]), 4)
            if live.get("pct") is not None:
                summary["pct"] = round(float(live["pct"]), 2)
            if live.get("high") is not None:
                summary["high"] = float(live["high"])
                summary["high_52w"] = max(summary.get("high_52w") or price, float(live["high"]))
            if live.get("low") is not None:
                summary["low"] = float(live["low"])
                summary["low_52w"] = min(summary.get("low_52w") or price, float(live["low"]))
            if live.get("volume") is not None:
                summary["volume"] = float(live["volume"])
            if live.get("amount") is not None:
                summary["amount"] = float(live["amount"])
            live_d = _parse_live_date(live.get("time"))
            if live_d and not (live.get("symbol", "").startswith("gb_") and rows and abs(rows[-1]["close"] - price) < 1e-4):
                summary["date"] = live_d
        results.append(summary)

    # 实时源与历史 K 线都失败的标的再用本地估值表兜底（串行，避免共享 session 并发）
    for i, r in enumerate(results):
        if r["price"] is None:
            results[i] = _summarize(r["code"], await _kline_from_valuation(db, r["code"]))
    return results


# ---------------------------------------------------------------- 财报公告 & 券商研报资料

_ALLOWED_PDF_HOSTS = {"static.cninfo.com.cn", "pdf.dfcfw.com"}
_MATERIALS_TTL = 1800


def _strip_html(s: str) -> str:
    return re.sub(r"<[^>]+>", "", s or "").strip()


_CNINFO_ORG_CACHE: dict[str, str] = {}


def _cninfo_org_id(symbol: str, headers: dict) -> str:
    if symbol in _CNINFO_ORG_CACHE:
        return _CNINFO_ORG_CACHE[symbol]
    org_id = ""
    try:
        r = httpx.post(
            "http://www.cninfo.com.cn/new/information/topSearch/query",
            data={"keyWord": symbol, "maxNum": 5},
            headers=headers,
            timeout=10.0,
        )
        for item in r.json() or []:
            if str(item.get("code")) == symbol:
                org_id = str(item.get("orgId") or "")
                break
    except Exception:  # noqa: BLE001
        pass
    if not org_id:
        try:
            r = httpx.get("http://www.cninfo.com.cn/new/data/szse_stock.json", headers=headers, timeout=15.0)
            for item in (r.json() or {}).get("stockList", []):
                _CNINFO_ORG_CACHE[str(item.get("code"))] = str(item.get("orgId") or "")
            org_id = _CNINFO_ORG_CACHE.get(symbol, "")
        except Exception:  # noqa: BLE001
            pass
    if org_id:
        _CNINFO_ORG_CACHE[symbol] = org_id
    return org_id


def _fetch_cninfo_filings_sync(stock_code: str, limit: int = 12) -> list[dict]:
    """调用巨潮资讯网官方公开接口，获取 A 股年报/半年报/季报 PDF 列表。"""
    symbol = stock_code.split(".")[0]
    suffix = stock_code.split(".")[-1].upper() if "." in stock_code else ""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "http://www.cninfo.com.cn/new/commonUrl/pageOfSearch?url=disclosure/list/search",
        "Origin": "http://www.cninfo.com.cn",
    }

    # 1. 查询 orgId（topSearch 只接受 POST；失败时用巨潮的全量股票表兜底）
    org_id = _cninfo_org_id(symbol, headers)

    column = "sse" if suffix == "SH" else "szse"
    stock_param = f"{symbol},{org_id}" if org_id else symbol
    resp = httpx.post(
        "http://www.cninfo.com.cn/new/hisAnnouncement/query",
        data={
            "stock": stock_param,
            "tabName": "fulltext",
            "pageSize": limit,
            "pageNum": 1,
            "column": column,
            "category": "category_ndbg_szsh;category_bndbg_szsh;category_yjdbg_szsh;category_sjdbg_szsh",
            "plate": "",
            "seDate": "",
            "searchkey": "",
            "secid": "",
            "sortName": "",
            "sortType": "",
            "isHLtitle": "true",
        },
        headers=headers,
        timeout=15.0,
    )
    anns = (resp.json() or {}).get("announcements") or []
    out: list[dict] = []
    for a in anns:
        adj = a.get("adjunctUrl") or ""
        if not adj.lower().endswith(".pdf"):
            continue
        ts = a.get("announcementTime")
        pub_date = time.strftime("%Y-%m-%d", time.localtime(ts / 1000)) if isinstance(ts, (int, float)) else ""
        title = _strip_html(a.get("announcementTitle") or "")
        doc_type = "annual_report" if "年度报告" in title and "半年度" not in title else "quarterly_report"
        out.append(
            {
                "title": title,
                "date": pub_date,
                "source": "巨潮资讯",
                "doc_type": doc_type,
                "pdf_url": f"https://static.cninfo.com.cn/{adj.lstrip('/')}",
            }
        )
    return out


def _fetch_broker_reports_sync(stock_code: str, limit: int = 12) -> list[dict]:
    """调用东方财富个股研报接口，获取券商研报列表与 PDF 直链。"""
    import akshare as ak

    symbol = stock_code.split(".")[0]
    df = ak.stock_research_report_em(symbol=symbol)
    out: list[dict] = []
    for _, r in df.head(limit).iterrows():
        pdf_url = str(r.get("报告PDF链接") or "").strip()
        if not pdf_url.startswith("http"):
            continue
        out.append(
            {
                "title": str(r.get("报告名称") or "").strip(),
                "org": str(r.get("机构") or "").strip(),
                "rating": str(r.get("东财评级") or "").strip(),
                "date": str(r.get("日期") or "")[:10],
                "source": "东方财富",
                "doc_type": "broker_report",
                "pdf_url": pdf_url,
            }
        )
    return out


@router.get("/{stock_code}/materials")
async def get_stock_materials(stock_code: str):
    """获取个股官方财报 PDF（巨潮资讯）与券商研报 PDF（东方财富），Redis 缓存 30 分钟。"""
    code = stock_code.strip().upper()
    cache_key = f"market:materials:v1:{code}"
    client = get_redis()
    try:
        cached = await client.get(cache_key)
        if cached:
            return json.loads(cached)

        filings: list[dict] = []
        broker_reports: list[dict] = []
        if infer_market(code) == "CN":
            f_task = asyncio.to_thread(_fetch_cninfo_filings_sync, code, 12)
            b_task = asyncio.to_thread(_fetch_broker_reports_sync, code, 12)
            f_res, b_res = await asyncio.gather(f_task, b_task, return_exceptions=True)
            if isinstance(f_res, list):
                filings = f_res
            if isinstance(b_res, list):
                broker_reports = b_res

        payload = {"code": code, "filings": filings, "broker_reports": broker_reports}
        # 两类都拿到才缓存 30 分钟；只拿到一类时只缓存 2 分钟，避免一次接口抖动让「官方财报」空半小时
        if filings and broker_reports:
            await client.set(cache_key, json.dumps(payload, ensure_ascii=False), ex=_MATERIALS_TTL)
        elif filings or broker_reports:
            await client.set(cache_key, json.dumps(payload, ensure_ascii=False), ex=120)
        return payload
    finally:
        await client.aclose()


@router.get("/pdf-proxy")
async def proxy_external_pdf(url: str, download: bool = False, filename: str = "report.pdf"):
    """安全白名单 PDF 代理（仅允许巨潮资讯与东方财富官方域名），支持浏览器在线预览与直接下载。"""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in _ALLOWED_PDF_HOSTS:
        raise HTTPException(400, "仅支持代理巨潮资讯与东方财富官方 PDF 链接")

    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
        resp = await client.get(url, headers={"User-Agent": "Mozilla/5.0"})
        if resp.status_code != 200:
            raise HTTPException(502, f"获取远端 PDF 失败（HTTP {resp.status_code}）")
        content = resp.content

    safe_name = re.sub(r"[^\w\u4e00-\u9fff.\-]+", "_", filename or "report.pdf")
    if not safe_name.lower().endswith(".pdf"):
        safe_name += ".pdf"
    disposition = f"attachment; filename*=UTF-8''{safe_name}" if download else "inline"
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": disposition, "Cache-Control": "private, max-age=3600"},
    )


# ---------------------------------------------------------------- 实时市场发现榜单（新浪全 A 股实时排行）

_DISCOVER_BOARDS = {
    "amount": ("amount", 0),        # 成交额榜
    "mktcap": ("mktcap", 0),        # 大盘龙头（总市值）
    "gainers": ("changepercent", 0),# 今日涨幅榜
    "losers": ("changepercent", 1), # 今日跌幅榜
    "turnover": ("turnoverratio", 0),# 活跃换手榜
}


def _sina_to_code(sym: str) -> str:
    sym = (sym or "").strip().lower()
    if sym.startswith(("sh", "sz", "bj")) and len(sym) >= 8:
        return f"{sym[2:].upper()}.{sym[:2].upper()}"
    return sym.upper()


def _fetch_discover_sync(board: str, page: int, limit: int) -> list[dict]:
    sort_field, asc = _DISCOVER_BOARDS.get(board, ("amount", 0))
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Referer": "https://vip.stock.finance.sina.com.cn/",
    }
    r = httpx.get(
        "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData",
        params={
            "page": page,
            "num": limit,
            "sort": sort_field,
            "asc": asc,
            "node": "hs_a",
            "symbol": "",
            "_s_r_a": "sort",
        },
        headers=headers,
        timeout=8.0,
    )
    r.raise_for_status()
    rows = r.json() or []
    out: list[dict] = []
    for it in rows:
        code = _sina_to_code(it.get("symbol", ""))
        name = str(it.get("name") or code).strip()
        if not code:
            continue
        def _num(v):
            try:
                return float(v)
            except (TypeError, ValueError):
                return None

        out.append(
            {
                "code": code,
                "name": name,
                "market": "CN",
                "price": _num(it.get("trade")),
                "pct": _num(it.get("changepercent")),
                "amount": _num(it.get("amount")),
                "turnover": _num(it.get("turnoverratio")),
                "pe": _num(it.get("per")),
                "mktcap": _num(it.get("mktcap")),
            }
        )
    return out


@router.get("/discover")
async def discover_stocks(
    board: str = Query("amount"),
    page: int = Query(1, ge=1, le=20),
    limit: int = Query(15, ge=5, le=30),
):
    """全市场实时榜单（直连拉取，不走 Redis 缓存），帮助新手在添加自选股弹窗内直接逛市场。"""
    if board not in _DISCOVER_BOARDS:
        board = "amount"
    try:
        return await asyncio.to_thread(_fetch_discover_sync, board, page, limit)
    except Exception as exc:  # noqa: BLE001
        logger.warning("market_discover_failed", board=board, error=str(exc))
        return []
