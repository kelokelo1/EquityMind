"""收盘日报服务：按设置开关组装「模拟盘今日盈亏 + 自选股涨跌排行 + 今日告警汇总」，写入站内通知并按配置发邮件。"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.paper import _build_summary
from app.api.v1.quotes import _code_to_sina, _quotes
from app.api.v1.settings import _load as load_user_settings
from app.models.ops import AlertNotification, AlertRule
from app.models.watchlist import Stock, WatchlistItem
from app.services.alerts.engine import send_alert_email

_TZ = ZoneInfo("Asia/Shanghai")


async def _section_paper_pnl(db: AsyncSession) -> str:
    summary = await _build_summary(db)
    positions = summary.get("positions") or []
    today_pnl = 0.0
    if positions:
        sina_map = {p["stock_code"]: _code_to_sina(p["stock_code"]) for p in positions}
        syms = [s for s in sina_map.values() if s]
        if syms:
            q_list = await _quotes(syms)
            by_sym = {q["symbol"]: q for q in q_list}
            for p in positions:
                q = by_sym.get(sina_map.get(p["stock_code"], ""))
                if q and q.get("chg") is not None:
                    today_pnl += float(q["chg"]) * int(p["quantity"])

    sign = lambda v: f"+{v:,.2f}" if v > 0 else f"{v:,.2f}"
    lines = [
        "【模拟盘今日盈亏】",
        f"- 今日持仓盈亏：{sign(today_pnl)} 元",
        f"- 总资产：¥{summary['total_equity']:,.2f}（可用现金 ¥{summary['cash']:,.2f}，持仓市值 ¥{summary['market_value']:,.2f}）",
        f"- 累计总盈亏：{sign(summary['total_pnl'])} 元（{sign(summary['total_pnl_pct'])}%）｜浮盈 {sign(summary['unrealized_pnl'])} ｜已实现 {sign(summary['realized_pnl'])}",
    ]
    if positions:
        top_pos = "；".join(
            f"{p['stock_name']} {p['quantity']}股({sign(p['unrealized_pnl_pct'])}%)" for p in positions[:5]
        )
        lines.append(f"- 当前持仓：{top_pos}")
    else:
        lines.append("- 当前空仓")
    return "\n".join(lines)


async def _section_watchlist_rank(db: AsyncSession) -> str:
    rows = (
        await db.execute(
            select(Stock.code, Stock.name)
            .join(WatchlistItem, WatchlistItem.stock_code == Stock.code)
        )
    ).all()
    seen = {}
    for code, name in rows:
        if code not in seen:
            seen[code] = name or code
    if not seen:
        return "【自选股今日涨跌排行】\n- 暂无自选股"

    sina_map = {code: _code_to_sina(code) for code in seen}
    syms = [s for s in sina_map.values() if s]
    q_list = await _quotes(syms) if syms else []
    by_sym = {q["symbol"]: q for q in q_list}

    ranked = []
    for code, name in seen.items():
        q = by_sym.get(sina_map.get(code, ""))
        if q and q.get("price") is not None and q.get("pct") is not None:
            ranked.append((float(q["pct"]), float(q["price"]), q.get("name") or name, code))

    if not ranked:
        return "【自选股今日涨跌排行】\n- 暂未获取到今日实时行情"

    ranked.sort(key=lambda x: x[0], reverse=True)
    lines = ["【自选股今日涨跌排行】"]
    for idx, (pct, price, name, code) in enumerate(ranked, 1):
        p_str = f"+{pct:.2f}%" if pct > 0 else f"{pct:.2f}%"
        lines.append(f"{idx}. {name} ({code})：{price:.2f} ({p_str})")
    return "\n".join(lines)


async def _section_alerts_today(db: AsyncSession) -> str:
    now_cn = datetime.now(_TZ)
    start_cn = now_cn.replace(hour=0, minute=0, second=0, microsecond=0)
    # 排除日报自身，只汇总当天触发的价格/估值/财报等告警
    digest_rule_ids = (
        await db.execute(select(AlertRule.id).where(AlertRule.rule_type == "daily_digest"))
    ).scalars().all()

    stmt = (
        select(AlertNotification)
        .where(AlertNotification.created_at >= start_cn)
        .order_by(AlertNotification.created_at.desc())
        .limit(20)
    )
    if digest_rule_ids:
        stmt = stmt.where(AlertNotification.rule_id.notin_(digest_rule_ids))

    notifs = (await db.execute(stmt)).scalars().all()
    if not notifs:
        return "【今日触发告警汇总】\n- 今日无价格 / 估值 / 财报告警触发"

    lines = [f"【今日触发告警汇总（共 {len(notifs)} 条）】"]
    for n in notifs:
        brief = (n.summary_markdown or "").splitlines()[0][:80]
        lines.append(f"- {n.title}" + (f"：{brief}" if brief else ""))
    return "\n".join(lines)


async def build_and_send_daily_digest(db: AsyncSession, force: bool = False) -> dict:
    cfg = await load_user_settings()
    if not force and not cfg.get("dailyDigestEnabled", True):
        return {"sent": False, "reason": "收盘日报开关已关闭"}

    sections: list[str] = []
    if cfg.get("digestPaperPnl", True):
        sections.append(await _section_paper_pnl(db))
    if cfg.get("digestWatchlistRank", True):
        sections.append(await _section_watchlist_rank(db))
    if cfg.get("digestAlertsSummary", True):
        sections.append(await _section_alerts_today(db))

    if not sections:
        return {"sent": False, "reason": "未勾选任何日报内容模块"}

    today_str = datetime.now(_TZ).strftime("%Y-%m-%d")
    title = f"【收盘日报】{today_str} 模拟盘与自选股复盘"
    body = "\n\n".join(sections)

    # 写入站内通知（右上角铃铛 + 告警中心）
    rule = (
        await db.execute(select(AlertRule).where(AlertRule.rule_type == "daily_digest").limit(1))
    ).scalar_one_or_none()
    if rule is None:
        if await db.get(Stock, "MARKET") is None:
            db.add(Stock(code="MARKET", name="收盘日报", market="CN"))
            await db.flush()
        rule = AlertRule(
            stock_code="MARKET",
            rule_type="daily_digest",
            threshold_json={"auto": True},
            channel="in_app",
            is_enabled=True,
        )
        db.add(rule)
        await db.flush()

    db.add(
        AlertNotification(
            rule_id=rule.id,
            stock_code="MARKET",
            title=title,
            summary_markdown=body,
        )
    )
    rule.last_triggered_at = datetime.utcnow()
    await db.commit()

    email_ok, email_msg = await send_alert_email(title, body, force=False)
    return {"sent": True, "title": title, "body": body, "email_sent": email_ok, "email_msg": email_msg}
