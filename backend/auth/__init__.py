# -*- coding: utf-8 -*-
"""鉴权与权限 (RBAC) 包。

- roles.py    : 4 内置角色 + 权限常量
- security.py : token 校验 + get_current_user + require(perm), AUTH_ENABLED 默认关
- audit.py    : 写 audit_log
"""
from auth.roles import PERMISSIONS, ROLES, permissions_for  # noqa: F401
from auth.security import (  # noqa: F401
    AuthUser,
    auth_enabled,
    get_current_user,
    require,
)
