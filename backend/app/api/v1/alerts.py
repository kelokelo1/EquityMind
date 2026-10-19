"""告警规则与通知路由：创建、查询、开关切换、删除、手动触发检查与已读标记。"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.ops import AlertNotification, AlertRule
from app.models.watchlist import Stock
from app.services.market_data.provider import infer_market

router = APIRouter(prefix="/alerts", tags=["alerts"])


class AlertRuleCreate(BaseModel):
    stock_code: str
    rule_type: str
    threshold_json: dict | None = None
    channel: str = "in_app"
    webhook_url: str | None = None


class AlertRuleToggle(BaseModel):
    is_enabled: bool


@router.post("/rules")
async def create_rule(payload: AlertRuleCreate, db: AsyncSession = Depends(get_db)):
    code = payload.stock_code.strip().upper()
    stock = (await db.execute(select(Stock).where(Stock.code == code))).scalar_one_or_none()
    if stock is None:
        db.add(Stock(code=code, name=code, market=infer_market(code)))
        await db.flush()

    rule = AlertRule(
        stock_code=code,
        rule_type=payload.rule_type,
        threshold_json=payload.threshold_json,
        channel=payload.channel,
        webhook_url=payload.webhook_url,
    )
    if payload.rule_type == "metric_check":
        from app.services.alerts.engine import TRACK_METRICS, evaluate_metric_check

        cfg = dict(payload.threshold_json or {})
        if cfg.get("metric") not in TRACK_METRICS or cfg.get("value") is None:
            raise HTTPException(400, "跟踪指标或目标值无效")
        res = await evaluate_metric_check(db, code, cfg)
        cfg["last_state"] = res["passed"]
        rule.threshold_json = cfg
    db.add(rule)
    await db.commit()
    await db.refresh(rule)
    return {
        "id": str(rule.id),
        "stock_code": rule.stock_code,
        "rule_type": rule.rule_type,
        "threshold_json": rule.threshold_json,
        "is_enabled": rule.is_enabled,
        "channel": rule.channel,
        "webhook_url": rule.webhook_url,
    }


@router.get("/rules")
async def list_rules(stock_code: str | None = None, db: AsyncSession = Depends(get_db)):
    stmt = select(AlertRule)
    if stock_code:
        stmt = stmt.where(AlertRule.stock_code == stock_code.upper())
    rows = (await db.execute(stmt)).scalars().all()
    return [
        {
            "id": str(r.id),
            "stock_code": r.stock_code,
            "rule_type": r.rule_type,
            "threshold_json": r.threshold_json,
            "is_enabled": r.is_enabled,
            "channel": r.channel,
            "webhook_url": r.webhook_url,
        }
        for r in rows
    ]


@router.patch("/rules/{rule_id}")
async def toggle_rule(rule_id: uuid.UUID, payload: AlertRuleToggle, db: AsyncSession = Depends(get_db)):
    rule = (await db.execute(select(AlertRule).where(AlertRule.id == rule_id))).scalar_one_or_none()
    if rule is None:
        raise HTTPException(404, "规则不存在")
    rule.is_enabled = payload.is_enabled
    await db.commit()
    return {"id": str(rule.id), "is_enabled": rule.is_enabled}


@router.delete("/rules/{rule_id}")
async def delete_rule(rule_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    rule = (await db.execute(select(AlertRule).where(AlertRule.id == rule_id))).scalar_one_or_none()
    if rule is None:
        raise HTTPException(404, "规则不存在")
    await db.delete(rule)
    await db.commit()
    return {"ok": True}


@router.post("/check")
async def run_check_now(stock_code: str | None = None, db: AsyncSession = Depends(get_db)):
    """立即执行一次告警规则检查（可只查一只股票）。"""
    from app.services.alerts.engine import run_all_alert_checks

    triggered = await run_all_alert_checks(db, stock_code.upper() if stock_code else None)
    return {"triggered_count": triggered}


@router.get("/track-metrics")
async def list_track_metrics():
    """跟踪指标可选项。"""
    from app.services.alerts.engine import TRACK_METRICS

    return [{"key": k, "label": v[0], "is_pct": v[2]} for k, v in TRACK_METRICS.items()]


@router.get("/tracking")
async def list_tracking(stock_code: str, db: AsyncSession = Depends(get_db)):
    """个股页的跟踪指标：每条附上当前值与是否达标。"""
    from app.services.alerts.engine import evaluate_metric_check

    code = stock_code.upper()
    rows = (
        await db.execute(select(AlertRule).where(AlertRule.stock_code == code, AlertRule.rule_type == "metric_check"))
    ).scalars().all()
    out = []
    for r in rows:
        cfg = r.threshold_json or {}
        res = await evaluate_metric_check(db, code, cfg)
        out.append(
            {
                "id": str(r.id),
                "metric": cfg.get("metric"),
                "op": cfg.get("op", ">="),
                "value": cfg.get("value"),
                "note": cfg.get("note") or "",
                "is_enabled": r.is_enabled,
                "current": res,
            }
        )
    return out


@router.get("/notifications")
async def list_notifications(unread_only: bool = False, stock_code: str | None = None, db: AsyncSession = Depends(get_db)):
    stmt = select(AlertNotification).order_by(AlertNotification.created_at.desc())
    if stock_code:
        stmt = stmt.where(AlertNotification.stock_code == stock_code.upper())
    if unread_only:
        stmt = stmt.where(AlertNotification.is_read.is_(False))
    rows = (await db.execute(stmt.limit(100))).scalars().all()
    return [
        {
            "id": str(r.id),
            "stock_code": r.stock_code,
            "title": r.title,
            "summary_markdown": r.summary_markdown,
            "is_read": r.is_read,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.post("/notifications/{notification_id}/read")
async def mark_read(notification_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    notification = (await db.execute(select(AlertNotification).where(AlertNotification.id == notification_id))).scalar_one_or_none()
    if notification is None:
        raise HTTPException(404, "通知不存在")
    notification.is_read = True
    await db.commit()
    return {"ok": True}


class EmailConfigPayload(BaseModel):
    enabled: bool = False
    smtp_host: str = ""
    smtp_port: int = 465
    use_ssl: bool = True
    smtp_user: str = ""
    smtp_password: str = ""
    to_email: str = ""


@router.get("/email-config")
async def get_email_config():
    from app.services.alerts.engine import load_email_config

    cfg = await load_email_config()
    return {**cfg, "smtp_password": "******" if cfg.get("smtp_password") else ""}


@router.post("/email-config")
async def update_email_config(payload: EmailConfigPayload):
    from app.services.alerts.engine import save_email_config

    saved = await save_email_config(payload.model_dump())
    return {**saved, "smtp_password": "******" if saved.get("smtp_password") else ""}


@router.post("/email-test")
async def test_email_config():
    from app.services.alerts.engine import send_alert_email

    ok, err = await send_alert_email(
        "【EquityMind】邮件告警配置测试",
        "这是一封来自 EquityMind 个人投研工作台的测试邮件。收到此邮件说明您的 SMTP 告警推送已配置成功。",
        force=True,
    )
    if not ok:
        raise HTTPException(400, f"测试邮件发送失败：{err}")
    return {"ok": True}


@router.post("/daily-digest/send")
async def send_daily_digest_now(db: AsyncSession = Depends(get_db)):
    """立即生成并发送一次收盘日报（写入右上角站内通知，若已开启邮件推送则同步发邮件）。"""
    from app.services.alerts.digest import build_and_send_daily_digest

    return await build_and_send_daily_digest(db, force=True)
