"""Redis 连接池、分布式锁、缓存装饰器与限流器。

worker.py 里的 ARQ 任务、FastAPI 路由里的热点接口都通过本模块访问 Redis，
确保全部异步任务队列、缓存失效、分布式锁和 LLM/外部 API 限流共用一个连接池。
"""
from __future__ import annotations

import functools
import hashlib
import json
import time
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any, TypeVar

import redis.asyncio as redis

from app.core.config import settings

T = TypeVar("T")

_redis_pool: redis.ConnectionPool | None = None


def get_redis_pool() -> redis.ConnectionPool:
    global _redis_pool
    if _redis_pool is None:
        _redis_pool = redis.ConnectionPool.from_url(settings.redis_url, decode_responses=True)
    return _redis_pool


def get_redis() -> redis.Redis:
    return redis.Redis(connection_pool=get_redis_pool())


class LockAcquireError(RuntimeError):
    """获取分布式锁失败：说明同一标的/同一份 PDF 正在被其他任务处理。"""


_RELEASE_LOCK_LUA = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""

_RENEW_LOCK_LUA = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('expire', KEYS[1], tonumber(ARGV[2]))
end
return 0
"""


@asynccontextmanager
async def distributed_lock(
    key: str,
    ttl_seconds: int = 300,
    wait: bool = False,
    wait_timeout: float = 10.0,
    auto_renew: bool = False,
):
    """基于 Redis SET NX EX 实现的分布式锁（Lua 原子释放 + 可选自动续期看门狗）。"""
    import asyncio
    import uuid

    client = get_redis()
    lock_key = f"lock:{key}"
    token = f"{time.time_ns()}-{uuid.uuid4().hex}"
    deadline = time.monotonic() + wait_timeout
    acquired = False
    renew_task: asyncio.Task | None = None

    async def _renew_loop() -> None:
        interval = max(1.0, ttl_seconds / 3.0)
        while True:
            await asyncio.sleep(interval)
            try:
                ok = await client.eval(_RENEW_LOCK_LUA, 1, lock_key, token, str(ttl_seconds))
                if not ok:
                    break
            except Exception:  # noqa: BLE001
                break

    try:
        while True:
            acquired = await client.set(lock_key, token, nx=True, ex=ttl_seconds)
            if acquired:
                break
            if not wait or time.monotonic() >= deadline:
                raise LockAcquireError(f"无法获取锁: {key}，任务可能正在被并发处理")
            await _async_sleep(0.2)
        if auto_renew:
            renew_task = asyncio.create_task(_renew_loop())
        yield
    finally:
        if renew_task is not None:
            renew_task.cancel()
            try:
                await renew_task
            except asyncio.CancelledError:
                pass
        if acquired:
            # Lua 原子校验 token 并删除，彻底消除 get + delete 竞态
            await client.eval(_RELEASE_LOCK_LUA, 1, lock_key, token)
        await client.aclose()


async def _async_sleep(seconds: float) -> None:
    import asyncio

    await asyncio.sleep(seconds)


def _make_cache_key(prefix: str, args: tuple, kwargs: dict) -> str:
    raw = json.dumps({"a": args, "k": kwargs}, sort_keys=True, default=str, ensure_ascii=False)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    return f"cache:{prefix}:{digest}"


def cached(prefix: str, ttl_seconds: int = 300) -> Callable[[Callable[..., Awaitable[T]]], Callable[..., Awaitable[T]]]:
    """异步函数结果缓存装饰器，带 TTL。

    用于缓存股票基础信息、估值快照、高频财务指标以及相同检索查询的结果。
    数据同步完成时应调用 `invalidate_cache_prefix` 主动失效，而不是等待 TTL 过期。
    """

    def decorator(func: Callable[..., Awaitable[T]]) -> Callable[..., Awaitable[T]]:
        @functools.wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> T:
            client = get_redis()
            key = _make_cache_key(prefix, args, kwargs)
            try:
                cached_value = await client.get(key)
                if cached_value is not None:
                    return json.loads(cached_value)
                result = await func(*args, **kwargs)
                await client.set(key, json.dumps(result, default=str, ensure_ascii=False), ex=ttl_seconds)
                return result
            finally:
                await client.aclose()

        return wrapper

    return decorator


async def invalidate_cache_prefix(prefix: str) -> int:
    """主动失效某个前缀下的全部缓存键（例如某只股票财务数据同步完成后）。"""
    client = get_redis()
    deleted = 0
    try:
        async for key in client.scan_iter(match=f"cache:{prefix}:*"):
            await client.delete(key)
            deleted += 1
    finally:
        await client.aclose()
    return deleted


class RateLimiter:
    """基于 Redis 滑动窗口计数实现的限流器，用于 LLM / 行情 API / 文档解析 API 调用限流。"""

    def __init__(self, name: str, max_calls: int, window_seconds: int = 60) -> None:
        self.name = name
        self.max_calls = max_calls
        self.window_seconds = window_seconds

    async def acquire(self) -> None:
        """立即尝试获取一个配额，超限时直接抛出 RateLimitExceeded（不等待）。"""
        wait_seconds = await self._try_acquire()
        if wait_seconds is not None:
            raise RateLimitExceeded(f"{self.name} 已达到限流阈值 {self.max_calls}/{self.window_seconds}s，请等待约 {wait_seconds}s")

    async def acquire_blocking(self, max_wait_seconds: float = 120.0) -> None:
        """获取一个配额；超限时不抛错，而是自动睡眠等待窗口腾出名额后重试。

        用于多个并发任务共享同一个外部 API 限流阈值的场景（例如 MinerU 账户级别
        的"每分钟 N 个文件"限制）——多份文档、或同一份大文档拆分出的多个子文件，
        都需要在提交前排队等待配额，而不是直接失败，这样调用方不必自己写重试逻辑。
        """
        deadline = time.monotonic() + max_wait_seconds
        while True:
            wait_seconds = await self._try_acquire()
            if wait_seconds is None:
                return
            if time.monotonic() + wait_seconds > deadline:
                raise RateLimitExceeded(f"{self.name} 限流等待超过 {max_wait_seconds}s 仍未获取到配额")
            await _async_sleep(min(wait_seconds, 5))

    async def _try_acquire(self) -> int | None:
        """返回 None 表示成功获取配额；返回正整数表示当前已满，建议等待的秒数。"""
        client = get_redis()
        try:
            key = f"ratelimit:{self.name}"
            now = time.time()
            window_start = now - self.window_seconds
            await client.zremrangebyscore(key, 0, window_start)
            current = await client.zcard(key)
            if current >= self.max_calls:
                ttl = await client.ttl(key)
                return max(ttl, 1)
            await client.zadd(key, {str(now): now})
            await client.expire(key, self.window_seconds)
            return None
        finally:
            await client.aclose()


class RateLimitExceeded(RuntimeError):
    pass
