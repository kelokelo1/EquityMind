"""模拟盘 API：初始资金配置、重置、买卖下单、持仓与盈亏统计、K 线买卖点。"""
from __future__ import annotations

import asyncio
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.market import _get_kline
from app.api.v1.quotes import _code_to_sina, _quotes
from app.core.database import get_db
from app.models.paper import PaperAccount, PaperTrade

router = APIRouter(prefix="/paper", tags=["paper"])

DEFAULT_INITIAL_CAPITAL = 100000.0
# ponytail: global lock for single-user paper account; use SELECT ... FOR UPDATE per user if multi-tenant
_TRADE_LOCK = asyncio.Lock()


class PaperConfigRequest(BaseModel):
    initial_capital: float = Field(..., gt=0, le=1_000_000_000)


class PaperResetRequest(BaseModel):
    initial_capital: float | None = Field(default=None, gt=0, le=1_000_000_000)


class PaperTradeRequest(BaseModel):
    stock_code: str = Field(..., min_length=2, max_length=20)
    stock_name: str = ""
    side: Literal["buy", "sell"]
    quantity: int = Field(..., gt=0, le=100_000_000)
    price: float | None = Field(default=None, gt=0)
    trade_date: str | None = None
    note: str | None = None


def compute_portfolio(
    initial_capital: float,
    trades: list[dict[str, Any]],
    live_prices: dict[str, float],
) -> dict[str, Any]:
    """按成交记录回放计算现金、持仓、已实现/浮动盈亏与总收益率。"""
    cash = float(initial_capital)
    realized_pnl = 0.0
    pos_map: dict[str, dict[str, Any]] = {}
    enriched_trades: list[dict[str, Any]] = []

    ordered = sorted(trades, key=lambda t: (t["trade_date"], t.get("created_at") or "", str(t["id"])))
    for t in ordered:
        code = t["stock_code"]
        side = t["side"]
        price = float(t["price"])
        qty = int(t["quantity"])
        amount = round(price * qty, 2)
        trade_pnl: float | None = None

        if side == "buy":
            cash -= amount
            p = pos_map.get(code)
            if p is None:
                pos_map[code] = {
                    "stock_code": code,
                    "stock_name": t.get("stock_name") or code,
                    "quantity": qty,
                    "total_cost": amount,
                    "avg_cost": price,
                }
            else:
                p["quantity"] += qty
                p["total_cost"] += amount
                p["avg_cost"] = p["total_cost"] / p["quantity"]
                if t.get("stock_name"):
                    p["stock_name"] = t["stock_name"]
        else:
            cash += amount
            p = pos_map.get(code)
            avg_cost = p["avg_cost"] if p else price
            trade_pnl = round((price - avg_cost) * qty, 2)
            realized_pnl += trade_pnl
            if p is not None:
                p["quantity"] -= qty
                if p["quantity"] <= 0:
                    del pos_map[code]
                else:
                    p["total_cost"] = p["avg_cost"] * p["quantity"]

        enriched_trades.append({**t, "amount": amount, "realized_pnl": trade_pnl})

    positions: list[dict[str, Any]] = []
    market_value = 0.0
    unrealized_pnl = 0.0
    for code, p in pos_map.items():
        cur_price = float(live_prices.get(code) or p["avg_cost"])
        mv = cur_price * p["quantity"]
        upnl = (cur_price - p["avg_cost"]) * p["quantity"]
        upnl_pct = ((cur_price - p["avg_cost"]) / p["avg_cost"] * 100.0) if p["avg_cost"] > 0 else 0.0
        market_value += mv
        unrealized_pnl += upnl
        positions.append(
            {
                "stock_code": code,
                "stock_name": p["stock_name"],
                "quantity": p["quantity"],
                "avg_cost": round(p["avg_cost"], 4),
                "current_price": round(cur_price, 4),
                "market_value": round(mv, 2),
                "unrealized_pnl": round(upnl, 2),
                "unrealized_pnl_pct": round(upnl_pct, 2),
            }
        )

    positions.sort(key=lambda x: x["market_value"], reverse=True)
    total_equity = cash + market_value
    total_pnl = total_equity - initial_capital
    total_pnl_pct = (total_pnl / initial_capital * 100.0) if initial_capital > 0 else 0.0

    return {
        "initial_capital": round(initial_capital, 2),
        "cash": round(cash, 2),
        "market_value": round(market_value, 2),
        "total_equity": round(total_equity, 2),
        "total_pnl": round(total_pnl, 2),
        "total_pnl_pct": round(total_pnl_pct, 2),
        "realized_pnl": round(realized_pnl, 2),
        "unrealized_pnl": round(unrealized_pnl, 2),
        "trade_count": len(enriched_trades),
        "positions": positions,
        "trades": list(reversed(enriched_trades)),
    }


