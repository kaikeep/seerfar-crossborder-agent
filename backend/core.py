# -*- coding: utf-8 -*-
"""共享基建：路径常量 / DB 连接 / schema 初始化 / 统一响应包 / 异步分发。

从 main.py 抽出，供 main.py 与 routers/ 下各路由共用，避免端点散落时重复定义。
不导入 app / routers / agents / services，无循环依赖。
"""
import sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any, Optional

from logging_config import log

# ════════════════════════════════════════════════════════════════
# 路径与数据库
# ════════════════════════════════════════════════════════════════
BASE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = BASE_DIR.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
RAW_DIR = DATA_DIR / "raw"
RAW_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = DATA_DIR / "seerfar.db"
SCHEMA_PATH = BASE_DIR / "init_schema.sql"
MAPPING_JSON = PROJECT_DIR / "data" / "mapping" / "seerfar_category_mapping.json"


def load_env_file(path: Optional[Path] = None) -> int:
    """把项目根 .env 加载进 os.environ（setdefault：真实 OS 环境变量优先）。

    为什么需要：FastAPI 后端不会自动读 .env（只有独立脚本手动读），导致 .env 里配的
    LLM_PROVIDER/DEEPSEEK/OPENAI/R2/OZON 全部失效，agent 实际仍走默认模型。
    由 main.py 在 startup 时显式调用（且测试环境不调，避免真凭证污染 mock 测试）。
    ⚠️ 改完 .env 需重启服务器才生效（startup 时一次性加载）。

    解析用 python-dotenv（正确处理【行内注释 / 引号 / export 前缀】等手写解析的盲区）；
    未安装时回退到轻量手写解析。返回新写入的键数。
    """
    import os
    env_path = path or (PROJECT_DIR / ".env")
    if not env_path.exists():
        return 0
    try:
        from dotenv import dotenv_values   # python-dotenv：健壮 .env 解析
    except ImportError:
        return _load_env_file_fallback(env_path)
    n = 0
    try:
        for key, val in dotenv_values(env_path, encoding="utf-8").items():
            if key and val is not None and key not in os.environ:
                os.environ[key] = val
                n += 1
    except Exception as e:  # noqa: BLE001
        log.warning("env.load_failed", path=str(env_path), error=str(e))
    return n


def _load_env_file_fallback(env_path: Path) -> int:
    """python-dotenv 缺失时的兜底：仅认 KEY=VALUE、去首尾引号（不处理行内注释）。"""
    import os
    n = 0
    try:
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key, val = key.strip(), val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
                n += 1
    except Exception as e:  # noqa: BLE001
        log.warning("env.load_failed", path=str(env_path), error=str(e))
    return n


def _migrate_add_column(conn: sqlite3.Connection, table: str, col: str, col_def: str):
    """如果表里没这列就 ALTER 加上，幂等。"""
    cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
    if col not in cols:
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")
            print(f"[migration] {table} 加列 {col}")
        except sqlite3.OperationalError as e:
            print(f"[migration] {table}.{col} 失败: {e}")


def init_db():
    """启动时执行 schema，幂等；同时开启 WAL 模式让读不阻塞写。

    ⚠️ schema 三处来源的明确分工（避免"为什么有三套"的困惑）：
      1. init_schema.sql  —— SQLite 运行时【唯一权威】：新库建全部表，旧库幂等跳过。
      2. 下面的 _migrate_add_column —— 给【已存在的旧库】补加 init_schema 后期新增的列
         （CREATE TABLE IF NOT EXISTS 不会改已存在的表）。新库里这些列已存在→ALTER 是 no-op。
      3. migrations/（Alembic）—— **不参与 SQLite 运行时**，仅预留给未来迁 Postgres。
    新增列的规范：同时写进 init_schema.sql（新库）+ 此处 _migrate_add_column（旧库）。
    test_db_schema.py 守 models↔init_schema 不漂移。
    """
    if SCHEMA_PATH.exists():
        with sqlite3.connect(DB_PATH) as conn:
            # WAL: 读和写互不阻塞（关键修复，解决 BackgroundTask 写时 poll 503）
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")  # WAL 下用 NORMAL 提速
            conn.execute("PRAGMA busy_timeout=5000")   # 真有锁时等 5 秒不是立刻报错
            conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

            # ── 迁移：补加新列（CREATE TABLE IF NOT EXISTS 不会改已存在的表）──
            _migrate_add_column(conn, "daily_pipeline_run", "orchestrate_status", "TEXT")
            _migrate_add_column(conn, "daily_pipeline_run", "orchestrate_summary", "TEXT")
            # 阶段五（5-28）：product_candidate.sourcing_mode + mode_reason + mode_confidence
            _migrate_add_column(conn, "product_candidate", "sourcing_mode", "TEXT")
            _migrate_add_column(conn, "product_candidate", "mode_reason", "TEXT")
            _migrate_add_column(conn, "product_candidate", "mode_confidence", "REAL")
            # OPE 地基（支点二）：decision_event 加 slate/propensity/exploration/policy 列
            _migrate_add_column(conn, "decision_event", "slate_id", "TEXT")
            _migrate_add_column(conn, "decision_event", "propensity", "REAL")
            _migrate_add_column(conn, "decision_event", "is_exploration", "INTEGER DEFAULT 0")
            _migrate_add_column(conn, "decision_event", "policy_version", "TEXT")

            # 依赖上面迁移的列,放在加列之后建立索引(避免旧库 executescript 时找不到列)
            try:
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_pc_sourcing_mode "
                    "ON product_candidate(sourcing_mode)"
                )
            except sqlite3.OperationalError as e:
                print(f"[migration] idx_pc_sourcing_mode 失败: {e}")

            conn.commit()


@contextmanager
def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=10)  # 拿连接也等 10s 不立刻报错
    conn.row_factory = sqlite3.Row
    # 每个连接都要设 busy_timeout（per-connection）
    conn.execute("PRAGMA busy_timeout=5000")
    try:
        yield conn
    finally:
        conn.close()


def rows_to_dicts(rows):
    return [dict(r) for r in rows]


# ─────────────────────────────────────────────────────────────
# 异步任务分发：有 Celery broker 走 Celery，否则回退 BackgroundTasks
# ─────────────────────────────────────────────────────────────
def _celery_on() -> bool:
    try:
        from tasks import celery_enabled
        return celery_enabled()
    except Exception:
        return False


def _dispatch_job(bg, celery_task: str, bg_func, args: tuple):
    """统一分发：Celery 可用时 .delay()，否则用 FastAPI BackgroundTasks。"""
    if _celery_on():
        import tasks.jobs as _jobs
        getattr(_jobs, celery_task).delay(*args)
        log.info("job.dispatched", executor="celery", task=celery_task)
    else:
        bg.add_task(bg_func, *args)
        log.info("job.dispatched", executor="background", task=celery_task)


# ════════════════════════════════════════════════════════════════
# 统一响应包
# ════════════════════════════════════════════════════════════════
def ok(data: Any = None, message: str = "success"):
    return {"success": True, "data": data, "message": message, "error": None}


def fail(message: str, error: str = ""):
    return {"success": False, "data": None, "message": message, "error": error}


def today_str() -> str:
    return date.today().isoformat()


def default_date(d: Optional[str] = None) -> str:
    return d or today_str()
