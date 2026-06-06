# -*- coding: utf-8 -*-
"""候选状态 —— 单一真源 (single source of truth)。

此前候选状态散在 ~22 个文件、3 处各自定义状态集
(orchestrator.STATE_TRANSITIONS/TERMINAL_STATES、gateway_service._BUCKETS、
ozon_publisher.ST_*)，极易漂移(如 LISTED vs PUBLISHED)。这里统一收口：
  - 状态常量 + 全集 (ALL_STATUSES)
  - 阶段映射   stage_of(status)        —— selection/sourcing/profit/listing/publish/launched
  - 线性流转   TRANSITIONS             —— orchestrator 状态机
  - 终态集     TERMINAL_STATES         —— 不再自动推进
  - 运营分桶   BUCKETS / bucket_of()   —— gateway today 报告
  - 可用动作   actions_for(status)     —— gateway/UI 人在回路

值与重构前【完全一致】(纯收敛、零行为变更)；其余模块一律 import 本文件，不再硬编码。
"""
from __future__ import annotations

from typing import Dict, List, Set

# ════════════════════════════════════════════════════════════════
# 状态常量
# ════════════════════════════════════════════════════════════════
# 选品
DISCOVERED = "DISCOVERED"
SELECTED = "SELECTED"
REJECTED = "REJECTED"
# 找货源
SOURCING = "SOURCING"
SOURCE_FOUND = "SOURCE_FOUND"
# 利润
PROFIT_CHECKING = "PROFIT_CHECKING"
PROFIT_PASS = "PROFIT_PASS"
PROFIT_FAIL = "PROFIT_FAIL"
# listing
LISTING_PREPARING = "LISTING_PREPARING"
READY_FOR_REVIEW = "READY_FOR_REVIEW"
# 上架 (Ozon Step 8)
PUBLISHING = "PUBLISHING"
PUBLISHED = "PUBLISHED"
PUBLISH_FAILED = "PUBLISH_FAILED"
# 上架后 (legacy)
LISTED = "LISTED"
MONITORING = "MONITORING"

# ozon_publisher 历史别名 (back-compat：原 ST_FAILED = "PUBLISH_FAILED")
ST_PUBLISHING = PUBLISHING
ST_PUBLISHED = PUBLISHED
ST_FAILED = PUBLISH_FAILED

# ════════════════════════════════════════════════════════════════
# 阶段映射
# ════════════════════════════════════════════════════════════════
STAGE_OF: Dict[str, str] = {
    DISCOVERED: "selection", SELECTED: "selection", REJECTED: "selection",
    SOURCING: "sourcing", SOURCE_FOUND: "sourcing",
    PROFIT_CHECKING: "profit", PROFIT_PASS: "profit", PROFIT_FAIL: "profit",
    LISTING_PREPARING: "listing", READY_FOR_REVIEW: "listing",
    PUBLISHING: "publish", PUBLISHED: "publish", PUBLISH_FAILED: "publish",
    LISTED: "launched", MONITORING: "launched",
}

ALL_STATUSES: Set[str] = set(STAGE_OF)


def stage_of(status: str) -> str:
    """状态 → 业务阶段。未知状态返回 'unknown'。"""
    return STAGE_OF.get(status, "unknown")


# ════════════════════════════════════════════════════════════════
# 线性流转 (orchestrator 状态机) —— PROFIT_CHECKING 的 PASS/FAIL 由 calculator 决定
# ════════════════════════════════════════════════════════════════
TRANSITIONS: Dict[str, str] = {
    DISCOVERED: SOURCING,
    SELECTED: SOURCING,
    SOURCING: SOURCE_FOUND,
    SOURCE_FOUND: PROFIT_CHECKING,
    PROFIT_CHECKING: PROFIT_PASS,
    PROFIT_PASS: LISTING_PREPARING,
    LISTING_PREPARING: READY_FOR_REVIEW,
}

# 终态：orchestrator 不再自动推进（推进时命中 → 返回 noop，而非"未定义流转"error）。
# 含上架流程态 PUBLISHING/PUBLISHED/PUBLISH_FAILED：它们由 ozon_publisher 自管，
# orchestrator 不该经手，纳入终态可保证误推已上架候选时干净 noop（复检 #1）。
TERMINAL_STATES: Set[str] = {
    READY_FOR_REVIEW, REJECTED, PROFIT_FAIL, LISTED, MONITORING,
    PUBLISHING, PUBLISHED, PUBLISH_FAILED,
}

# ════════════════════════════════════════════════════════════════
# 运营分桶 (gateway today 报告)
# ════════════════════════════════════════════════════════════════
BUCKETS: Dict[str, Set[str]] = {
    "new": {SELECTED, DISCOVERED},
    "sourcing": {SOURCING},
    "in_progress": {SOURCE_FOUND, PROFIT_CHECKING, PROFIT_PASS, LISTING_PREPARING},
    "waiting_review": {READY_FOR_REVIEW},
    "failed": {REJECTED, PROFIT_FAIL, PUBLISH_FAILED},
    "published": {PUBLISHED, PUBLISHING, LISTED, MONITORING},
}


def bucket_of(status: str) -> str:
    for b, ss in BUCKETS.items():
        if status in ss:
            return b
    return "other"


# ════════════════════════════════════════════════════════════════
# 每态可用动作 (gateway/UI 人在回路)
# ════════════════════════════════════════════════════════════════
def actions_for(status: str) -> List[str]:
    """该状态下运营/OpenClaw 可触发的命令。"""
    actions = ["get_card"]
    if status in BUCKETS["new"]:
        actions += ["accept_candidate", "reject_candidate", "start_sourcing"]
    elif status == READY_FOR_REVIEW:
        actions += ["accept_candidate", "reject_candidate", "publish_to_ozon"]
    elif status in BUCKETS["failed"]:
        actions += ["retry_sourcing"]
    return actions
