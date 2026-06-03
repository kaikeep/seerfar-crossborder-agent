# -*- coding: utf-8 -*-
"""4 内置角色 + 权限定义。

权限用 "动作:资源" 字符串。支持通配:
  - "*"            超管, 全通过
  - "read:*"       所有读
  - "write:candidate" 精确

require("write:candidate") 的匹配规则见 security.has_permission。
"""
from __future__ import annotations

# 权限常量 (集中定义, 避免拼写漂移)
PERMISSIONS = {
    "READ_ALL": "read:*",
    "WRITE_CANDIDATE": "write:candidate",
    "WRITE_POOL": "write:pool",
    "RUN_SOURCING": "run:sourcing",
    "RUN_ORCHESTRATOR": "run:orchestrator",
    "WRITE_FEEDBACK": "write:feedback",
    "WRITE_FULFILLMENT": "write:fulfillment",
    "APPROVE_LISTING": "approve:listing",
    "PUBLISH_OZON": "publish:ozon",
    "ADMIN": "*",
}

# 角色 → 权限集 (与 docs/ENTERPRISE_DEPLOYMENT.md §7.2 一致)
ROLES: dict[str, list[str]] = {
    "viewer": [
        "read:*",
    ],
    "operator": [
        "read:*",
        "write:candidate",
        "write:pool",
        "run:sourcing",
        "run:orchestrator",
        "write:feedback",
        "write:fulfillment",
    ],
    "approver": [
        "read:*",
        "write:candidate",
        "write:pool",
        "run:sourcing",
        "run:orchestrator",
        "write:feedback",
        "write:fulfillment",
        "approve:listing",
        "publish:ozon",
    ],
    "admin": [
        "*",
    ],
}


def permissions_for(roles: list[str]) -> set[str]:
    """把角色列表展开成权限集合。"""
    perms: set[str] = set()
    for r in roles:
        perms.update(ROLES.get(r, []))
    return perms
