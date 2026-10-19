"""轻量单用户访问鉴权：基于标准库 HMAC-SHA256 签名 Token（无需额外依赖）。

当 `.env` 中 `APP_ACCESS_PASSWORD` 非空时启用鉴权，保护公网部署的投研数据与大模型调用额度；
留空时保持免登录（本地开发无感知）。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.core.config import settings

router = APIRouter(prefix="/auth", tags=["auth"])

_TOKEN_TTL_SECONDS = 30 * 24 * 3600  # 30 天


def is_auth_enabled() -> bool:
    return bool((settings.app_access_password or "").strip())


def _sign(payload_b64: str) -> str:
    secret = (settings.app_auth_secret + ":" + settings.app_access_password).encode("utf-8")
    return hmac.new(secret, payload_b64.encode("utf-8"), hashlib.sha256).hexdigest()


def create_access_token() -> str:
    payload = {"sub": "owner", "exp": int(time.time()) + _TOKEN_TTL_SECONDS}
    payload_b64 = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")
    return f"{payload_b64}.{_sign(payload_b64)}"


def verify_access_token(token: str | None) -> bool:
    if not is_auth_enabled():
        return True
    if not token or "." not in token:
        return False
    payload_b64, sig = token.split(".", 1)
    expected = _sign(payload_b64)
    if not hmac.compare_digest(sig, expected):
        return False
    try:
        payload = json.loads(base64.urlsafe_b64decode(payload_b64.encode("ascii")).decode("utf-8"))
        return int(payload.get("exp", 0)) > int(time.time())
    except Exception:  # noqa: BLE001
        return False


class LoginRequest(BaseModel):
    password: str


@router.get("/status")
async def auth_status():
    return {"auth_enabled": is_auth_enabled()}


def _client_ip(request: Request) -> str:
    # nginx 反代时取 X-Real-IP，直连时取 socket 地址
    return (request.headers.get("X-Real-IP") or (request.client.host if request.client else "unknown")).strip()


@router.post("/login")
async def login(payload: LoginRequest, request: Request):
    from app.core.redis import RateLimiter, RateLimitExceeded

    # 每个 IP 每分钟最多 5 次、每小时最多 20 次登录尝试，防暴力破解
    ip = _client_ip(request)
    try:
        await RateLimiter(f"login:{ip}:1m", max_calls=5, window_seconds=60).acquire()
        await RateLimiter(f"login:{ip}:1h", max_calls=20, window_seconds=3600).acquire()
    except RateLimitExceeded:
        raise HTTPException(429, "登录尝试过于频繁，请稍后再试")
    if not is_auth_enabled():
        return {"token": "local-open", "auth_enabled": False}
    if not hmac.compare_digest(payload.password, settings.app_access_password):
        raise HTTPException(401, "访问密码错误")
    return {"token": create_access_token(), "auth_enabled": True}