async def _get_or_create_account(db: AsyncSession) -> PaperAccount:
    acc = await db.get(PaperAccount, 1)
    if acc is None:
        acc = PaperAccount(id=1, initial_capital=DEFAULT_INITIAL_CAPITAL)
        db.add(acc)
        await db.commit()
        await db.refresh(acc)
    return acc


def _trade_to_dict(t: PaperTrade) -> dict[str, Any]:
    return {
        "id": str(t.id),
        "stock_code": t.stock_code,
        "stock_name": t.stock_name or t.stock_code,
        "side": t.side,
        "price": float(t.price),
        "quantity": int(t.quantity),
        "amount": float(t.amount),
        "trade_date": t.trade_date,
        "note": t.note,
        "created_at": t.created_at.isoformat() if t.created_at else "",
    }


async def _fetch_live_prices(codes: list[str], db: AsyncSession) -> tuple[dict[str, float], dict[str, str]]:
    prices: dict[str, float] = {}
    names: dict[str, str] = {}
    unique_codes = list(dict.fromkeys(codes))
    if not unique_codes:
        return prices, names

    sina_map = {code: _code_to_sina(code) for code in unique_codes}
    sina_syms = [s for s in sina_map.values() if s]
    if sina_syms:
        try:
            q_list = await _quotes(sina_syms)
            by_sym = {q["symbol"]: q for q in q_list}
            for code, sym in sina_map.items():
                q = by_sym.get(sym)
                if q and q.get("price") is not None and float(q["price"]) > 0:
                    prices[code] = float(q["price"])
                if q and q.get("name"):
                    names[code] = str(q["name"])
        except Exception:  # noqa: BLE001
            pass

    for code in unique_codes:
        if code not in prices:
            try:
                rows, _ = await _get_kline(code, "daily", db)
                if rows and rows[-1].get("close"):
                    prices[code] = float(rows[-1]["close"])
            except Exception:  # noqa: BLE001
                pass
    return prices, names


async def _build_summary(db: AsyncSession) -> dict[str, Any]:
    acc = await _get_or_create_account(db)
    rows = (
        await db.execute(select(PaperTrade).order_by(PaperTrade.trade_date, PaperTrade.created_at))
    ).scalars().all()
    trades = [_trade_to_dict(r) for r in rows]
    held_codes = list({t["stock_code"] for t in trades})
    live_prices, _ = await _fetch_live_prices(held_codes, db)
    summary = compute_portfolio(acc.initial_capital, trades, live_prices)
    pos_codes = [p["stock_code"] for p in summary["positions"]]
    if pos_codes:
        from app.models.ops import AlertRule

        rules = (
            await db.execute(
                select(AlertRule).where(
                    AlertRule.stock_code.in_(pos_codes),
                    AlertRule.rule_type.in_(["price_above", "price_below"]),
                    AlertRule.is_enabled.is_(True),
                )
            )
        ).scalars().all()
        tp_map: dict[str, float] = {}
        sl_map: dict[str, float] = {}
        for r in rules:
            val = (r.threshold_json or {}).get("value")
            if val is None:
                continue
            if r.rule_type == "price_above":
                tp_map[r.stock_code] = float(val)
            elif r.rule_type == "price_below":
                sl_map[r.stock_code] = float(val)
        for pos in summary["positions"]:
            pos["take_profit_price"] = tp_map.get(pos["stock_code"])
            pos["stop_loss_price"] = sl_map.get(pos["stock_code"])
    return summary


