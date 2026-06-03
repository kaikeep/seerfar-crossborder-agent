# -*- coding: utf-8 -*-
"""审计日志 — 写 audit_log 表。

用 raw sqlite3 (与 app 其余部分一致)。写失败不应阻断主流程, 仅记日志。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any, Optional


def write_audit(
    db_path: str,
    user_id: Optional[str],
    action: str,
    resource: Optional[str] = None,
    before_state: Any = None,
    after_state: Any = None,
    ip: Optional[str] = None,
    request_id: Optional[str] = None,
) -> None:
    try:
        conn = sqlite3.connect(db_path, timeout=5)
        conn.execute(
            """
            INSERT INTO audit_log
              (user_id, action, resource, before_state, after_state, ip, request_id, created_at)
            VALUES (?,?,?,?,?,?,?,?)
            """,
            (
                user_id,
                action,
                resource,
                json.dumps(before_state, ensure_ascii=False) if before_state is not None else None,
                json.dumps(after_state, ensure_ascii=False) if after_state is not None else None,
                ip,
                request_id,
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        conn.commit()
        conn.close()
    except Exception as e:  # 审计失败不阻断业务
        try:
            from logging_config import log
            log.warning("audit.write_failed", action=action, error=str(e))
        except Exception:
            print(f"[audit] write failed: {e}")
