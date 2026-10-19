"""用户偏好设置 API：持久化保存在服务端 Redis（AOF 持久化），多设备自动同步。"""
from __future__ import annotations

import json
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from app.core.redis import get_redis

router = APIRouter(prefix="/settings", tags=["settings"])

_SETTINGS_KEY = "app:user_settings:v1"

DEFAULT_SETTINGS = {
    "readerMode": "scroll",
    "pdfFit": "auto",
    "chatPanelDefault": "open",
    "docLibraryDefault": "auto",
    "chatFontSize": "md",
    "showRedFlags": True,
    "dailyDigestEnabled": True,
    "digestPaperPnl": True,
    "digestWatchlistRank": True,
    "digestAlertsSummary": True,
    "paperBenchmark": "sh000300",
}


class UserSettingsPatch(BaseModel):
    readerMode: Literal["scroll", "swipe"] | None = None
    pdfFit: Literal["auto", "width", "page"] | None = None
    chatPanelDefault: Literal["open", "closed"] | None = None
    docLibraryDefault: Literal["auto", "open", "closed"] | None = None
    chatFontSize: Literal["sm", "md", "lg"] | None = None
    showRedFlags: bool | None = None
    dailyDigestEnabled: bool | None = None
    digestPaperPnl: bool | None = None
    digestWatchlistRank: bool | None = None
    digestAlertsSummary: bool | None = None
    paperBenchmark: str | None = None


async def _load() -> dict:
    client = get_redis()
    try:
        raw = await client.get(_SETTINGS_KEY)
        if raw:
            return {**DEFAULT_SETTINGS, **json.loads(raw)}
    except Exception:  # noqa: BLE001
        pass
    finally:
        await client.aclose()
    return dict(DEFAULT_SETTINGS)


async def _save(data: dict) -> dict:
    merged = {**DEFAULT_SETTINGS, **data}
    client = get_redis()
    try:
        await client.set(_SETTINGS_KEY, json.dumps(merged, ensure_ascii=False))
    finally:
        await client.aclose()
    return merged


@router.get("")
@router.get("/")
async def get_settings():
    return await _load()


@router.put("")
@router.put("/")
async def update_settings(payload: UserSettingsPatch):
    cur = await _load()
    patch = {k: v for k, v in payload.model_dump().items() if v is not None}
    return await _save({**cur, **patch})


@router.post("/reset")
async def reset_settings():
    return await _save(DEFAULT_SETTINGS)
