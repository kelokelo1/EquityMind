"""告警规则引擎。

规则类型（threshold_json.value 为用户输入的数值）：
  price_below          股价低于 X 元
  pct_move             单日涨跌幅绝对值超过 X%
  pe_ttm_below         PE-TTM 低于 X 倍
  pe_percentile_low    PE 近 5 年分位低于 X%
  red_flag_triggered   财务排雷出现红灯
  new_filing           巨潮出现新的定期报告
  metric_check         跟踪指标（个股页添加）：{metric, op, value, note}，新财报不达标/恢复达标时提醒
兼容旧类型 pe_percentile_below / pb_percentile_below（threshold_json.percentile 为小数）。

条件类规则只在「从不满足变为满足」时提醒一次，状态记在 threshold_json.last_state，避免每次巡检重复刷屏。
"""
from __future__ import annotations

import asyncio
import smtplib
from datetime import datetime
from email.mime.text import MIMEText

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.models.financials import FinancialMetric, ValuationHistory
from app.models.ops import AlertNotification, AlertRule
from app.models.watchlist import Stock
from app.services.quant.bundle import build_financial_bundle
from app.services.quant.red_flags import FlagLevel, run_all_red_flag_checks

logger = get_logger(__name__)

# 跟踪指标：key -> (中文名, 来源表, 是否百分比)
TRACK_METRICS: dict[str, tuple[str, str, bool]] = {
    "roe": ("ROE", "metric", True),
    "gross_margin": ("毛利率", "metric", True),
    "net_margin": ("净利率", "metric", True),
    "revenue_yoy": ("营收同比", "metric", True),
    "net_profit_yoy": ("净利润同比", "metric", True),
    "debt_to_asset": ("资产负债率", "metric", True),
    "ocf_to_net_profit": ("经营现金流/净利润", "metric", False),
    "current_ratio": ("流动比率", "metric", False),
    "rd_ratio": ("研发费用率", "metric", True),
    "pe_ttm": ("PE-TTM", "valuation", False),
    "pb": ("PB", "valuation", False),
    "pe_percentile_5y": ("PE 5年分位", "valuation", True),
    "dividend_yield": ("股息率", "valuation", True),
}
_OPS = {">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, "<": lambda a, b: a < b}


def _f(v):
    return float(v) if v is not None else None


async def _stock_name(db: AsyncSession, code: str) -> str:
    s = (await db.execute(select(Stock).where(Stock.code == code))).scalar_one_or_none()
    return s.name if s and s.name and s.name != code else code


async def evaluate_metric_check(db: AsyncSession, stock_code: str, cfg: dict) -> dict:
    """计算一条跟踪指标的当前值与是否达标。返回 {value, display, passed, as_of, label}。"""
    metric = cfg.get("metric")
    meta = TRACK_METRICS.get(metric)
    if meta is None:
        return {"value": None, "passed": None, "as_of": None, "label": metric, "display": "—"}
    label, source, is_pct = meta
    if source == "metric":
        row = (
            await db.execute(
                select(FinancialMetric).where(FinancialMetric.stock_code == stock_code, getattr(FinancialMetric, metric).is_not(None))
                .order_by(FinancialMetric.report_date.desc()).limit(1)
            )
        ).scalar_one_or_none()
        as_of = f"{row.report_year} {row.report_period}" if row else None
    else:
        row = (
            await db.execute(
                select(ValuationHistory).where(ValuationHistory.stock_code == stock_code, getattr(ValuationHistory, metric).is_not(None))
                .order_by(ValuationHistory.trade_date.desc()).limit(1)
            )
        ).scalar_one_or_none()
        as_of = row.trade_date.isoformat() if row else None
    raw = _f(getattr(row, metric, None)) if row else None
    if raw is None:
        return {"value": None, "passed": None, "as_of": None, "label": label, "display": "—", "is_pct": is_pct}
    shown = raw * 100 if is_pct else raw
    target = _f(cfg.get("value"))
    op = cfg.get("op", ">=")
    passed = _OPS.get(op, _OPS[">="])(shown, target) if target is not None else None
    display = f"{shown:.2f}%" if is_pct else f"{shown:.2f}"
    return {"value": round(shown, 4), "passed": passed, "as_of": as_of, "label": label, "display": display, "is_pct": is_pct}


async def run_all_alert_checks(db: AsyncSession, stock_code: str | None = None) -> int:
    stmt = select(AlertRule).where(AlertRule.is_enabled.is_(True))
    if stock_code:
        stmt = stmt.where(AlertRule.stock_code == stock_code)
    rules = (await db.execute(stmt)).scalars().all()
    quote_cache: dict[str, dict] = {}
    triggered = 0
    for rule in rules:
        try:
            if await _evaluate_rule(db, rule, quote_cache):
                triggered += 1
        except Exception as exc:  # noqa: BLE001 - 单条规则失败不影响其他规则
            logger.warning("alert_rule_failed", rule_id=str(rule.id), rule_type=rule.rule_type, error=str(exc))
    await db.commit()
    return triggered


async def _quote(db: AsyncSession, code: str, cache: dict) -> dict:
    if code not in cache:
        from app.api.v1.market import _get_kline, _summarize

        rows, _ = await _get_kline(code, "daily", db)
        cache[code] = _summarize(code, rows)
    return cache[code]


def _threshold(rule: AlertRule) -> float | None:
    t = rule.threshold_json or {}
    v = t.get("value")
    return float(v) if v is not None else None


async def _transition(db: AsyncSession, rule: AlertRule, hit: bool, title: str, summary: str) -> bool:
    """条件类规则：只在 False/None -> True 时提醒。"""
    cfg = dict(rule.threshold_json or {})
    prev = cfg.get("last_state")
    cfg["last_state"] = bool(hit)
    rule.threshold_json = cfg
    if hit and not prev:
        await _create_notification(db, rule, title, summary)
        return True
    return False


async def _evaluate_rule(db: AsyncSession, rule: AlertRule, quote_cache: dict) -> bool:
    code = rule.stock_code
    rt = rule.rule_type
    name = await _stock_name(db, code)

    if rt == "price_below":
        x = _threshold(rule)
        q = await _quote(db, code, quote_cache)
        if x is None or q.get("price") is None:
            return False
        hit = q["price"] < x
        return await _transition(db, rule, hit, f"{name} 股价跌破 {x:g} 元", f"最新价 {q['price']:.2f} 元（{q.get('date')}），低于你设的 {x:g} 元。")

    if rt == "price_above":
        x = _threshold(rule)
        q = await _quote(db, code, quote_cache)
        if x is None or q.get("price") is None:
            return False
        hit = q["price"] >= x
        return await _transition(db, rule, hit, f"{name} 股价突破 {x:g} 元（止盈触发）", f"最新价 {q['price']:.2f} 元（{q.get('date')}），已达到你设的止盈价 {x:g} 元。")

    if rt == "pct_move":
        x = _threshold(rule)
        q = await _quote(db, code, quote_cache)
        if x is None or q.get("pct") is None:
            return False
        cfg = dict(rule.threshold_json or {})
        if abs(q["pct"]) >= x and cfg.get("last_date") != q.get("date"):
            cfg["last_date"] = q.get("date")
            rule.threshold_json = cfg
            word = "大涨" if q["pct"] > 0 else "大跌"
            await _create_notification(db, rule, f"{name} {word} {q['pct']:+.2f}%", f"{q.get('date')} 收于 {q['price']:.2f} 元，涨跌幅 {q['pct']:+.2f}%，超过你设的 ±{x:g}%。")
            return True
        return False

    if rt == "pe_ttm_below":
        x = _threshold(rule)
        latest = await _latest_valuation(db, code)
        pe = _f(getattr(latest, "pe_ttm", None))
        if x is None or pe is None:
            return False
        return await _transition(db, rule, pe < x, f"{name} PE-TTM 低于 {x:g} 倍", f"最新 PE-TTM {pe:.2f} 倍（{latest.trade_date}），低于你设的 {x:g} 倍。")

    if rt in ("pe_percentile_low", "pe_percentile_below", "pb_percentile_below"):
        col = "pb_percentile_5y" if rt == "pb_percentile_below" else "pe_percentile_5y"
        t = rule.threshold_json or {}
        x = t.get("value")
        x = float(x) / 100 if x is not None else float(t.get("percentile", 0.1))
        latest = await _latest_valuation(db, code)
        v = _f(getattr(latest, col, None))
        if v is None:
            return False
        label = "PB" if col.startswith("pb") else "PE"
        return await _transition(db, rule, v <= x, f"{name} {label} 分位跌到 {v:.0%}", f"{label} 近 5 年分位 {v:.1%}（{latest.trade_date}），低于你设的 {x:.0%}，处于历史偏低区间。")

    if rt == "red_flag_triggered":
        bundle = await build_financial_bundle(db, code)
        reds = [r for r in run_all_red_flag_checks(bundle) if r.level == FlagLevel.RED]
        cfg = dict(rule.threshold_json or {})
        names = sorted(r.rule_name for r in reds)
        prev = cfg.get("last_flags") or []
        cfg["last_flags"] = names
        rule.threshold_json = cfg
        new = [r for r in reds if r.rule_name not in prev]
        if new:
            summary = "\n".join(f"- {r.rule_name}：{r.message}" for r in new)
            await _create_notification(db, rule, f"{name} 新出现 {len(new)} 项财务红灯", summary)
            return True
        return False

    if rt == "new_filing":
        from app.api.v1.market import _fetch_cninfo_filings_sync

        filings = await asyncio.to_thread(_fetch_cninfo_filings_sync, code, 5)
        if not filings:
            return False
        cfg = dict(rule.threshold_json or {})
        seen = cfg.get("last_filing")
        newest = filings[0]
        key = f"{newest['date']}|{newest['title']}"
        cfg["last_filing"] = key
        rule.threshold_json = cfg
        if seen and seen != key:
            await _create_notification(db, rule, f"{name} 发布 {newest['title']}", f"{newest['date']} 发布，可在个股页「官方财报」里一键导入精读。")
            return True
        return False

    if rt == "metric_check":
        cfg = dict(rule.threshold_json or {})
        res = await evaluate_metric_check(db, code, cfg)
        if res["passed"] is None:
            return False
        prev = cfg.get("last_state")
        cfg["last_state"] = res["passed"]
        cfg["last_as_of"] = res["as_of"]
        rule.threshold_json = cfg
        cond = f"{res['label']} {cfg.get('op', '>=')} {cfg.get('value')}{'%' if res.get('is_pct') else ''}"
        note = f"\n\n你的理由：{cfg['note']}" if cfg.get("note") else ""
        if prev is True and res["passed"] is False:
            await _create_notification(db, rule, f"{name} 跟踪指标不达标：{res['label']}", f"{res['as_of']} {res['label']} {res['display']}，不再满足「{cond}」。{note}")
            return True
        if prev is False and res["passed"] is True:
            await _create_notification(db, rule, f"{name} 跟踪指标恢复：{res['label']}", f"{res['as_of']} {res['label']} {res['display']}，重新满足「{cond}」。{note}")
            return True
        return False

    return False


async def _latest_valuation(db: AsyncSession, code: str):
    return (
        await db.execute(select(ValuationHistory).where(ValuationHistory.stock_code == code).order_by(ValuationHistory.trade_date.desc()).limit(1))
    ).scalar_one_or_none()


async def _create_notification(db: AsyncSession, rule: AlertRule, title: str, summary_markdown: str) -> None:
    db.add(AlertNotification(rule_id=rule.id, stock_code=rule.stock_code, title=title, summary_markdown=summary_markdown))
    rule.last_triggered_at = datetime.utcnow()
    await db.flush()
    if rule.channel == "webhook" and rule.webhook_url:
        await _push_webhook(rule.webhook_url, title, summary_markdown)
    await send_alert_email(title, summary_markdown, force=(rule.channel == "email"))


async def _push_webhook(url: str, title: str, content: str) -> None:
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.post(url, json={"msgtype": "text", "text": {"content": f"{title}\n{content}"}})
    except Exception as exc:  # noqa: BLE001
        logger.warning("alert_webhook_push_failed", error=str(exc))


async def _push_email(title: str, content: str) -> None:
    try:
        msg = MIMEText(content, "plain", "utf-8")
        msg["Subject"] = title
        msg["From"] = settings.smtp_user
        msg["To"] = settings.smtp_user
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port) as server:
            server.starttls()
            server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(msg)
    except Exception as exc:  # noqa: BLE001
        logger.warning("alert_email_push_failed", error=str(exc))


