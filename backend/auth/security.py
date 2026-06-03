# -*- coding: utf-8 -*-
"""鉴权核心 — token 校验 + 权限依赖。

默认关闭 (AUTH_ENABLED 未设/为 false): get_current_user 返回一个 system 超管,
require() 全放行 —— 保证现有无鉴权流程和测试不受影响。

开启 (AUTH_ENABLED=true) 时:
  token 来源两种 (可叠加):
    1. 静态 API key:  AUTH_TOKENS='{"tok_abc":{"user":"alice","roles":["operator"]}}'
    2. JWT (HS256):   AUTH_JWT_SECRET=xxx, 解析 sub/roles claim
  缺失/无效 token → 401; 权限不足 → 403。

OIDC 后接: 把 verify_token 换成校验 IdP 签发的 JWT 即可, 其余不动。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

from fastapi import Depends, Header, HTTPException

from auth.roles import permissions_for


@dataclass
class AuthUser:
    user_id: str
    roles: list[str] = field(default_factory=list)
    permissions: set[str] = field(default_factory=set)

    @property
    def is_system(self) -> bool:
        return self.user_id == "system"


_SYSTEM_USER = AuthUser(user_id="system", roles=["admin"], permissions={"*"})


def auth_enabled() -> bool:
    return os.environ.get("AUTH_ENABLED", "false").strip().lower() in ("1", "true", "yes")


def _load_static_tokens() -> dict:
    raw = os.environ.get("AUTH_TOKENS")
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {}


def _verify_jwt(token: str) -> AuthUser | None:
    secret = os.environ.get("AUTH_JWT_SECRET")
    if not secret:
        return None
    try:
        import jwt  # PyJWT, 可选依赖
    except ImportError:
        return None
    try:
        payload = jwt.decode(token, secret, algorithms=["HS256"])
    except Exception:
        return None
    uid = payload.get("sub") or payload.get("user") or "unknown"
    roles = payload.get("roles") or []
    if isinstance(roles, str):
        roles = [roles]
    return AuthUser(user_id=uid, roles=roles, permissions=permissions_for(roles))


def verify_token(token: str) -> AuthUser | None:
    """校验 token, 返回 AuthUser 或 None。先查静态 key, 再试 JWT。"""
    tokens = _load_static_tokens()
    if token in tokens:
        entry = tokens[token]
        roles = entry.get("roles", [])
        return AuthUser(
            user_id=entry.get("user", "unknown"),
            roles=roles,
            permissions=permissions_for(roles),
        )
    return _verify_jwt(token)


def _extract_bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


def get_current_user(authorization: str | None = Header(default=None)) -> AuthUser:
    """FastAPI 依赖: 解析当前用户。AUTH_ENABLED 关时返回 system 超管。"""
    if not auth_enabled():
        return _SYSTEM_USER
    token = _extract_bearer(authorization)
    if not token:
        raise HTTPException(status_code=401, detail="缺少 Bearer token")
    user = verify_token(token)
    if user is None:
        raise HTTPException(status_code=401, detail="无效 token")
    return user


def has_permission(user: AuthUser, needed: str) -> bool:
    """权限匹配: '*' 全通过; 'read:*' 覆盖 'read:xxx'; 精确匹配。"""
    if "*" in user.permissions:
        return True
    if needed in user.permissions:
        return True
    action = needed.split(":", 1)[0]
    if f"{action}:*" in user.permissions:
        return True
    return False


def require(permission: str):
    """依赖工厂: Depends(require("write:candidate"))。
    AUTH_ENABLED 关时直接放行 (返回 system 用户)。"""
    def _dep(user: AuthUser = Depends(get_current_user)) -> AuthUser:
        if not auth_enabled():
            return user
        if not has_permission(user, permission):
            raise HTTPException(
                status_code=403,
                detail=f"权限不足: 需要 '{permission}' (当前角色 {user.roles})",
            )
        return user
    return _dep