@router.get("/summary")
async def get_summary(db: AsyncSession = Depends(get_db)):
    return await _build_summary(db)


@router.get("/trades")
async def list_trades(stock_code: str | None = None, db: AsyncSession = Depends(get_db)):
    stmt = select(PaperTrade).order_by(PaperTrade.trade_date, PaperTrade.created_at)
    if stock_code:
        stmt = stmt.where(PaperTrade.stock_code == stock_code.strip().upper())
    rows = (await db.execute(stmt)).scalars().all()
    return [_trade_to_dict(r) for r in rows]


@router.get("/quote")
async def get_single_quote(stock_code: str, db: AsyncSession = Depends(get_db)):
    code = stock_code.strip().upper()
    prices, names = await _fetch_live_prices([code], db)
    return {"stock_code": code, "stock_name": names.get(code, code), "price": prices.get(code)}


@router.post("/config")
async def update_config(payload: PaperConfigRequest, db: AsyncSession = Depends(get_db)):
    async with _TRADE_LOCK:
        acc = await _get_or_create_account(db)
        rows = (
            await db.execute(select(PaperTrade).order_by(PaperTrade.trade_date, PaperTrade.created_at))
        ).scalars().all()
        trades = [_trade_to_dict(r) for r in rows]
        preview = compute_portfolio(payload.initial_capital, trades, {})
        if preview["cash"] < -0.01:
            raise HTTPException(
                400,
                f"当前已有持仓占用资金，初始资金不能低于 {round(payload.initial_capital - preview['cash'], 2)} 元（或直接重置模拟盘）",
            )
        acc.initial_capital = float(payload.initial_capital)
        await db.commit()
    return await _build_summary(db)


@router.post("/reset")
async def reset_paper(payload: PaperResetRequest | None = None, db: AsyncSession = Depends(get_db)):
    async with _TRADE_LOCK:
        acc = await _get_or_create_account(db)
        if payload and payload.initial_capital is not None:
            acc.initial_capital = float(payload.initial_capital)
        await db.execute(delete(PaperTrade))
        await db.commit()
    return await _build_summary(db)


@router.post("/trade")
async def place_trade(payload: PaperTradeRequest, db: AsyncSession = Depends(get_db)):
    code = payload.stock_code.strip().upper()
    trade_date = (payload.trade_date or date.today().isoformat()).strip()
    try:
        date.fromisoformat(trade_date)
    except ValueError as exc:
        raise HTTPException(400, "交易日期格式应为 YYYY-MM-DD") from exc

    async with _TRADE_LOCK:
        acc = await _get_or_create_account(db)
        rows = (
            await db.execute(select(PaperTrade).order_by(PaperTrade.trade_date, PaperTrade.created_at))
        ).scalars().all()
        trades = [_trade_to_dict(r) for r in rows]
        live_prices, live_names = await _fetch_live_prices([code], db)

        exec_price = float(payload.price) if payload.price is not None else live_prices.get(code)
        if not exec_price or exec_price <= 0:
            raise HTTPException(400, "未能获取该标的实时价格，请手动输入成交价")

        stock_name = (payload.stock_name or "").strip() or live_names.get(code) or code
        current = compute_portfolio(acc.initial_capital, trades, live_prices)
        amount = round(exec_price * payload.quantity, 2)

        if payload.side == "buy":
            if current["cash"] + 0.01 < amount:
                raise HTTPException(
                    400, f"可用资金不足：需要 ¥{amount:,.2f}，当前可用 ¥{current['cash']:,.2f}"
                )
        else:
            pos = next((p for p in current["positions"] if p["stock_code"] == code), None)
            held = pos["quantity"] if pos else 0
            if held < payload.quantity:
                raise HTTPException(400, f"可卖持仓不足：当前持有 {held} 股，尝试卖出 {payload.quantity} 股")

        trade = PaperTrade(
            stock_code=code,
            stock_name=stock_name,
            side=payload.side,
            price=round(exec_price, 4),
            quantity=payload.quantity,
            amount=amount,
            trade_date=trade_date,
            note=payload.note,
        )
        db.add(trade)
        await db.commit()

    return await _build_summary(db)