_EMAIL_CONFIG_KEY = "alerts:email_config:v1"


async def load_email_config() -> dict:
    import json
    from app.core.redis import get_redis

    default = {
        "enabled": bool(settings.smtp_host and settings.smtp_user),
        "smtp_host": settings.smtp_host or "",
        "smtp_port": int(settings.smtp_port or 465),
        "use_ssl": int(settings.smtp_port or 465) == 465,
        "smtp_user": settings.smtp_user or "",
        "smtp_password": settings.smtp_password or "",
        "to_email": settings.smtp_user or "",
    }
    client = get_redis()
    try:
        raw = await client.get(_EMAIL_CONFIG_KEY)
        if raw:
            saved = json.loads(raw)
            default.update(saved)
    except Exception:  # noqa: BLE001
        pass
    finally:
        await client.aclose()
    return default


async def save_email_config(cfg: dict) -> dict:
    import json
    from app.core.redis import get_redis

    cur = await load_email_config()
    if cfg.get("smtp_password") in (None, "", "******"):
        cfg["smtp_password"] = cur.get("smtp_password", "")
    merged = {**cur, **cfg}
    client = get_redis()
    try:
        await client.set(_EMAIL_CONFIG_KEY, json.dumps(merged, ensure_ascii=False))
    finally:
        await client.aclose()
    return merged


