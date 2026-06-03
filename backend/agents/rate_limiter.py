# -*- coding: utf-8 -*-
"""Token bucket 限流 — 线程安全, per-key。

用途: 防止同时多个 Sourcing ReAct (一跑 22 步 × LLM) 把 Ollama/vLLM 打挂。
capacity<=0 时视为不限流 (本地开发默认)。

acquire(key, block=True): 取一个令牌; block=True 时等待直到拿到 (或超时返回 False)。
"""
from __future__ import annotations

import threading
import time
from typing import Dict


class TokenBucket:
    def __init__(self, capacity: float, refill_per_sec: float):
        self.capacity = max(0.0, capacity)
        self.refill = max(0.0001, refill_per_sec)
        self._tokens = self.capacity
        self._last = time.monotonic()
        self._lock = threading.Lock()

    def _refill_locked(self) -> None:
        now = time.monotonic()
        elapsed = now - self._last
        self._last = now
        self._tokens = min(self.capacity, self._tokens + elapsed * self.refill)

    def acquire(self, block: bool = True, timeout: float = 120.0) -> bool:
        if self.capacity <= 0:
            return True  # 不限流
        deadline = time.monotonic() + timeout
        while True:
            with self._lock:
                self._refill_locked()
                if self._tokens >= 1:
                    self._tokens -= 1
                    return True
                # 还差多少时间能攒够 1 个
                need = (1 - self._tokens) / self.refill
            if not block or time.monotonic() + need > deadline:
                return False
            time.sleep(min(need, 0.5))


class RateLimiterRegistry:
    """按 key (通常是 agent 名) 维护独立的桶。"""

    def __init__(self, capacity: float, refill_per_sec: float):
        self.capacity = capacity
        self.refill = refill_per_sec
        self._buckets: Dict[str, TokenBucket] = {}
        self._lock = threading.Lock()

    def bucket(self, key: str) -> TokenBucket:
        with self._lock:
            b = self._buckets.get(key)
            if b is None:
                b = TokenBucket(self.capacity, self.refill)
                self._buckets[key] = b
            return b

    def acquire(self, key: str, block: bool = True, timeout: float = 120.0) -> bool:
        return self.bucket(key).acquire(block=block, timeout=timeout)


# 进程级单例 (由 llm 客户端按 config 初始化)
_registry: RateLimiterRegistry | None = None


def get_registry(capacity: float = 0, refill_per_sec: float = 1.0) -> RateLimiterRegistry:
    global _registry
    if _registry is None:
        _registry = RateLimiterRegistry(capacity, refill_per_sec)
    return _registry


def reset_registry() -> None:
    global _registry
    _registry = None
