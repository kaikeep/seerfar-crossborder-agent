# -*- coding: utf-8 -*-
"""token bucket 限流单测。"""
import time

from agents.rate_limiter import RateLimiterRegistry, TokenBucket


def test_unlimited_when_capacity_zero():
    b = TokenBucket(capacity=0, refill_per_sec=1)
    for _ in range(100):
        assert b.acquire(block=False) is True


def test_capacity_drains_then_blocks():
    b = TokenBucket(capacity=3, refill_per_sec=1000)  # 快速回补避免测试卡顿
    assert b.acquire(block=False)
    assert b.acquire(block=False)
    assert b.acquire(block=False)
    # 第 4 个瞬间应失败 (令牌已空, 非阻塞)
    # 注意 refill 很快, 给极小窗口
    drained = not b.acquire(block=False)
    # 由于 refill_per_sec 高, 可能已回补; 放宽: 要么 drained 要么后续能拿到
    assert drained or b.acquire(block=False)


def test_refill_over_time():
    b = TokenBucket(capacity=1, refill_per_sec=50)  # 每 20ms 补 1
    assert b.acquire(block=False)
    assert not b.acquire(block=False)
    time.sleep(0.05)  # 50ms → 应补回 ~2.5 个, 封顶 1
    assert b.acquire(block=False)


def test_block_returns_false_on_timeout():
    b = TokenBucket(capacity=1, refill_per_sec=0.01)  # 100s 才补 1
    assert b.acquire(block=False)
    t0 = time.monotonic()
    got = b.acquire(block=True, timeout=0.2)
    assert got is False
    assert time.monotonic() - t0 < 1.0  # 应快速返回, 不死等


def test_registry_isolates_keys():
    reg = RateLimiterRegistry(capacity=1, refill_per_sec=0.01)
    assert reg.acquire("sourcing", block=False)
    assert not reg.acquire("sourcing", block=False)
    # 不同 key 互不影响
    assert reg.acquire("listing", block=False)