class PaperStopAlertRequest(BaseModel):
    stock_code: str = Field(..., min_length=2, max_length=20)
    stock_name: str = ""
    take_profit_price: float | None = Field(default=None, gt=0)
    stop_loss_price: float | None = Field(default=None, gt=0)


@router.post("/stop-alert")
async def set_stop_alert(payload: PaperStopAlertRequest, db: AsyncSession = Depends(get_db)):
    """为模拟盘持仓设置/清除止盈（price_above）和止损（price_below）价格告警。"""
    from app.models.ops import AlertRule
    from app.models.watchlist import Stock
    from app.services.market_data.provider import infer_market

    code = payload.stock_code.strip().upper()
    if await db.get(Stock, code) is None:
        db.add(Stock(code=code, name=(payload.stock_name or code).strip(), market=infer_market(code)))
        await db.flush()

    async def _upsert(rule_type: str, target_price: float | None):
        existing = (
            await db.execute(
                select(AlertRule).where(AlertRule.stock_code == code, AlertRule.rule_type == rule_type)
            )
        ).scalars().all()
        if target_price is None:
            for r in existing:
                await db.delete(r)
            return
        if existing:
            r = existing[0]
            r.threshold_json = {"value": round(float(target_price), 2), "source": "paper", "last_state": False}
            r.is_enabled = True
            for extra in existing[1:]:
                await db.delete(extra)
        else:
            db.add(
                AlertRule(
                    stock_code=code,
                    rule_type=rule_type,
                    threshold_json={"value": round(float(target_price), 2), "source": "paper", "last_state": False},
                    channel="in_app",
                    is_enabled=True,
                )
            )

    await _upsert("price_above", payload.take_profit_price)
    await _upsert("price_below", payload.stop_loss_price)
    await db.commit()
    return await _build_summary(db)


PAPER_BENCHMARKS = [
    {"symbol": "sh000300", "name": "沪深300"},
    {"symbol": "sh000001", "name": "上证指数"},
    {"symbol": "sz399006", "name": "创业板指"},
    {"symbol": "sh000688", "name": "科创50"},
    {"symbol": "sh000905", "name": "中证500"},
]
_BENCH_MAP = {b["symbol"]: b["name"] for b in PAPER_BENCHMARKS}


def _fetch_index_daily_sync(symbol: str) -> list[dict]:
    import akshare as ak
    from app.api.v1.market import _V8_LOCK

    with _V8_LOCK:
        df = ak.index_zh_daily_sina(symbol=symbol)
    if df is None or df.empty:
        return []
    df = df.tail(180)
    return [{"date": str(r["date"])[:10], "close": float(r["close"])} for _, r in df.iterrows()]


async def _get_index_daily(symbol: str) -> list[dict]:
    import json
    from app.core.redis import get_redis

    cache_key = f"paper:bench:{symbol}"
    client = get_redis()
    try:
        cached = await client.get(cache_key)
        if cached:
            return json.loads(cached)
        rows = await asyncio.to_thread(_fetch_index_daily_sync, symbol)
        if rows:
            await client.set(cache_key, json.dumps(rows), ex=600)
        return rows
    except Exception:  # noqa: BLE001
        return []
    finally:
        await client.aclose()


