# -*- coding: utf-8 -*-
"""RBAC + 鉴权测试。

覆盖:
  - AUTH_ENABLED 关 (默认): 写端点放行, /api/auth/me 返回 system
  - AUTH_ENABLED 开: 缺 token 401; 无效 token 401; 权限不足 403; 足够权限通过
  - 权限匹配规则 (read:* 覆盖 read:xxx, * 全通过)
  - 角色展开
"""
import importlib
import json

import pytest
from fastapi.testclient import TestClient


def _client(monkeypatch, env: dict):
    for k in ("AUTH_ENABLED", "AUTH_TOKENS", "AUTH_JWT_SECRET"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    # 重载 auth + main, 让 env 生效
    import auth.security
    importlib.reload(auth.security)
    import auth
    importlib.reload(auth)
    import main
    importlib.reload(main)
    return TestClient(main.app)


# ──────────────────────────── 权限规则单测 ────────────────────────────
def test_permissions_for_roles():
    from auth.roles import permissions_for
    assert permissions_for(["viewer"]) == {"read:*"}
    assert "write:candidate" in permissions_for(["operator"])
    assert permissions_for(["admin"]) == {"*"}
    # 多角色并集
    perms = permissions_for(["viewer", "operator"])
    assert "read:*" in perms and "run:sourcing" in perms


def test_has_permission_matching():
    from auth.security import AuthUser, has_permission
    admin = AuthUser("a", ["admin"], {"*"})
    viewer = AuthUser("v", ["viewer"], {"read:*"})
    op = AuthUser("o", ["operator"], {"read:*", "write:pool"})
    assert has_permission(admin, "publish:ozon")        # * 全通过
    assert has_permission(viewer, "read:candidates")    # read:* 覆盖
    assert not has_permission(viewer, "write:pool")     # 无写权
    assert has_permission(op, "write:pool")             # 精确
    assert not has_permission(op, "approve:listing")


# ──────────────────────────── 关闭态 (默认) ────────────────────────────
def test_disabled_me_returns_system(monkeypatch):
    c = _client(monkeypatch, {})
    r = c.get("/api/auth/me")
    assert r.status_code == 200
    d = r.json()["data"]
    assert d["user_id"] == "system"
    assert d["auth_enabled"] is False


def test_disabled_write_passes_without_token(monkeypatch):
    c = _client(monkeypatch, {})
    r = c.post("/api/pools/add", json={
        "platform": "OZON", "category_id": "test_rbac_cat", "pool_type": "watch",
    })
    assert r.status_code == 200
    # 清理
    c.request("DELETE", "/api/pools/remove", json={
        "platform": "OZON", "category_id": "test_rbac_cat", "pool_type": "watch",
    })


# ──────────────────────────── 开启态 ────────────────────────────
_TOKENS = json.dumps({
    "tok_viewer": {"user": "vv", "roles": ["viewer"]},
    "tok_operator": {"user": "oo", "roles": ["operator"]},
})


def test_enabled_missing_token_401(monkeypatch):
    c = _client(monkeypatch, {"AUTH_ENABLED": "true", "AUTH_TOKENS": _TOKENS})
    r = c.post("/api/pools/add", json={
        "platform": "OZON", "category_id": "x", "pool_type": "watch"})
    assert r.status_code == 401


def test_enabled_invalid_token_401(monkeypatch):
    c = _client(monkeypatch, {"AUTH_ENABLED": "true", "AUTH_TOKENS": _TOKENS})
    r = c.post("/api/pools/add",
               headers={"Authorization": "Bearer nope"},
               json={"platform": "OZON", "category_id": "x", "pool_type": "watch"})
    assert r.status_code == 401


def test_enabled_viewer_forbidden_on_write(monkeypatch):
    c = _client(monkeypatch, {"AUTH_ENABLED": "true", "AUTH_TOKENS": _TOKENS})
    r = c.post("/api/pools/add",
               headers={"Authorization": "Bearer tok_viewer"},
               json={"platform": "OZON", "category_id": "x", "pool_type": "watch"})
    assert r.status_code == 403


def test_enabled_operator_allowed_on_write(monkeypatch):
    c = _client(monkeypatch, {"AUTH_ENABLED": "true", "AUTH_TOKENS": _TOKENS})
    r = c.post("/api/pools/add",
               headers={"Authorization": "Bearer tok_operator"},
               json={"platform": "OZON", "category_id": "test_rbac_op", "pool_type": "watch"})
    assert r.status_code == 200
    c.request("DELETE", "/api/pools/remove",
              headers={"Authorization": "Bearer tok_operator"},
              json={"platform": "OZON", "category_id": "test_rbac_op", "pool_type": "watch"})


def test_enabled_me_reflects_role(monkeypatch):
    c = _client(monkeypatch, {"AUTH_ENABLED": "true", "AUTH_TOKENS": _TOKENS})
    r = c.get("/api/auth/me", headers={"Authorization": "Bearer tok_operator"})
    d = r.json()["data"]
    assert d["user_id"] == "oo"
    assert "operator" in d["roles"]
    assert d["auth_enabled"] is True


def test_admin_audit_requires_admin(monkeypatch):
    c = _client(monkeypatch, {"AUTH_ENABLED": "true", "AUTH_TOKENS": _TOKENS})
    # operator 不是 admin → 403
    r = c.get("/api/admin/audit", headers={"Authorization": "Bearer tok_operator"})
    assert r.status_code == 403


@pytest.fixture(autouse=True)
def _restore_main():
    """测试结束后把 auth/main 还原成默认 env 态, 避免污染其他测试。"""
    yield
    import auth.security
    importlib.reload(auth.security)
    import auth
    importlib.reload(auth)
    import main
    importlib.reload(main)