def _send_email_sync(cfg: dict, title: str, content: str) -> None:
    host = (cfg.get("smtp_host") or "").strip()
    port = int(cfg.get("smtp_port") or 465)
    user = (cfg.get("smtp_user") or "").strip()
    pwd = cfg.get("smtp_password") or ""
    to_addr = (cfg.get("to_email") or user).strip()
    if not host or not user or not to_addr:
        raise ValueError("请先完整填写 SMTP 服务器、发件邮箱与收件邮箱")

    msg = MIMEText(content, "plain", "utf-8")
    msg["Subject"] = title
    msg["From"] = user
    msg["To"] = to_addr

    if cfg.get("use_ssl", port == 465):
        with smtplib.SMTP_SSL(host, port, timeout=12) as server:
            if pwd:
                server.login(user, pwd)
            server.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=12) as server:
            server.starttls()
            if pwd:
                server.login(user, pwd)
            server.send_message(msg)


async def send_alert_email(title: str, content: str, force: bool = False) -> tuple[bool, str]:
    cfg = await load_email_config()
    if not force and not cfg.get("enabled"):
        return False, "邮件通知未开启"
    try:
        await asyncio.to_thread(_send_email_sync, cfg, title, content)
        return True, "ok"
    except Exception as exc:  # noqa: BLE001
        logger.warning("alert_email_push_failed", error=str(exc))
        return False, str(exc)