@router.get("/equity-curve")
async def get_equity_curve(
    benchmark: str = "sh000300",
    days: int = 0,
    db: AsyncSession = Depends(get_db),
):
    """计算模拟盘每日累计收益率曲线，并与指定大盘指数（归一化到起点 0%）对比。
    days=0 表示「建仓以来」（从最早成交日起，至少展示 2 个交易日）；days>0 表示近 N 个交易日。
    """
    from datetime import datetime
    from zoneinfo import ZoneInfo

    if benchmark not in _BENCH_MAP:
        benchmark = "sh000300"
    days = max(0, min(days, 180))

    acc = await _get_or_create_account(db)
    trade_rows = (
        await db.execute(select(PaperTrade).order_by(PaperTrade.trade_date, PaperTrade.created_at))
    ).scalars().all()
    trades = [_trade_to_dict(r) for r in trade_rows]

    bench_rows = list(await _get_index_daily(benchmark))
    # 盘中追加今天的实时指数点，确保今天（最新交易日）的收益变化能立即画出来
    today_cn = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d")
    if bench_rows and bench_rows[-1]["date"] < today_cn:
        try:
            live_bench = await _quotes([benchmark])
            if live_bench and live_bench[0].get("price"):
                bench_rows.append({"date": today_cn, "close": float(live_bench[0]["price"])})
        except Exception:  # noqa: BLE001
            pass

    if not bench_rows:
        return {
            "benchmark": benchmark,
            "benchmark_name": _BENCH_MAP[benchmark],
            "benchmarks": PAPER_BENCHMARKS,
            "dates": [],
            "portfolio_pct": [],
            "benchmark_pct": [],
            "excess_pct": 0.0,
        }

    if days == 0 and trades:
        earliest_trade = min(t["trade_date"] for t in trades)
        window = [r for r in bench_rows if r["date"] >= earliest_trade]
        if len(window) < 2:
            window = bench_rows[-min(5, len(bench_rows)):]
    else:
        n = days if days > 0 else 30
        window = bench_rows[-min(n, len(bench_rows)):]

    traded_codes = list({t["stock_code"] for t in trades})
    close_maps: dict[str, dict[str, float]] = {}
    for code in traded_codes:
        try:
            krows, _ = await _get_kline(code, "daily", db)
            close_maps[code] = {r["date"]: float(r["close"]) for r in krows if r.get("close")}
        except Exception:  # noqa: BLE001
            close_maps[code] = {}
    live_prices, _ = await _fetch_live_prices(traded_codes, db)

    dates: list[str] = []
    portfolio_pct: list[float] = []
    benchmark_pct: list[float] = []
    bench_base = window[0]["close"]
    last_known_price: dict[str, float] = {}

    for idx, br in enumerate(window):
        d = br["date"]
        is_last = idx == len(window) - 1
        for code in traded_codes:
            if d in close_maps[code]:
                last_known_price[code] = close_maps[code][d]
            elif is_last and code in live_prices:
                last_known_price[code] = live_prices[code]

        day_trades = [t for t in trades if t["trade_date"] <= d]
        day_prices = dict(last_known_price)
        if is_last:
            day_prices.update(live_prices)
        snap = compute_portfolio(acc.initial_capital, day_trades, day_prices)
        p_pct = round(snap["total_pnl_pct"], 2)
        b_pct = round((br["close"] - bench_base) / bench_base * 100.0, 2) if bench_base > 0 else 0.0
        dates.append(d)
        portfolio_pct.append(p_pct)
        benchmark_pct.append(b_pct)

    excess_pct = round(portfolio_pct[-1] - benchmark_pct[-1], 2) if dates else 0.0
    return {
        "benchmark": benchmark,
        "benchmark_name": _BENCH_MAP[benchmark],
        "benchmarks": PAPER_BENCHMARKS,
        "dates": dates,
        "portfolio_pct": portfolio_pct,
        "benchmark_pct": benchmark_pct,
        "excess_pct": excess_pct,
    }
