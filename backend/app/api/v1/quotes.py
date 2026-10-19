"""行情监控：指数、A 股、港股、美股、期货（连续/具体合约）、ETF 期权、基金、外汇。

数据源统一用新浪 hq.sinajs.cn（一次请求可批量拿多只，免 key，东方财富 push2 限流时也能用）。
看板配置（每个标签下放哪些品种）存在 Redis（开启了 AOF 持久化），单用户够用。
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo
import urllib.parse
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.logging import get_logger
from app.core.redis import get_redis
from app.models.watchlist import WatchlistItem

logger = get_logger(__name__)
router = APIRouter(prefix="/quotes", tags=["quotes"])

_SINA_HEADERS = {
    "Referer": "https://finance.sina.com.cn",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
}
_CONFIG_KEY = "quotes:board:config:v1"

TABS: list[dict[str, str]] = [
    {"key": "index", "label": "指数"},
    {"key": "a", "label": "A股"},
    {"key": "hk", "label": "港股"},
    {"key": "us", "label": "美股"},
    {"key": "futures", "label": "期货"},
    {"key": "options", "label": "期权"},
    {"key": "fund", "label": "基金"},
    {"key": "fx", "label": "外汇"},
]

DEFAULT_CONFIG: dict[str, list[str]] = {
    "index": [
        "sh000001", "sz399001", "sz399006", "sh000300", "sh000688", "sh000905",
        "hkHSI", "hkHSTECH", "gb_$ixic", "gb_$inx", "gb_$dji",
    ],
    "a": [],  # 自选股自动带入，这里只放额外添加的
    "hk": ["hk00700", "hk09988", "hk03690", "hk01810", "hk00941"],
    "us": ["gb_aapl", "gb_nvda", "gb_msft", "gb_tsla", "gb_googl", "gb_amzn", "gb_meta"],
    "futures": [
        "nf_IF0", "nf_IC0", "nf_IM0", "nf_T0",
        "nf_AU0", "nf_AG0", "nf_CU0", "nf_SC0", "nf_RB0", "nf_I0", "nf_M0", "nf_LC0",
        "hf_CL", "hf_GC", "hf_SI", "hf_NQ", "hf_ES",
    ],
    "fund": ["sh510300", "sh510500", "sz159915", "sh588000", "sh513100", "sh518880", "f_000001"],
    "fx": ["fx_susdcny", "fx_susdcnh", "fx_seurcny", "fx_sjpycny", "fx_shkdcny", "DINIW"],
}

_CFFEX_NAMES = {
    "IF": "沪深300股指", "IH": "上证50股指", "IC": "中证500股指", "IM": "中证1000股指",
    "T": "10年国债", "TF": "5年国债", "TS": "2年国债", "TL": "30年国债",
}

OPTION_UNDERLYINGS = [
    {"id": "510050", "label": "50ETF", "symbol": "sh510050"},
    {"id": "510300", "label": "300ETF", "symbol": "sh510300"},
    {"id": "510500", "label": "500ETF", "symbol": "sh510500"},
    {"id": "588000", "label": "科创50", "symbol": "sh588000"},
]


# ---------------------------------------------------------------- 抓取与解析
def _f(v: Any) -> float | None:
    try:
        x = float(v)
        return x
    except (TypeError, ValueError):
        return None


def _fetch_raw_sync(symbols: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for i in range(0, len(symbols), 80):
        chunk = symbols[i : i + 80]
        url = "https://hq.sinajs.cn/list=" + ",".join(urllib.parse.quote(s, safe="$_") for s in chunk)
        r = httpx.get(url, headers=_SINA_HEADERS, timeout=10.0)
        text = r.content.decode("gbk", errors="replace")
        for m in re.finditer(r'var hq_str_(\S+?)="(.*?)";', text, re.S):
            out[m.group(1)] = m.group(2)
    return out


def _mk(symbol: str, name: str, price: float | None, prev: float | None, **extra: Any) -> dict:
    chg = pct = None
    if price is not None and prev:
        chg = price - prev
        pct = chg / prev * 100
    return {"symbol": symbol, "name": name or symbol, "price": price, "prev": prev, "chg": chg, "pct": pct, **extra}


def _parse(symbol: str, raw: str) -> dict | None:
    if not raw:
        return None
    p = raw.split(",")
    try:
        if symbol.startswith(("sh", "sz", "bj")):
            price, prev = _f(p[3]), _f(p[2])
            if not price:  # 未开盘/停牌
                price = prev
            return _mk(symbol, p[0], price, prev, open=_f(p[1]), high=_f(p[4]), low=_f(p[5]),
                       volume=_f(p[8]), amount=_f(p[9]), time=f"{p[30]} {p[31]}" if len(p) > 31 else "")
        if symbol.startswith("hk"):
            price, prev = _f(p[6]), _f(p[3])
            return _mk(symbol, p[1], price or prev, prev, open=_f(p[2]), high=_f(p[4]), low=_f(p[5]),
                       amount=_f(p[11]), time=f"{p[17]} {p[18]}" if len(p) > 18 else "")
        if symbol.startswith("gb_"):
            price, chg = _f(p[1]), _f(p[4]) or 0.0
            prev = price - chg if price is not None else None
            return _mk(symbol, p[0], price, prev, open=_f(p[5]), high=_f(p[6]), low=_f(p[7]),
                       volume=_f(p[10]), market_cap=_f(p[12]), time=p[3])
        if symbol.startswith("nf_"):
            if _f(p[0]) is None:  # 商品期货：首字段是名称
                last, prev = _f(p[8]), _f(p[10])
                return _mk(symbol, p[0], last or prev, prev, open=_f(p[2]), high=_f(p[3]), low=_f(p[4]),
                           open_interest=_f(p[13]), volume=_f(p[14]), time=p[17] if len(p) > 17 else "")
            # 中金所：无名称字段
            code = symbol[3:]
            m = re.match(r"([A-Z]+)(\d*)", code)
            base, month = (m.group(1), m.group(2)) if m else (code, "")
            nm = _CFFEX_NAMES.get(base, base) + ("连续" if month == "0" else month)
            last, prev = _f(p[3]), _f(p[14])
            return _mk(symbol, nm, last or prev, prev, open=_f(p[0]), high=_f(p[1]), low=_f(p[2]),
                       volume=_f(p[4]), amount=_f(p[5]), open_interest=_f(p[6]),
                       time=f"{p[36]} {p[37]}" if len(p) > 37 else "")
        if symbol.startswith("hf_"):
            last, prev = _f(p[0]), _f(p[7])
            return _mk(symbol, p[13] if len(p) > 13 else symbol, last, prev, open=_f(p[8]), high=_f(p[4]),
                       low=_f(p[5]), time=f"{p[12]} {p[6]}" if len(p) > 12 else "")
        if symbol.startswith("f_"):
            nav, prev = _f(p[1]), _f(p[3])
            return _mk(symbol, p[0], nav, prev, acc_nav=_f(p[2]), time=p[4], is_nav=True)
        if symbol.startswith("fx_"):
            last, prev = _f(p[8]), _f(p[3])
            return _mk(symbol, p[9], last, prev, high=_f(p[6]), low=_f(p[7]),
                       time=f"{p[17] if len(p) > 17 else ''} {p[0]}".strip())
        if symbol == "DINIW":
            last, prev = _f(p[1]), _f(p[3])
            return _mk(symbol, p[9] if len(p) > 9 else "美元指数", last, prev, high=_f(p[6]), low=_f(p[7]), time=p[0])
        if symbol.startswith("CON_OP_"):
            last, prev = _f(p[2]), _f(p[44]) if len(p) > 44 else None
            if not last:  # 当天无成交
                last = None
            return _mk(symbol, p[37], last, prev, strike=_f(p[7]), open_interest=_f(p[5]),
                       volume=_f(p[41]), bid=_f(p[1]), ask=_f(p[3]), expiry=p[46] if len(p) > 46 else "",
                       side=p[45] if len(p) > 45 else "")
    except (IndexError, ValueError) as exc:
        logger.warning("quote_parse_failed", symbol=symbol, error=str(exc))
    return None


_SH_TZ = ZoneInfo("Asia/Shanghai")
_MEM_CACHE: dict[str, tuple[float, list[dict]]] = {}
_INFLIGHT: dict[str, asyncio.Future] = {}
_SINA_FAILS = 0
_SINA_COOLDOWN_UNTIL = 0.0


def _to_tencent_sym(symbol: str) -> str:
    if symbol.startswith(("sh", "sz", "bj", "hk")):
        return symbol
    if symbol.startswith("gb_"):
        return "us" + symbol[3:].upper().replace("$", ".")
    return ""


def _fmt_tx_time(t: str) -> str:
    t = (t or "").strip().replace("/", "-")
    if len(t) == 14 and t.isdigit():
        return f"{t[:4]}-{t[4:6]}-{t[6:8]} {t[8:10]}:{t[10:12]}:{t[12:14]}"
    return t


def _fetch_tencent_sync(symbols: list[str]) -> dict[str, dict]:
    sym_map: dict[str, str] = {}
    for s in symbols:
        ts = _to_tencent_sym(s)
        if ts:
            sym_map[ts] = s
    if not sym_map:
        return {}
    url = "https://qt.gtimg.cn/q=" + ",".join(sym_map.keys())
    r = httpx.get(url, timeout=6.0)
    text = r.content.decode("gbk", errors="ignore")
    out: dict[str, dict] = {}
    for m in re.finditer(r'v_([^=]+)="([^"]*)";', text):
        ts, raw = m.group(1), m.group(2)
        orig = sym_map.get(ts)
        if not orig or not raw:
            continue
        p = raw.split("~")
        if len(p) < 38:
            continue
        price, prev = _f(p[3]), _f(p[4])
        if not price:
            price = prev
        if price is None:
            continue
        is_cn = orig.startswith(("sh", "sz", "bj"))
        vol = _f(p[6])
        amt = _f(p[37])
        out[orig] = _mk(
            orig,
            p[1],
            price,
            prev,
            open=_f(p[5]),
            high=_f(p[33]),
            low=_f(p[34]),
            volume=(vol * 100.0 if (is_cn and vol is not None) else vol),
            amount=(amt * 10000.0 if (is_cn and amt is not None) else amt),
            time=_fmt_tx_time(p[30]),
        )
    return out


def _is_market_open(symbols: list[str]) -> bool:
    now = datetime.now(_SH_TZ)
    wd = now.weekday()  # 0=Mon .. 6=Sun
    hhmm = now.hour * 100 + now.minute
    for s in symbols:
        if s.startswith(("sh", "sz", "bj")):
            if wd < 5 and ((915 <= hhmm <= 1135) or (1255 <= hhmm <= 1505)):
                return True
        elif s.startswith("hk"):
            if wd < 5 and ((915 <= hhmm <= 1205) or (1255 <= hhmm <= 1615)):
                return True
        elif s.startswith("gb_"):
            if (wd < 5 and hhmm >= 2000) or (1 <= wd <= 5 and hhmm <= 830):
                return True
        else:
            # 期货/外汇/期权/基金等，按开盘处理（仅 2 秒防抖）
            return True
    return False


async def _fetch_quotes_upstream(symbols: list[str]) -> list[dict]:
    global _SINA_FAILS, _SINA_COOLDOWN_UNTIL
    now = time.monotonic()
    parsed: dict[str, dict] = {}

    # 1) 新浪主源（未处于 60 秒熔断冷却期时优先走新浪）
    if now >= _SINA_COOLDOWN_UNTIL:
        try:
            raw = await asyncio.to_thread(_fetch_raw_sync, symbols)
            for s in symbols:
                q = _parse(s, raw.get(s, ""))
                if q and q.get("price") is not None:
                    parsed[s] = q
            if parsed:
                _SINA_FAILS = 0
            else:
                _SINA_FAILS += 1
        except Exception as exc:  # noqa: BLE001
            _SINA_FAILS += 1
            logger.warning("sina_quotes_failed", fails=_SINA_FAILS, error=str(exc))
        if _SINA_FAILS >= 2:
            _SINA_COOLDOWN_UNTIL = time.monotonic() + 60.0
            logger.warning("sina_quotes_circuit_open", cooldown_sec=60)

    # 2) 腾讯热备（新浪熔断、失败或部分标的缺失时自动补齐）
    missing = [s for s in symbols if s not in parsed and _to_tencent_sym(s)]
    if missing:
        try:
            tx = await asyncio.to_thread(_fetch_tencent_sync, missing)
            parsed.update(tx)
        except Exception as exc:  # noqa: BLE001
            logger.warning("tencent_quotes_failed", error=str(exc))

    # 3) 若新浪原本处于熔断期且腾讯未能覆盖全部（例如期货/外汇），补试一次新浪
    still_missing = [s for s in symbols if s not in parsed]
    if still_missing and now < _SINA_COOLDOWN_UNTIL:
        try:
            raw = await asyncio.to_thread(_fetch_raw_sync, still_missing)
            for s in still_missing:
                q = _parse(s, raw.get(s, ""))
                if q and q.get("price") is not None:
                    parsed[s] = q
        except Exception:  # noqa: BLE001
            pass

    return [
        parsed.get(s) or {"symbol": s, "name": s, "price": None, "pct": None, "chg": None, "empty": True}
        for s in symbols
    ]


async def _quotes(symbols: list[str]) -> list[dict]:
    symbols = [s for s in dict.fromkeys(symbols) if s]
    if not symbols:
        return []

    key = ",".join(symbols)
    now = time.monotonic()
    hit = _MEM_CACHE.get(key)
    if hit and now < hit[0]:
        return [dict(item) for item in hit[1]]

    # 进程内并发合并（Singleflight）：同一时刻多个相同请求复用同一次上游调用
    fut = _INFLIGHT.get(key)
    if fut is not None:
        res = await fut
        return [dict(item) for item in res]

    loop = asyncio.get_running_loop()
    fut = loop.create_future()
    _INFLIGHT[key] = fut
    try:
        res = await _fetch_quotes_upstream(symbols)
        # 仅当至少有一只拿到有效价格时写入进程内短缓存；全失败不缓存，也不返回旧快照
        if any(x.get("price") is not None for x in res):
            ttl = 2.0 if _is_market_open(symbols) else 300.0
            if len(_MEM_CACHE) > 256:
                _MEM_CACHE.clear()
            _MEM_CACHE[key] = (time.monotonic() + ttl, res)
        fut.set_result(res)
        return [dict(item) for item in res]
    except Exception as exc:
        if not fut.done():
            fut.set_exception(exc)
        raise
    finally:
        _INFLIGHT.pop(key, None)


# ---------------------------------------------------------------- 看板配置
async def _load_config() -> dict[str, list[str]]:
    try:
        v = await get_redis().get(_CONFIG_KEY)
        if v:
            cfg = json.loads(v)
            return {k: cfg.get(k, DEFAULT_CONFIG.get(k, [])) for k in DEFAULT_CONFIG}
    except Exception:  # noqa: BLE001
        pass
    return {k: list(v) for k, v in DEFAULT_CONFIG.items()}


async def _save_config(cfg: dict[str, list[str]]) -> None:
    await get_redis().set(_CONFIG_KEY, json.dumps(cfg, ensure_ascii=False))


def _code_to_sina(code: str) -> str:
    code = code.strip().upper()
    if not code:
        return ""
    c, _, sfx = code.partition(".")
    if sfx in ("SH", "SZ", "BJ"):
        return sfx.lower() + c
    if sfx == "HK":
        return "hk" + c.zfill(5)
    if sfx == "US" or (not sfx and code.isascii() and any(ch.isalpha() for ch in code)):
        sym = c if sfx == "US" else code
        return "gb_" + sym.lower().replace(".", "$")
    return ""


async def _watchlist_symbols(db: AsyncSession) -> list[str]:
    codes = (await db.execute(select(WatchlistItem.stock_code))).scalars().all()
    return [s for s in (_code_to_sina(c) for c in dict.fromkeys(codes)) if s]


@router.get("/board")
async def board(tab: str = "index", db: AsyncSession = Depends(get_db)):
    if tab not in DEFAULT_CONFIG:
        raise HTTPException(400, "未知标签")
    cfg = await _load_config()
    custom = cfg.get(tab, [])
    auto: list[str] = await _watchlist_symbols(db) if tab == "a" else []
    items = await _quotes(auto + [s for s in custom if s not in auto])
    for it in items:
        it["from_watchlist"] = it["symbol"] in auto
    return {"tab": tab, "tabs": TABS, "items": items}


class BoardItem(BaseModel):
    tab: str
    symbol: str


@router.post("/board/items")
async def add_item(payload: BoardItem):
    if payload.tab not in DEFAULT_CONFIG:
        raise HTTPException(400, "未知标签")
    cfg = await _load_config()
    lst = cfg.setdefault(payload.tab, [])
    if payload.symbol not in lst:
        lst.append(payload.symbol)
    await _save_config(cfg)
    return {"ok": True}


@router.delete("/board/items")
async def remove_item(tab: str, symbol: str):
    cfg = await _load_config()
    cfg[tab] = [s for s in cfg.get(tab, []) if s != symbol]
    await _save_config(cfg)
    return {"ok": True}


class BoardOrder(BaseModel):
    tab: str
    symbols: list[str]


@router.put("/board/order")
async def reorder(payload: BoardOrder):
    cfg = await _load_config()
    cfg[payload.tab] = payload.symbols
    await _save_config(cfg)
    return {"ok": True}


@router.post("/board/reset")
async def reset(tab: str):
    cfg = await _load_config()
    cfg[tab] = list(DEFAULT_CONFIG.get(tab, []))
    await _save_config(cfg)
    return {"ok": True}


# ---------------------------------------------------------------- 搜索
_TYPE_TAB = {
    "11": "a", "12": "a", "13": "a", "14": "a", "15": "a",
    "31": "hk", "33": "index", "41": "us", "87": "futures", "86": "futures",
    "21": "fund", "22": "fund", "201": "fund", "202": "fund", "203": "fund",
}


def _suggest_sync(q: str) -> list[dict]:
    url = f"https://suggest3.sinajs.cn/suggest/type=&key={urllib.parse.quote(q)}&name=s"
    r = httpx.get(url, headers=_SINA_HEADERS, timeout=8.0)
    text = r.content.decode("gbk", errors="replace")
    m = re.search(r'="(.*)"', text)
    out: list[dict] = []
    if not m:
        return out
    for row in m.group(1).split(";"):
        p = row.split(",")
        if len(p) < 5:
            continue
        typ, code, full, name = p[1], p[2], p[3], p[4]
        tab = _TYPE_TAB.get(typ)
        if not tab:
            continue
        if typ in ("11", "12", "13", "14", "15"):
            sym = full
            if re.match(r"^(sh000|sz399|sh880|bj899)", full):
                tab = "index"
        elif typ == "31":
            sym = "hk" + code
        elif typ == "33":
            sym = "hk" + code.upper()
        elif typ == "41":
            sym = "gb_" + code.lower().replace(".", "$")
            if code.startswith("."):
                tab = "index"
        elif typ == "87":
            sym = "nf_" + code.upper()
        elif typ == "86":
            sym = "hf_" + code.upper()
        elif typ in ("21", "22", "201", "202"):
            if full.startswith(("sh", "sz")):
                sym = full
            else:
                sym = "f_" + code
        elif typ == "203":
            sym = full
        else:
            continue
        out.append({"symbol": sym, "name": name, "code": code, "tab": tab})
    # 去重
    seen, uniq = set(), []
    for x in out:
        if x["symbol"] not in seen:
            seen.add(x["symbol"])
            uniq.append(x)
    return uniq[:12]


@router.get("/search")
async def search(q: str):
    q = q.strip()
    if not q:
        return []
    res: list[dict] = []
    # 具体期货合约，如 RB2605、IF2612、au2606
    m = re.fullmatch(r"([A-Za-z]{1,2})(\d{3,4})", q)
    if m:
        res.append({"symbol": "nf_" + q.upper(), "name": f"{q.upper()} 期货合约", "code": q.upper(), "tab": "futures"})
    try:
        res += await asyncio.to_thread(_suggest_sync, q)
    except Exception as exc:  # noqa: BLE001
        logger.warning("quote_suggest_failed", error=str(exc))
    return res


# ---------------------------------------------------------------- 期权 T 型报价
def _option_months_sync() -> list[str]:
    url = "https://stock.finance.sina.com.cn/futures/api/openapi.php/StockOptionService.getStockName?exchange=null&cate=50ETF"
    r = httpx.get(url, headers=_SINA_HEADERS, timeout=8.0)
    months = r.json()["result"]["data"]["contractMonth"]
    return sorted(dict.fromkeys(months))


@router.get("/options/meta")
async def options_meta():
    try:
        months = await asyncio.to_thread(_option_months_sync)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"期权月份获取失败：{exc}") from exc
    return {"underlyings": OPTION_UNDERLYINGS, "months": months}


@router.get("/options/chain")
async def options_chain(underlying: str = "510050", month: str = ""):
    u = next((x for x in OPTION_UNDERLYINGS if x["id"] == underlying), None)
    if not u:
        raise HTTPException(400, "未知标的")
    if not month:
        month = (await asyncio.to_thread(_option_months_sync))[0]
    yymm = month.replace("-", "")[2:6]
    lists = await asyncio.to_thread(_fetch_raw_sync, [f"OP_UP_{underlying}{yymm}", f"OP_DOWN_{underlying}{yymm}"])
    calls = [s for s in lists.get(f"OP_UP_{underlying}{yymm}", "").split(",") if s]
    puts = [s for s in lists.get(f"OP_DOWN_{underlying}{yymm}", "").split(",") if s]
    quotes = await _quotes([u["symbol"]] + calls + puts)
    under = quotes[0]
    by_strike: dict[float, dict] = {}
    for q in quotes[1:]:
        k = q.get("strike")
        if k is None:
            continue
        name = q.get("name") or ""
        # 调整过的合约（分红后）名称带 A，行权价不是整数档，单独标记
        row = by_strike.setdefault(k, {"strike": k, "call": None, "put": None})
        if "购" in name:
            row["call"] = q
        elif "沽" in name:
            row["put"] = q
    rows = sorted(by_strike.values(), key=lambda r: r["strike"])
    expiry = next((q.get("expiry") for q in quotes[1:] if q.get("expiry")), "")
    return {"underlying": {**u, **under}, "month": month, "expiry": expiry, "rows": rows}
