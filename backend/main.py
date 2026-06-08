# -*- coding: utf-8 -*-
"""
Seerfar Dashboard API
所有接口已留好骨架，handler 内部数据查询逻辑后续填充。
启动：  uvicorn main:app --reload --port 8000
"""
from fastapi import FastAPI, HTTPException, Query, UploadFile, File, Form, BackgroundTasks, Depends
from fastapi.middleware.cors import CORSMiddleware

from auth import require, get_current_user, AuthUser, auth_enabled
from auth.audit import write_audit
from pydantic import BaseModel, Field
from typing import Optional, List, Any, Dict
from pathlib import Path
from datetime import date, datetime
import sqlite3
import json

from agents import (
    ListingAgent,
    EcommerceOperatingAgent,
)
from logging_config import setup_logging, log, request_id_ctx, new_request_id
import metrics as M

setup_logging()


# ════════════════════════════════════════════════════════════════
# 共享基建（路径/DB/响应包/异步分发）已抽到 core.py
# ════════════════════════════════════════════════════════════════
from core import (  # noqa: E402
    BASE_DIR, PROJECT_DIR, DATA_DIR, RAW_DIR, DB_PATH, SCHEMA_PATH, MAPPING_JSON,
    init_db, get_db, rows_to_dicts, _celery_on, _dispatch_job,
    ok, fail, today_str, default_date,
)


def _aggregate_price_band(rows) -> list[dict]:
    """
    把 Top100 商品按价格区间分桶，返回 [{band, count, share, avg_revenue}, ...]。
    区间是相对当前类目自适应的：5 个等分位数桶（< Q20 / Q20-40 / Q40-60 / Q60-80 / > Q80）。
    """
    prices = sorted([r["price"] for r in rows if r and r["price"] is not None and r["price"] > 0])
    if len(prices) < 5:
        return []

    def q(p):
        idx = max(0, min(len(prices) - 1, int(len(prices) * p)))
        return prices[idx]

    cuts = [0, q(0.2), q(0.4), q(0.6), q(0.8), float("inf")]
    labels = [
        f"< {int(cuts[1])} ₽",
        f"{int(cuts[1])}–{int(cuts[2])} ₽",
        f"{int(cuts[2])}–{int(cuts[3])} ₽",
        f"{int(cuts[3])}–{int(cuts[4])} ₽",
        f"> {int(cuts[4])} ₽",
    ]
    buckets = [{"band": lbl, "count": 0, "revenue_sum": 0.0, "lo": cuts[i], "hi": cuts[i + 1]}
               for i, lbl in enumerate(labels)]

    for r in rows:
        p, rev = r["price"], r["revenue"] or 0
        if p is None or p <= 0:
            continue
        for b in buckets:
            if b["lo"] <= p < b["hi"] or (b["hi"] == float("inf") and p >= b["lo"]):
                b["count"] += 1
                b["revenue_sum"] += rev
                break

    total = sum(b["count"] for b in buckets) or 1
    return [
        {
            "band": b["band"],
            "count": b["count"],
            "share": round(b["count"] / total, 3),
            "avg_revenue": round(b["revenue_sum"] / b["count"], 2) if b["count"] else 0,
        }
        for b in buckets
    ]


# ════════════════════════════════════════════════════════════════
# Pydantic Schemas
# ════════════════════════════════════════════════════════════════
class PoolAdd(BaseModel):
    platform: str
    category_id: str
    pool_type: str = Field(..., description="test / watch / premium / avoid")
    source: Optional[str] = "dashboard"
    note: Optional[str] = None


class PoolRemove(BaseModel):
    platform: str
    category_id: str
    pool_type: str


class PoolBatchAdd(BaseModel):
    platform: str
    category_ids: List[str]
    pool_type: str
    source: Optional[str] = "batch"
    note: Optional[str] = None


class ListingRequest(BaseModel):
    """上架资料生成请求。"""
    candidate_id: str
    target_buyer: str = "俄罗斯普通消费者"
    price_range_rub: str = ""


class ProfitRequest(BaseModel):
    """利润计算请求。"""
    purchase_price_cny: float
    sell_price_rub: float
    weight_g: float
    commission_rate: float = 0.15


class OrchestratorRequest(BaseModel):
    """编排器请求。"""
    candidate_id: str
    target_price_rub: float = 1290.0
    max_steps: int = 10


# ════════════════════════════════════════════════════════════════
# FastAPI App
# ════════════════════════════════════════════════════════════════
app = FastAPI(
    title="Seerfar Dashboard API",
    description="俄罗斯跨境电商选品看板后端",
    version="1.0.0",
)

def _allowed_origins() -> list[str]:
    """CORS 白名单。
    ALLOWED_ORIGINS / FRONTEND_ORIGIN 环境变量 (逗号分隔) 优先;
    未设置时默认 "*" (仅本地开发, 生产务必显式配置)。
    """
    import os
    raw = os.environ.get("ALLOWED_ORIGINS") or os.environ.get("FRONTEND_ORIGIN") or "*"
    origins = [o.strip() for o in raw.split(",") if o.strip()]
    return origins or ["*"]


_CORS_ORIGINS = _allowed_origins()
# allow_credentials 与 "*" 互斥 (浏览器规范): 只有显式白名单时才放开凭证
_ALLOW_CREDENTIALS = _CORS_ORIGINS != ["*"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ORIGINS,
    allow_credentials=_ALLOW_CREDENTIALS,
    allow_methods=["GET", "POST", "DELETE", "PUT", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
)
log.info("cors.configured", origins=_CORS_ORIGINS, allow_credentials=_ALLOW_CREDENTIALS)


@app.middleware("http")
async def request_logging_middleware(request, call_next):
    """注入 request_id + 结构化访问日志。"""
    rid = request.headers.get("X-Request-ID") or new_request_id()
    token = request_id_ctx.set(rid)
    import time
    t0 = time.perf_counter()
    try:
        response = await call_next(request)
        elapsed = time.perf_counter() - t0
        # Prometheus: 用模板路径避免 cardinality 爆炸 (FastAPI 路由匹配后给的 route.path)
        route = request.scope.get("route")
        path_label = route.path if route else request.url.path
        M.http_requests.labels(
            method=request.method, path=path_label, status=str(response.status_code),
        ).inc()
        M.http_duration.labels(method=request.method, path=path_label).observe(elapsed)
        log.info(
            "http.request",
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            elapsed_ms=round(elapsed * 1000, 1),
        )
        response.headers["X-Request-ID"] = rid
        return response
    except Exception as exc:
        elapsed_ms = (time.perf_counter() - t0) * 1000
        log.error(
            "http.error",
            method=request.method,
            path=request.url.path,
            elapsed_ms=round(elapsed_ms, 1),
            error=str(exc),
        )
        raise
    finally:
        request_id_ctx.reset(token)


# ── 分域路由（routers/）：履约+补货 / 记忆决策 已抽出 ──
from routers import agents as agents_router  # noqa: E402
from routers import fulfillment as fulfillment_router  # noqa: E402
from routers import gateway as gateway_router  # noqa: E402
from routers import memory as memory_router  # noqa: E402
from routers import openclaw as openclaw_router  # noqa: E402
from routers import ozon as ozon_router  # noqa: E402
from routers import seerfar as seerfar_router  # noqa: E402

app.include_router(agents_router.router)
app.include_router(fulfillment_router.router)
app.include_router(gateway_router.router)
app.include_router(memory_router.router)
app.include_router(openclaw_router.router)
app.include_router(ozon_router.router)
app.include_router(seerfar_router.router)


@app.on_event("startup")
def on_startup():
    import sys
    # 加载项目根 .env（后端默认不读 .env！）。测试环境跳过，避免真凭证污染 mock 测试。
    if "pytest" not in sys.modules:
        from core import load_env_file
        loaded = load_env_file()
        log.info("startup.env_loaded", keys=loaded)
    init_db()
    log.info("startup.db_initialized", db_path=str(DB_PATH))


@app.get("/health")
def health():
    return ok({"status": "ok", "db": str(DB_PATH)})


@app.get("/metrics")
def metrics_endpoint():
    """Prometheus 抓取端点。返回 text/plain; version=0.0.4 格式。"""
    from fastapi import Response
    body, content_type = M.render_metrics()
    return Response(content=body, media_type=content_type)


# ════════════════════════════════════════════════════════════════
# Auth / 审计 (RBAC)
# ════════════════════════════════════════════════════════════════
@app.get("/api/auth/me")
def auth_me(user: AuthUser = Depends(get_current_user)):
    """当前登录用户 + 权限。AUTH_ENABLED 关时返回 system 超管。"""
    return ok({
        "user_id": user.user_id,
        "roles": user.roles,
        "permissions": sorted(user.permissions),
        "auth_enabled": auth_enabled(),
    })


@app.get("/api/admin/audit")
def admin_audit(limit: int = Query(100, le=500),
                user: AuthUser = Depends(require("*"))):
    """审计日志查询 (仅 admin)。"""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, user_id, action, resource, ip, request_id, created_at "
            "FROM audit_log ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return ok(rows_to_dicts(rows))


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    # 返回空响应避免日志噪音
    from fastapi.responses import Response
    return Response(status_code=204)


# ════════════════════════════════════════════════════════════════
# 1. Dashboard
# ════════════════════════════════════════════════════════════════
@app.get("/api/dashboard/bootstrap")
def dashboard_bootstrap(
    platform: str = "OZON",
    snapshot_date: Optional[str] = None,
):
    """页面首次加载：返回平台、日期、类目统计、数据状态、池子计数。"""
    d = default_date(snapshot_date)
    with get_db() as conn:
        c = conn.cursor()
        l1 = c.execute("SELECT COUNT(*) FROM category_tree WHERE platform=? AND level=1", (platform,)).fetchone()[0]
        l2 = c.execute("SELECT COUNT(*) FROM category_tree WHERE platform=? AND level=2", (platform,)).fetchone()[0]
        l3 = c.execute("SELECT COUNT(*) FROM category_tree WHERE platform=? AND level=3", (platform,)).fetchone()[0]
        test_count = c.execute("SELECT COUNT(*) FROM category_pool WHERE platform=? AND pool_type='test'", (platform,)).fetchone()[0]
        watch_count = c.execute("SELECT COUNT(*) FROM category_pool WHERE platform=? AND pool_type='watch'", (platform,)).fetchone()[0]

        latest = c.execute(
            "SELECT created_at FROM raw_import_file WHERE platform=? AND status='success' ORDER BY id DESC LIMIT 1",
            (platform,)
        ).fetchone()
        latest_import = latest["created_at"] if latest else None

        # 当前快照是否有数据
        has_metric = c.execute(
            "SELECT 1 FROM category_daily WHERE platform=? AND snapshot_date=? LIMIT 1",
            (platform, d)
        ).fetchone() is not None

    return ok({
        "platform": platform,
        "snapshot_date": d,
        "tree_stats": {"l1": l1, "l2": l2, "l3": l3, "total": l1 + l2 + l3},
        "data_status": "real" if has_metric else "empty",
        "latest_import_time": latest_import,
        "pools": {"test_count": test_count, "watch_count": watch_count},
    })


@app.get("/api/dashboard/overview")
def dashboard_overview(
    platform: str = "OZON",
    snapshot_date: Optional[str] = None,
    filter: str = Query("all", pattern="^(all|opportunity|growth|cross|risk)$"),
):
    """首页经营驾驶舱：市场状态 + KPI + 4个榜单。
    AI 简报单独走 /api/agents/market-brief。
    """
    d = default_date(snapshot_date)

    with get_db() as conn:
        c = conn.cursor()

        # 找最新有数据的快照日（如指定日期无数据，回退到最新）
        latest = c.execute(
            "SELECT MAX(snapshot_date) FROM category_daily WHERE platform=?",
            (platform,),
        ).fetchone()[0]
        if not latest:
            return ok({
                "platform": platform,
                "snapshot_date": d,
                "data_status": "empty",
                "message": "暂无 category_daily 数据，请先导入 Seerfar CSV",
            })
        # 若用户指定的日期没数据，就用最新
        has = c.execute(
            "SELECT 1 FROM category_daily WHERE platform=? AND snapshot_date=? LIMIT 1",
            (platform, d),
        ).fetchone()
        if not has:
            d = latest

        # ───── KPI ─────
        kpi = c.execute(
            """
            SELECT
              COUNT(*) AS total,
              SUM(CASE WHEN COALESCE(revenue_growth_rate,0) > 0 THEN 1 ELSE 0 END) AS positive_growth_count,
              SUM(CASE WHEN COALESCE(cross_border_share,0) >= 0.10 THEN 1 ELSE 0 END) AS cross_friendly_count,
              SUM(CASE WHEN COALESCE(return_rate,0) >= 0.35 OR COALESCE(revenue_growth_rate,0) <= -0.20 THEN 1 ELSE 0 END) AS high_risk_count,
              SUM(CASE WHEN COALESCE(revenue_growth_rate,0) >= 0.10 AND COALESCE(return_rate,1) <= 0.35 THEN 1 ELSE 0 END) AS high_opportunity_count,
              SUM(revenue) AS total_revenue,
              AVG(revenue_growth_rate) AS avg_growth,
              AVG(return_rate) AS avg_return_rate,
              AVG(cross_border_share) AS avg_cross_border
            FROM category_daily
            WHERE platform=? AND snapshot_date=?
            """,
            (platform, d),
        ).fetchone()

        # 类目树层级统计
        tree_stats = c.execute(
            "SELECT level, COUNT(*) FROM category_tree WHERE platform=? GROUP BY level",
            (platform,),
        ).fetchall()
        levels = {row[0]: row[1] for row in tree_stats}

        # ───── 榜单：机会榜（高增长 + 低退货 + 跨境友好） ─────
        opportunity = c.execute(
            """
            SELECT cd.category_id, cd.category_name, cd.revenue, cd.revenue_growth_rate,
                   cd.cross_border_share, cd.return_rate, cd.avg_price, cd.rival_count,
                   t.path_cn
            FROM category_daily cd
            LEFT JOIN category_tree t ON cd.platform=t.platform AND cd.category_id=t.category_id
            WHERE cd.platform=? AND cd.snapshot_date=?
              AND COALESCE(cd.revenue,0) > 1000000
              AND COALESCE(cd.revenue_growth_rate,0) >= 0.10
              AND COALESCE(cd.return_rate,1) <= 0.35
            ORDER BY cd.revenue_growth_rate DESC
            LIMIT 10
            """,
            (platform, d),
        ).fetchall()

        # ───── 榜单：风险榜（高退货 或 负增长） ─────
        risk = c.execute(
            """
            SELECT category_id, category_name, revenue, revenue_growth_rate,
                   return_rate, cross_border_share, rival_count
            FROM category_daily
            WHERE platform=? AND snapshot_date=?
              AND (return_rate >= 0.35 OR revenue_growth_rate <= -0.20)
              AND COALESCE(revenue,0) > 500000
            ORDER BY return_rate DESC
            LIMIT 10
            """,
            (platform, d),
        ).fetchall()

        # ───── 榜单：变化榜（增长率绝对值最大） ─────
        change = c.execute(
            """
            SELECT category_id, category_name, revenue, revenue_growth_rate,
                   sales_growth_rate, cross_border_share
            FROM category_daily
            WHERE platform=? AND snapshot_date=?
              AND revenue_growth_rate IS NOT NULL
            ORDER BY ABS(revenue_growth_rate) DESC
            LIMIT 10
            """,
            (platform, d),
        ).fetchall()

        # ───── 榜单：跨境友好榜（跨境份额 ≥ 30%） ─────
        cross_border = c.execute(
            """
            SELECT category_id, category_name, revenue, cross_border_share,
                   revenue_growth_rate, return_rate, avg_price
            FROM category_daily
            WHERE platform=? AND snapshot_date=?
              AND COALESCE(cross_border_share,0) >= 0.30
            ORDER BY cross_border_share DESC
            LIMIT 10
            """,
            (platform, d),
        ).fetchall()

        # ───── 市场温度（综合判断） ─────
        avg_growth = (kpi["avg_growth"] or 0)
        if avg_growth >= 0.15:
            temp, summary = "🔥 热", "市场整体高速增长"
        elif avg_growth >= 0.05:
            temp, summary = "🌤 温", "市场温和向上"
        elif avg_growth >= -0.05:
            temp, summary = "⛅ 稳", "市场基本平稳"
        else:
            temp, summary = "❄️ 冷", "市场承压下行"

        # ───── 候选商品 + 找货源任务 状态汇总 ─────
        cand_stats = c.execute(
            "SELECT status, COUNT(*) FROM product_candidate WHERE platform=? GROUP BY status",
            (platform,),
        ).fetchall()
        candidate_counts = {row[0]: row[1] for row in cand_stats}

    return ok({
        "platform": platform,
        "snapshot_date": d,
        "filter": filter,
        "data_status": "real",
        "market_status": {
            "temperature": temp,
            "avg_growth_pct": round(avg_growth * 100, 1),
            "summary": summary,
        },
        "kpis": {
            "total_categories": kpi["total"] or 0,
            "positive_growth_count": kpi["positive_growth_count"] or 0,
            "high_opportunity_count": kpi["high_opportunity_count"] or 0,
            "high_risk_count": kpi["high_risk_count"] or 0,
            "cross_friendly_count": kpi["cross_friendly_count"] or 0,
            "total_revenue_rub": kpi["total_revenue"] or 0,
            "avg_return_rate": round((kpi["avg_return_rate"] or 0) * 100, 1),
            "avg_cross_border": round((kpi["avg_cross_border"] or 0) * 100, 1),
            "l1_count": levels.get(1, 0),
            "l2_count": levels.get(2, 0),
            "l3_count": levels.get(3, 0),
        },
        "boards": {
            "opportunity": rows_to_dicts(opportunity),
            "risk": rows_to_dicts(risk),
            "change": rows_to_dicts(change),
            "cross_border": rows_to_dicts(cross_border),
        },
        "candidates_summary": candidate_counts,
    })


# ─────────────────────────────────────────────────────────────
# category_scores.json — 把本地评分文件暴露成 API，
# 让 dashboard.html 无论从 file:// 还是 http:// 打开都能加载
# ─────────────────────────────────────────────────────────────
@app.get("/api/dashboard/category-scores")
def dashboard_category_scores():
    """返回 selection_dashboard 产出的类目评分字典（中文名 → score/grade/…）。
    供 dashboard.html 注入类目树节点的 score 字段，驱动机会榜。"""
    scores_path = PROJECT_DIR / "data" / "mapping" / "category_scores.json"
    if not scores_path.exists():
        return ok({}, message="category_scores.json 不存在，请先运行 build_selection_data.py")
    try:
        data = json.loads(scores_path.read_text(encoding="utf-8"))
        return ok(data)
    except Exception as e:
        return fail(f"读取 category_scores.json 失败: {e}", str(e))


# ════════════════════════════════════════════════════════════════
# 2. Categories
# ════════════════════════════════════════════════════════════════
@app.get("/api/categories/tree")
def categories_tree(
    platform: str = "OZON",
    include_disabled: bool = False,
    snapshot_date: Optional[str] = None,
):
    """完整类目树。merge 当日指标和评分。
    返回扁平 rows，前端用 parent_id 自行 build tree。
    """
    d = default_date(snapshot_date)
    with get_db() as conn:
        c = conn.cursor()
        where = "WHERE t.platform=?"
        params = [platform]
        if not include_disabled:
            where += " AND COALESCE(t.disabled,0)=0"

        sql = f"""
            SELECT
                t.platform, t.category_id, t.parent_id, t.level,
                t.cn_title, t.ru_title, t.en_title,
                t.path_cn, t.path_id,
                t.cross_border_sellable, t.children_count,
                cd.revenue, cd.sales, cd.revenue_growth_rate,
                cd.cross_border_share, cd.return_rate,
                cd.rival_count, cd.brand_count, cd.avg_price,
                s.opportunity_score, s.risk_score, s.opportunity_level, s.tags
            FROM category_tree t
            LEFT JOIN category_daily cd
              ON t.platform=cd.platform AND t.category_id=cd.category_id AND cd.snapshot_date=?
            LEFT JOIN analysis_category_score s
              ON t.platform=s.platform AND t.category_id=s.category_id AND s.snapshot_date=?
            {where}
            ORDER BY t.level, t.category_id
        """
        rows = c.execute(sql, [d, d] + params).fetchall()

    return ok({
        "platform": platform,
        "snapshot_date": d,
        "count": len(rows),
        "nodes": rows_to_dicts(rows),
    })


@app.get("/api/categories/tree-root")
def categories_tree_root(platform: str = "OZON"):
    """只返回 L1。"""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT category_id, cn_title, ru_title, children_count, cross_border_sellable, disabled "
            "FROM category_tree WHERE platform=? AND level=1 ORDER BY category_id",
            (platform,)
        ).fetchall()
    return ok(rows_to_dicts(rows))


@app.get("/api/categories/children")
def categories_children(platform: str, parent_id: str):
    """根据 parent_id 返回子类目，用于树懒加载。"""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT category_id, parent_id, level, cn_title, ru_title, children_count, "
            "cross_border_sellable, disabled "
            "FROM category_tree WHERE platform=? AND parent_id=? ORDER BY category_id",
            (platform, parent_id)
        ).fetchall()
    return ok(rows_to_dicts(rows))


@app.get("/api/categories/search")
def categories_search(
    platform: str = "OZON",
    q: str = Query(..., min_length=1),
    limit: int = 30,
):
    """搜索：cn / ru / category_id 模糊匹配，返回完整路径。"""
    like = f"%{q}%"
    with get_db() as conn:
        rows = conn.execute(
            "SELECT category_id, parent_id, level, cn_title, ru_title, path_cn, path_id, "
            "cross_border_sellable, disabled "
            "FROM category_tree "
            "WHERE platform=? AND ("
            "  cn_title LIKE ? OR ru_title LIKE ? OR category_id LIKE ?"
            ") ORDER BY level, category_id LIMIT ?",
            (platform, like, like, like, limit)
        ).fetchall()
    return ok(rows_to_dicts(rows))


@app.get("/api/categories/{category_id}/summary")
def category_summary(
    category_id: str,
    platform: str = "OZON",
    snapshot_date: Optional[str] = None,
):
    """类目详情头：基础信息 + KPI + 评分 + 数据可用性。"""
    d = default_date(snapshot_date)
    with get_db() as conn:
        c = conn.cursor()
        tree = c.execute(
            "SELECT * FROM category_tree WHERE platform=? AND category_id=?",
            (platform, category_id)
        ).fetchone()
        if not tree:
            raise HTTPException(404, f"类目不存在: {category_id}")

        cd = c.execute(
            "SELECT * FROM category_daily WHERE platform=? AND category_id=? AND snapshot_date=?",
            (platform, category_id, d)
        ).fetchone()

        score = c.execute(
            "SELECT * FROM analysis_category_score WHERE platform=? AND category_id=? AND snapshot_date=?",
            (platform, category_id, d)
        ).fetchone()

        avail = c.execute(
            "SELECT * FROM data_availability WHERE platform=? AND category_id=? AND snapshot_date=?",
            (platform, category_id, d)
        ).fetchone()

    return ok({
        "category": dict(tree),
        "metrics": dict(cd) if cd else None,
        "score": dict(score) if score else None,
        "data_availability": dict(avail) if avail else {
            "has_category_metric": 0,
            "has_competitor_data": 0,
            "has_keyword_data": 0,
            "has_agent_report": 0,
            "data_status": "empty",
        },
    })


@app.get("/api/categories/{category_id}/market-analysis")
def category_market_analysis(
    category_id: str,
    platform: str = "OZON",
    snapshot_date: Optional[str] = None,
):
    """市场分析 Tab（L1 / L2 看下级机会榜）。"""
    d = default_date(snapshot_date)
    with get_db() as conn:
        c = conn.cursor()
        node = c.execute(
            "SELECT level FROM category_tree WHERE platform=? AND category_id=?",
            (platform, category_id)
        ).fetchone()
        if not node:
            raise HTTPException(404, "类目不存在")
        level = node["level"]

        # 下级类目机会榜
        children = c.execute(
            "SELECT t.category_id, t.cn_title, t.ru_title, "
            "cd.revenue, cd.revenue_growth_rate, cd.cross_border_share, cd.return_rate, "
            "s.opportunity_score "
            "FROM category_tree t "
            "LEFT JOIN category_daily cd ON t.platform=cd.platform AND t.category_id=cd.category_id AND cd.snapshot_date=? "
            "LEFT JOIN analysis_category_score s ON t.platform=s.platform AND t.category_id=s.category_id AND s.snapshot_date=? "
            "WHERE t.platform=? AND t.parent_id=? "
            "ORDER BY s.opportunity_score DESC NULLS LAST LIMIT 10",
            (d, d, platform, category_id)
        ).fetchall()

        # 自身近 30 天趋势
        trend_rows = c.execute(
            "SELECT snapshot_date, revenue, sales, revenue_growth_rate, cross_border_share, return_rate "
            "FROM category_daily "
            "WHERE platform=? AND category_id=? AND snapshot_date <= ? "
            "ORDER BY snapshot_date DESC LIMIT 30",
            (platform, category_id, d)
        ).fetchall()
        trend = list(reversed(rows_to_dicts(trend_rows)))  # 时间升序

        # 同级类目散点矩阵（增速 × 跨境份额，气泡大小 = 销售额）
        parent_row = c.execute(
            "SELECT parent_id FROM category_tree WHERE platform=? AND category_id=?",
            (platform, category_id)
        ).fetchone()
        bubble_rows = []
        if parent_row and parent_row["parent_id"]:
            bubble_rows = c.execute(
                "SELECT t.category_id, t.cn_title, "
                "cd.revenue, cd.revenue_growth_rate, cd.cross_border_share, "
                "s.opportunity_score "
                "FROM category_tree t "
                "LEFT JOIN category_daily cd ON t.platform=cd.platform AND t.category_id=cd.category_id AND cd.snapshot_date=? "
                "LEFT JOIN analysis_category_score s ON t.platform=s.platform AND t.category_id=s.category_id AND s.snapshot_date=? "
                "WHERE t.platform=? AND t.parent_id=? "
                "AND cd.revenue IS NOT NULL AND cd.revenue_growth_rate IS NOT NULL",
                (d, d, platform, parent_row["parent_id"])
            ).fetchall()

    return ok({
        "category_id": category_id,
        "level": level,
        "level_logic": {
            1: {"title": "一级类目：判断大方向", "desc": "先看市场体量、增长、跨境友好度和风险",
                "focus": ["市场容量", "增长趋势", "跨境份额", "正增长二级数量"]},
            2: {"title": "二级类目：筛选赛道", "desc": "判断这个赛道下面有没有足够多的三级机会",
                "focus": ["高机会三级数量", "赛道增长", "退货风险", "价格带空间"]},
            3: {"title": "三级类目：决定选品", "desc": "决定是否上品、怎么投广告、怎么做图",
                "focus": ["Top100商家", "关键词流量", "Top10集中度", "图片/标题动作"]},
        }.get(level, {}),
        "trend": trend,
        "sub_category_scores": rows_to_dicts(children),
        "bubble_matrix": rows_to_dicts(bubble_rows),
    })


@app.get("/api/categories/{category_id}/l3-decision")
def category_l3_decision(
    category_id: str,
    platform: str = "OZON",
    snapshot_date: Optional[str] = None,
):
    """L3 选品决策面板：红黄绿判断 + 关键指标 + 推荐动作。"""
    d = default_date(snapshot_date)
    with get_db() as conn:
        c = conn.cursor()
        node = c.execute(
            "SELECT level, cn_title, ru_title FROM category_tree WHERE platform=? AND category_id=?",
            (platform, category_id)
        ).fetchone()
        if not node:
            raise HTTPException(404, "类目不存在")
        if node["level"] != 3:
            raise HTTPException(400, f"该类目是 L{node['level']}，选品决策仅支持 L3")

        cd = c.execute(
            "SELECT revenue, sales, revenue_growth_rate, cross_border_share, return_rate, "
            "avg_price, rival_count, brand_count "
            "FROM category_daily WHERE platform=? AND category_id=? AND snapshot_date=?",
            (platform, category_id, d)
        ).fetchone()

        score = c.execute(
            "SELECT opportunity_score, risk_score, opportunity_level, tags "
            "FROM analysis_category_score WHERE platform=? AND category_id=? AND snapshot_date=?",
            (platform, category_id, d)
        ).fetchone()

    # 红黄绿判断
    s = (score and score["opportunity_score"]) or 0
    if s >= 75:
        verdict = {"text": "建议测试", "color": "green", "level": "A"}
    elif s >= 60:
        verdict = {"text": "谨慎观察", "color": "amber", "level": "B"}
    elif s > 0:
        verdict = {"text": "暂不建议", "color": "red", "level": "C"}
    else:
        verdict = {"text": "数据不足", "color": "gray", "level": "?"}

    return ok({
        "category_id": category_id,
        "category_name": node["cn_title"],
        "ru_title": node["ru_title"],
        "snapshot_date": d,
        "verdict": verdict,
        "metrics": dict(cd) if cd else None,
        "score": dict(score) if score else None,
        "recommended_actions": [
            "加入测品池",
            "查看 Top100 竞品",
            "查看关键词流量",
            "生成主图策略",
            "生成 Listing 文案",
        ],
    })


@app.get("/api/categories/{category_id}/competitors")
def category_competitors(
    category_id: str,
    platform: str = "OZON",
    snapshot_date: Optional[str] = None,
    limit: int = 100,
):
    """竞品深度：Top100 商品 + 品牌分布 + 价格带。"""
    d = default_date(snapshot_date)
    with get_db() as conn:
        c = conn.cursor()
        node = c.execute(
            "SELECT level FROM category_tree WHERE platform=? AND category_id=?",
            (platform, category_id)
        ).fetchone()
        if not node:
            raise HTTPException(404, "类目不存在")
        if node["level"] != 3:
            return ok({
                "data_status": "wrong_level",
                "message": "竞品深度仅在三级类目展示",
                "current_level": node["level"],
            })

        rows = c.execute(
            "SELECT * FROM seller_top100_daily WHERE platform=? AND category_id=? AND snapshot_date=? "
            "ORDER BY rank_no ASC LIMIT ?",
            (platform, category_id, d, limit)
        ).fetchall()

        if not rows:
            return ok({
                "data_status": "empty",
                "message": "当前类目暂无竞品数据，请先导入 seller_top100_daily",
                "top_products": [],
            })

        # 聚合：品牌份额、价格带分布
        brand_share = c.execute(
            "SELECT brand, SUM(revenue) as total_revenue, COUNT(*) as product_count "
            "FROM seller_top100_daily WHERE platform=? AND category_id=? AND snapshot_date=? "
            "GROUP BY brand ORDER BY total_revenue DESC LIMIT 10",
            (platform, category_id, d)
        ).fetchall()

    return ok({
        "data_status": "real",
        "category_id": category_id,
        "snapshot_date": d,
        "mini_stats": {
            "product_count": len(rows),
            "top10_revenue": sum(r["revenue"] or 0 for r in rows[:10]),
            "avg_price": sum(r["price"] or 0 for r in rows) / max(len(rows), 1),
        },
        "top_products": rows_to_dicts(rows),
        "brand_share": rows_to_dicts(brand_share),
        "price_band": _aggregate_price_band(rows),
    })


@app.get("/api/categories/{category_id}/keywords")
def category_keywords(
    category_id: str,
    platform: str = "OZON",
    snapshot_date: Optional[str] = None,
    limit: int = 50,
):
    """关键词：类目热度词 + SKU 反查关键词。"""
    d = default_date(snapshot_date)
    with get_db() as conn:
        c = conn.cursor()
        node = c.execute(
            "SELECT level FROM category_tree WHERE platform=? AND category_id=?",
            (platform, category_id)
        ).fetchone()
        if not node:
            raise HTTPException(404, "类目不存在")
        if node["level"] != 3:
            return ok({
                "data_status": "wrong_level",
                "message": "关键词流量仅在三级类目展示",
            })

        cat_kw = c.execute(
            "SELECT * FROM category_keyword_daily WHERE platform=? AND category_id=? AND snapshot_date=? "
            "AND keyword NOT LIKE '#%' "  # 滤掉 hashtag 标签词（只留真实搜索词）
            "ORDER BY monthly_search_heat DESC LIMIT ?",
            (platform, category_id, d, limit)
        ).fetchall()

        sku_kw = c.execute(
            "SELECT * FROM sku_keyword_daily WHERE platform=? AND category_id=? AND snapshot_date=? "
            "ORDER BY exposure_share DESC LIMIT ?",
            (platform, category_id, d, limit)
        ).fetchall()

    if not cat_kw and not sku_kw:
        return ok({
            "data_status": "empty",
            "message": "当前类目暂无关键词数据，请先导入 sku_keyword_daily / category_keyword_daily",
            "category_keywords": [],
            "sku_keywords": [],
        })

    return ok({
        "data_status": "real",
        "category_id": category_id,
        "snapshot_date": d,
        "category_keywords": rows_to_dicts(cat_kw),
        "sku_keywords": rows_to_dicts(sku_kw),
    })


@app.get("/api/categories/{category_id}/trend")
def category_trend(
    category_id: str,
    platform: str = "OZON",
    days: int = 7,
):
    """类目最近 N 天趋势。"""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT snapshot_date, revenue, sales, revenue_growth_rate, return_rate, rival_count "
            "FROM category_daily WHERE platform=? AND category_id=? "
            "ORDER BY snapshot_date DESC LIMIT ?",
            (platform, category_id, days)
        ).fetchall()
    return ok({
        "category_id": category_id,
        "days": days,
        "trend": list(reversed(rows_to_dicts(rows))),
    })


# ════════════════════════════════════════════════════════════════
# 3. Pools（测品池 / 观察池）
# ════════════════════════════════════════════════════════════════
@app.get("/api/pools/list")
def pools_list(
    platform: str = "OZON",
    pool_type: Optional[str] = None,
):
    """列出某个池子的所有类目，merge tree 信息。"""
    with get_db() as conn:
        c = conn.cursor()
        where = "WHERE p.platform=?"
        params = [platform]
        if pool_type:
            where += " AND p.pool_type=?"
            params.append(pool_type)
        rows = c.execute(
            f"SELECT p.id, p.platform, p.category_id, p.pool_type, p.source, p.note, p.created_at, "
            f"t.cn_title, t.ru_title, t.level, t.path_cn "
            f"FROM category_pool p "
            f"LEFT JOIN category_tree t ON p.platform=t.platform AND p.category_id=t.category_id "
            f"{where} ORDER BY p.created_at DESC",
            params
        ).fetchall()
    return ok(rows_to_dicts(rows))


@app.post("/api/pools/add")
def pools_add(body: PoolAdd, user: AuthUser = Depends(require("write:pool"))):
    with get_db() as conn:
        try:
            conn.execute(
                "INSERT OR REPLACE INTO category_pool "
                "(platform, category_id, pool_type, source, note, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, COALESCE((SELECT created_at FROM category_pool "
                "WHERE platform=? AND category_id=? AND pool_type=?), CURRENT_TIMESTAMP), CURRENT_TIMESTAMP)",
                (body.platform, body.category_id, body.pool_type, body.source, body.note,
                 body.platform, body.category_id, body.pool_type)
            )
            conn.commit()
        except sqlite3.IntegrityError as e:
            return fail("加入失败", str(e))
    write_audit(str(DB_PATH), user.user_id, "pool.add",
                resource=f"{body.platform}/{body.category_id}/{body.pool_type}",
                after_state={"source": body.source, "note": body.note},
                request_id=request_id_ctx.get())
    return ok({"category_id": body.category_id, "pool_type": body.pool_type})


@app.delete("/api/pools/remove")
def pools_remove(body: PoolRemove, user: AuthUser = Depends(require("write:pool"))):
    with get_db() as conn:
        conn.execute(
            "DELETE FROM category_pool WHERE platform=? AND category_id=? AND pool_type=?",
            (body.platform, body.category_id, body.pool_type)
        )
        conn.commit()
    write_audit(str(DB_PATH), user.user_id, "pool.remove",
                resource=f"{body.platform}/{body.category_id}/{body.pool_type}",
                request_id=request_id_ctx.get())
    return ok({"category_id": body.category_id, "pool_type": body.pool_type})


@app.post("/api/pools/batch-add")
def pools_batch_add(body: PoolBatchAdd):
    added = 0
    with get_db() as conn:
        for cid in body.category_ids:
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO category_pool "
                    "(platform, category_id, pool_type, source, note) VALUES (?, ?, ?, ?, ?)",
                    (body.platform, cid, body.pool_type, body.source, body.note)
                )
                added += 1
            except Exception:
                pass
        conn.commit()
    return ok({"requested": len(body.category_ids), "added": added})


# ════════════════════════════════════════════════════════════════
# 4. Imports（CSV / JSON 文件导入接口，逻辑后填）
# ════════════════════════════════════════════════════════════════
async def _save_upload(file: UploadFile) -> Path:
    """把上传文件保存到 raw 目录，返回路径。"""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_name = f"{ts}_{file.filename}"
    dst = RAW_DIR / safe_name
    content = await file.read()
    dst.write_bytes(content)
    return dst


def _run_importer_on_file(file_path: Path, snapshot_date: Optional[str] = None,
                           platform: str = "OZON") -> Dict[str, Any]:
    """统一调 SeerfarImporter，返回入库结果。"""
    from services.seerfar_importer import SeerfarImporter
    imp = SeerfarImporter(db_path=str(DB_PATH), platform=platform)
    return imp.import_csv(file_path, snapshot_date=snapshot_date)


@app.post("/api/import/category-daily")
async def import_category_daily(
    file: UploadFile = File(...),
    platform: str = Form("OZON"),
    snapshot_date: Optional[str] = Form(None),
):
    """导入 Seerfar 「类目报告」CSV → category_daily。
    支持 Seerfar-CategoryReport*.csv 格式。
    snapshot_date 可选；不传则从文件名提取（如 20260522 → 2026-05-22）。
    """
    saved = await _save_upload(file)
    try:
        result = _run_importer_on_file(saved, snapshot_date=snapshot_date, platform=platform)
        if result.get("status") in ("success", "ok"):
            return ok(result)
        return fail(f"导入失败: {result.get('error', result)}", error=str(result))
    except Exception as e:
        return fail(f"导入异常: {type(e).__name__}", error=str(e))


@app.post("/api/import/seller-top100")
async def import_seller_top100(
    file: UploadFile = File(...),
    platform: str = Form("OZON"),
    snapshot_date: Optional[str] = Form(None),
    category_id: Optional[str] = Form(None),
):
    """导入「类目 Top100 商品」CSV → seller_top100_daily。
    支持 Seerfar-Product*.csv 格式。
    """
    saved = await _save_upload(file)
    try:
        result = _run_importer_on_file(saved, snapshot_date=snapshot_date, platform=platform)
        return ok(result)
    except Exception as e:
        return fail(f"导入异常: {type(e).__name__}", error=str(e))


@app.post("/api/import/sku-keyword")
async def import_sku_keyword(
    file: UploadFile = File(...),
    platform: str = Form("OZON"),
    snapshot_date: Optional[str] = Form(None),
    sku: Optional[str] = Form(None),
):
    """导入「SKU 反查关键词」CSV → sku_keyword_daily。
    支持 Seerfar-Backsearch*.csv 格式。
    """
    saved = await _save_upload(file)
    try:
        result = _run_importer_on_file(saved, snapshot_date=snapshot_date, platform=platform)
        return ok(result)
    except Exception as e:
        return fail(f"导入异常: {type(e).__name__}", error=str(e))


@app.post("/api/import/category-keyword")
async def import_category_keyword(
    file: UploadFile = File(...),
    platform: str = Form("OZON"),
    snapshot_date: Optional[str] = Form(None),
    category_id: Optional[str] = Form(None),
):
    """导入「类目热度词」CSV → category_keyword_daily。
    支持 Seerfar-Market*.csv 和 Seerfar-Hashtag*.csv 格式。
    """
    saved = await _save_upload(file)
    try:
        result = _run_importer_on_file(saved, snapshot_date=snapshot_date, platform=platform)
        return ok(result)
    except Exception as e:
        return fail(f"导入异常: {type(e).__name__}", error=str(e))


@app.post("/api/import/category-tree")
async def import_category_tree(file: UploadFile = File(...)):
    """导入完整类目树 JSON → category_tree。
    （TODO: 当前仅保存文件，未自动入库；建议直接跑 python seed_tree.py）
    """
    saved = await _save_upload(file)
    return ok({
        "status": "saved",
        "filename": file.filename,
        "saved_path": str(saved),
        "note": "已保存原始文件。如需入库，运行 `python seed_tree.py <path>`",
    })


@app.post("/api/import/auto-scan")
def import_auto_scan(
    platform: str = Query("OZON"),
    snapshot_date: Optional[str] = Query(None),
):
    """⭐ 自动扫 data/date_now/ 目录，批量导入今天的所有 Seerfar CSV。
    跟命令行 `python import_seerfar.py` 等效，但走 HTTP。
    """
    from services.seerfar_importer import SeerfarImporter
    scan_dir = PROJECT_DIR / "data" / "date_now"
    if not scan_dir.exists():
        return fail(f"目录不存在: {scan_dir}",
                    error=f"请把 Seerfar CSV 放到 {scan_dir}")
    imp = SeerfarImporter(db_path=str(DB_PATH), platform=platform)
    results = imp.import_directory(scan_dir)
    # 汇总
    total_rows = sum((r.get("inserted") or r.get("row_count") or 0) for r in results)
    return ok({
        "scanned_dir": str(scan_dir),
        "files_processed": len(results),
        "total_rows_inserted": total_rows,
        "details": results,
    })


@app.get("/api/import/files")
def import_files(
    platform: Optional[str] = None,
    data_type: Optional[str] = None,
    limit: int = 50,
):
    """导入历史。"""
    with get_db() as conn:
        sql = "SELECT * FROM raw_import_file WHERE 1=1"
        params = []
        if platform:
            sql += " AND platform=?"
            params.append(platform)
        if data_type:
            sql += " AND data_type=?"
            params.append(data_type)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
    return ok(rows_to_dicts(rows))


# ════════════════════════════════════════════════════════════════
# 5. Analysis（评分重算）
# ════════════════════════════════════════════════════════════════
@app.post("/api/analysis/recalculate")
def analysis_recalculate(platform: str = "OZON", snapshot_date: Optional[str] = None):
    """触发规则层重算所有类目的机会分，写入 analysis_category_score。
    snapshot_date 不传则用最新一天的 category_daily。
    """
    from services.category_scorer import CategoryScorer
    scorer = CategoryScorer(db_path=str(DB_PATH))
    result = scorer.recalculate(platform=platform, snapshot_date=snapshot_date)
    if result.get("status") != "success":
        return fail(result.get("error", "评分失败"), error=result.get("error", ""))
    return ok(result)


@app.get("/api/analysis/score-explain/{category_id}")
def analysis_score_explain(category_id: str, platform: str = "OZON",
                            snapshot_date: Optional[str] = None):
    """查看单类目评分的完整拆解（5 个子分数 + 标签 + 原因）。"""
    with get_db() as conn:
        c = conn.cursor()
        if snapshot_date:
            row = c.execute(
                "SELECT * FROM analysis_category_score "
                "WHERE platform=? AND category_id=? AND snapshot_date=?",
                (platform, category_id, snapshot_date),
            ).fetchone()
        else:
            row = c.execute(
                "SELECT * FROM analysis_category_score "
                "WHERE platform=? AND category_id=? "
                "ORDER BY snapshot_date DESC LIMIT 1",
                (platform, category_id),
            ).fetchone()
        if not row:
            raise HTTPException(404, f"无该类目评分: {category_id}")

        # 顺便拼上原始数据
        cd = c.execute(
            "SELECT * FROM category_daily WHERE platform=? AND category_id=? AND snapshot_date=?",
            (platform, category_id, row["snapshot_date"]),
        ).fetchone()
        tree = c.execute(
            "SELECT cn_title, ru_title, path_cn FROM category_tree "
            "WHERE platform=? AND category_id=?",
            (platform, category_id),
        ).fetchone()

    d = dict(row)
    if d.get("tags"):
        try:
            d["tags"] = json.loads(d["tags"])
        except Exception:
            pass
    if d.get("reason_json"):
        try:
            d["reason"] = json.loads(d["reason_json"])
            d.pop("reason_json", None)
        except Exception:
            pass
    return ok({
        "score": d,
        "raw_metric": dict(cd) if cd else None,
        "category": dict(tree) if tree else None,
    })


@app.get("/api/analysis/opportunity-ranking")
def analysis_opportunity(
    platform: str = "OZON",
    snapshot_date: Optional[str] = None,
    level: Optional[int] = None,
    limit: int = 50,
):
    with get_db() as conn:
        # 若未指定日期或指定日期无评分，自动回退到最新评分日
        d = snapshot_date
        if not d:
            latest = conn.execute(
                "SELECT MAX(snapshot_date) FROM analysis_category_score WHERE platform=?",
                (platform,),
            ).fetchone()[0]
            d = latest or default_date(None)

        sql = (
            "SELECT s.category_id, t.cn_title, t.ru_title, t.level, t.path_cn, "
            "       s.opportunity_score, s.opportunity_level, s.tags, "
            "       cd.revenue, cd.revenue_growth_rate, cd.cross_border_share, cd.return_rate "
            "FROM analysis_category_score s "
            "JOIN category_tree t ON s.platform=t.platform AND s.category_id=t.category_id "
            "LEFT JOIN category_daily cd ON s.platform=cd.platform AND s.category_id=cd.category_id AND s.snapshot_date=cd.snapshot_date "
            "WHERE s.platform=? AND s.snapshot_date=?"
        )
        params = [platform, d]
        if level:
            sql += " AND t.level=?"
            params.append(level)
        sql += " ORDER BY s.opportunity_score DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
    return ok(rows_to_dicts(rows))


@app.get("/api/analysis/risk-ranking")
def analysis_risk(
    platform: str = "OZON",
    snapshot_date: Optional[str] = None,
    limit: int = 50,
):
    with get_db() as conn:
        d = snapshot_date
        if not d:
            latest = conn.execute(
                "SELECT MAX(snapshot_date) FROM analysis_category_score WHERE platform=?",
                (platform,),
            ).fetchone()[0]
            d = latest or default_date(None)

        rows = conn.execute(
            "SELECT s.category_id, t.cn_title, t.ru_title, t.level, t.path_cn, "
            "       cd.return_rate, cd.revenue_growth_rate, cd.revenue, "
            "       s.risk_score, s.tags "
            "FROM analysis_category_score s "
            "JOIN category_tree t ON s.platform=t.platform AND s.category_id=t.category_id "
            "LEFT JOIN category_daily cd ON s.platform=cd.platform AND s.category_id=cd.category_id AND s.snapshot_date=cd.snapshot_date "
            "WHERE s.platform=? AND s.snapshot_date=? "
            "  AND (cd.return_rate >= 0.35 OR cd.revenue_growth_rate < 0) "
            "ORDER BY cd.return_rate DESC LIMIT ?",
            (platform, d, limit)
        ).fetchall()
    return ok(rows_to_dicts(rows))


@app.get("/api/candidates")
def list_candidates(
    platform: Optional[str] = None,
    status: Optional[str] = None,
    current_stage: Optional[str] = None,
    limit: int = 50,
):
    """候选商品列表（贯穿选品→采购→上架全流程）。"""
    with get_db() as conn:
        sql = "SELECT * FROM product_candidate WHERE 1=1"
        params: List[Any] = []
        if platform:
            sql += " AND platform=?"
            params.append(platform)
        if status:
            sql += " AND status=?"
            params.append(status)
        if current_stage:
            sql += " AND current_stage=?"
            params.append(current_stage)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
    return ok(rows_to_dicts(rows))


@app.get("/api/candidates/{candidate_id}")
def candidate_detail(candidate_id: str):
    """单个候选商品详情：基本信息 + 关联的找货源任务 + 候选供应商 + 上架资料。"""
    with get_db() as conn:
        cand = conn.execute(
            "SELECT * FROM product_candidate WHERE candidate_id=?", (candidate_id,)
        ).fetchone()
        if not cand:
            raise HTTPException(404, f"候选不存在: {candidate_id}")

        sourcing = conn.execute(
            "SELECT task_id, status, total_steps, final_decision, created_at "
            "FROM sourcing_task WHERE candidate_id=? ORDER BY id DESC",
            (candidate_id,)
        ).fetchall()

        suppliers = conn.execute(
            "SELECT * FROM supplier_candidate "
            "WHERE candidate_id=? OR task_id IN "
            "  (SELECT task_id FROM sourcing_task WHERE candidate_id=?) "
            "ORDER BY rank_no, final_score DESC",
            (candidate_id, candidate_id)
        ).fetchall()

    return ok({
        "candidate": dict(cand),
        "sourcing_tasks": rows_to_dicts(sourcing),
        "suppliers": rows_to_dicts(suppliers),
    })


class ManualCandidate(BaseModel):
    """手动加入候选池。name_cn 必填；category_id 可选(缺时按名字尽力反查)。"""
    name_cn: str
    name_ru: Optional[str] = ""
    category_id: Optional[str] = None
    opportunity_score: Optional[float] = None
    price_rub: Optional[float] = None
    note: Optional[str] = None
    platform: str = "OZON"


@app.post("/api/candidates")
def candidate_create(body: ManualCandidate,
                     user: AuthUser = Depends(require("write:candidate"))):
    """手动创建一个候选(source_type=manual),进入 SELECTED 状态可直接找货源/生成上架包。
    若没给 category_id，按 name_cn 在 category_daily 里尽力反查(匹配上才能为 listing 提供竞品/关键词依据)。"""
    import uuid
    name_cn = (body.name_cn or "").strip()
    if not name_cn:
        return fail("name_cn 不能为空", error="empty_name")

    cid = f"cand_{datetime.now():%Y%m%d}_{uuid.uuid4().hex[:8]}"

    # 尽力反查 category_id（漏斗页的行没有 id，只有中俄混排的名字）
    cat_id = body.category_id
    name_ru = body.name_ru or ""
    with get_db() as conn:
        if not cat_id:
            # 取中文部分(去掉西里尔字母)做模糊匹配
            import re as _re
            cn_part = _re.sub(r"[А-Яа-яЁё].*$", "", name_cn).strip() or name_cn
            row = conn.execute(
                "SELECT category_id, category_name FROM category_daily "
                "WHERE platform=? AND category_name LIKE ? "
                "ORDER BY revenue DESC LIMIT 1",
                (body.platform, f"%{cn_part}%"),
            ).fetchone()
            if row:
                cat_id = row["category_id"]

        extra = {
            "manual": True,
            "price_rub": body.price_rub,
            "note": body.note,
            "added_by": user.user_id,
        }
        conn.execute(
            """
            INSERT INTO product_candidate
              (candidate_id, platform, category_id, name_cn, name_ru,
               source_type, opportunity_score, status, current_stage, reason, extra_json)
            VALUES (?,?,?,?,?, 'manual', ?, 'SELECTED', 'sourcing', ?, ?)
            """,
            (cid, body.platform, cat_id, name_cn, name_ru,
             body.opportunity_score, (body.note or "手动加入候选池")[:1000],
             json.dumps(extra, ensure_ascii=False)),
        )
        conn.commit()

    write_audit(str(DB_PATH), user.user_id, "candidate.manual_add",
                resource=cid, after_state={"name_cn": name_cn, "category_id": cat_id},
                request_id=request_id_ctx.get())
    return ok({
        "candidate_id": cid,
        "category_id": cat_id,
        "category_linked": bool(cat_id),
        "message": "已加入候选池" + ("" if cat_id else "(未匹配到类目，listing 竞品/关键词依据会较弱)"),
    })


# ─────────────────────────────────────────────────────────────
# 6.6.5 candidate_feedback 运营反馈闭环(评分校准)
# ─────────────────────────────────────────────────────────────
class FeedbackInput(BaseModel):
    """录入一条反馈记录。预测快照由后端自动从 candidate 拷贝。"""
    actual_purchase_cny: Optional[float] = None
    actual_sell_rub: Optional[float] = None
    actual_units_sold: Optional[int] = None
    actual_revenue_rub: Optional[float] = None
    actual_return_rate: Optional[float] = None
    actual_profit_cny: Optional[float] = None
    actual_profit_rate: Optional[float] = None
    outcome: str = Field("pending", description="pending / success / fail / paused")
    notes: Optional[str] = None
    trial_started_at: Optional[str] = None
    trial_period_days: Optional[int] = None


@app.post("/api/candidates/{candidate_id}/feedback")
def candidate_feedback_create(candidate_id: str, body: FeedbackInput,
                              user: AuthUser = Depends(require("write:feedback"))):
    """录入一条候选反馈。预测快照(score/grade/profit/purchase/return)从 DB 自动捕获。"""
    from services.feedback_service import record_feedback
    actual = body.model_dump(exclude={"outcome", "notes", "trial_started_at", "trial_period_days"})
    # 把 trial_started_at 也一起传进去
    actual["trial_started_at"] = body.trial_started_at
    result = record_feedback(
        db_path=str(DB_PATH),
        candidate_id=candidate_id,
        actual=actual,
        outcome=body.outcome,
        notes=body.notes,
        trial_period_days=body.trial_period_days,
    )
    if not result.get("ok"):
        return fail(result.get("error", "反馈录入失败"), error=result.get("error", ""))
    return ok(result)


@app.get("/api/candidates/{candidate_id}/feedback")
def candidate_feedback_list(candidate_id: str):
    """查某候选的所有反馈历史(按时间倒序)。"""
    from services.feedback_service import list_feedback
    return ok(list_feedback(str(DB_PATH), candidate_id=candidate_id))


@app.get("/api/analysis/feedback-reconcile")
def feedback_reconcile():
    """对账分析: 预测 vs 实际,输出 MAE/bias/按等级成功率/启发式校准建议。
    样本不足时返回提示信息。"""
    from services.feedback_service import reconcile
    return ok(reconcile(str(DB_PATH)))


@app.get("/api/analysis/scorer-calibration")
def scorer_calibration():
    """根据 reconcile 输出推荐 scorer 权重调整(仅 propose, 不 apply)。
    返回 {current, proposed, deltas, reasons, applicable, samples}。"""
    from services.feedback_service import reconcile
    from services.scorer_calibrator import propose_calibration
    rec = reconcile(str(DB_PATH))
    proposal = propose_calibration(rec)
    return ok({"reconcile": rec, "proposal": proposal})


class ScorerCalibrationApply(BaseModel):
    """校准应用请求（人工审核后调用）。"""
    force: bool = False
    applied_by: Optional[str] = None


@app.post("/api/analysis/scorer-calibration/apply")
def scorer_calibration_apply(body: ScorerCalibrationApply = ScorerCalibrationApply()):
    """人工审核后，把校准提案应用为生效权重（写 data/scorer_weights.json，下次 recalculate 生效）。
    默认仅 applicable=True 才应用；force=True 越过门槛强制（用于明知样本有偏但仍手动调）。"""
    from services.feedback_service import reconcile
    from services.scorer_calibrator import apply_calibration
    rec = reconcile(str(DB_PATH))
    return ok(apply_calibration(rec, applied_by=body.applied_by, force=body.force))


@app.post("/api/analysis/scorer-calibration/reset")
def scorer_calibration_reset():
    """回滚：删除生效权重文件，CategoryScorer 回到硬编码默认权重。"""
    from services.scorer_calibrator import reset_weights
    return ok(reset_weights())


# ════════════════════════════════════════════════════════════════
# 6.7 ListingAgent（阶段四：上架资料生成）
# ════════════════════════════════════════════════════════════════
@app.post("/api/agents/listing")
def agent_listing(body: ListingRequest):
    """根据候选商品 + 已找的货源，生成 Ozon 俄语上架资料。
    成功后回写 product_candidate.extra_json（listing / listing_attempts），
    使前端候选详情页(react_replay)能直接展示，与 orchestrator 行为一致。"""
    agent = ListingAgent(db_path=str(DB_PATH))
    result = agent.generate(
        candidate_id=body.candidate_id,
        target_buyer=body.target_buyer,
        price_range_rub=body.price_range_rub,
    )
    if result.get("status") != "success":
        return {
            "success": False,
            "data": result,
            "message": "ListingAgent 失败",
            "error": result.get("error", ""),
        }

    # 回写 extra_json，让候选详情页能展示（两阶段 attempts 合并）
    attempts = (result.get("attempts")
                or (result.get("stage1_attempts", []) + result.get("stage2_attempts", [])))
    try:
        with get_db() as conn:
            row = conn.execute(
                "SELECT extra_json FROM product_candidate WHERE candidate_id=?",
                (body.candidate_id,),
            ).fetchone()
            extra = {}
            if row and row["extra_json"]:
                try:
                    extra = json.loads(row["extra_json"])
                except (json.JSONDecodeError, TypeError):
                    extra = {}
            extra["listing"] = result.get("data")
            extra["listing_attempts"] = attempts
            conn.execute(
                "UPDATE product_candidate SET extra_json=? WHERE candidate_id=?",
                (json.dumps(extra, ensure_ascii=False), body.candidate_id),
            )
            conn.commit()
    except Exception as e:
        log.warning("listing.persist_failed", candidate_id=body.candidate_id, error=str(e))

    return ok(result)


# ─────────── Listing 导出（Markdown / 纯文本，可直接复制） ───────────
def _format_listing_markdown(cand_row: Dict[str, Any], listing: Dict[str, Any], profit: Optional[Dict[str, Any]]) -> str:
    """把 listing JSON 渲染成可粘贴的 Markdown。"""
    lines = []
    lines.append(f"# {cand_row.get('name_cn', '')} → Ozon 上架包")
    lines.append("")
    lines.append(f"- 候选 ID: `{cand_row.get('candidate_id')}`")
    lines.append(f"- 中文名: {cand_row.get('name_cn', '')}")
    lines.append(f"- 俄文名: {cand_row.get('name_ru', '')}")
    lines.append(f"- 类目 ID: `{cand_row.get('category_id', '')}`")
    lines.append("")

    lines.append("## 🇷🇺 主标题")
    lines.append("```")
    lines.append(listing.get("title_ru", ""))
    lines.append("```")
    lines.append(f"长度: {len(listing.get('title_ru', ''))} 字符")
    lines.append("")

    if listing.get("title_alt_ru"):
        lines.append("### 备选标题")
        for i, t in enumerate(listing["title_alt_ru"], 1):
            lines.append(f"{i}. {t}")
        lines.append("")

    if listing.get("keywords_ru"):
        lines.append(f"## 🔑 关键词 ({len(listing['keywords_ru'])})")
        lines.append(", ".join(listing["keywords_ru"]))
        lines.append("")

    if listing.get("bullet_points_ru"):
        lines.append("## 📌 五点卖点")
        for b in listing["bullet_points_ru"]:
            lines.append(f"- {b}")
        lines.append("")

    if listing.get("description_ru"):
        lines.append("## 📝 详情描述")
        lines.append(listing["description_ru"])
        lines.append("")

    if listing.get("image_brief"):
        lines.append(f"## 📸 图片 Brief ({len(listing['image_brief'])} 张)")
        for img in listing["image_brief"]:
            lines.append(f"### 图 {img.get('image_no', '?')} · {img.get('purpose', '')}")
            if img.get("scene_cn"):
                lines.append(f"**场景**：{img['scene_cn']}")
            if img.get("copy_ru"):
                lines.append(f"**图上文字**：`{img['copy_ru']}`")
            if img.get("design_note_cn"):
                lines.append(f"**设计要点**：{img['design_note_cn']}")
            lines.append("")

    if listing.get("pricing_advice"):
        pa = listing["pricing_advice"]
        lines.append("## 💵 定价建议")
        lines.append(f"- 锚定价: **{pa.get('anchor_price_rub', '?')}₽**")
        lines.append(f"- 促销价: **{pa.get('promo_price_rub', '?')}₽**")
        if pa.get("advice_cn"):
            lines.append(f"- 说明: {pa['advice_cn']}")
        lines.append("")

    if profit:
        lines.append("## 💰 利润测算")
        lines.append(f"- 售价 {profit.get('sell_price_rub')}₽ → 利润 ¥{profit.get('profit_cny')} ({(profit.get('profit_rate') or 0)*100:.1f}%) — **{profit.get('verdict')}**")
        if profit.get("cost_breakdown"):
            lines.append("- 成本拆解:")
            for k, v in profit["cost_breakdown"].items():
                lines.append(f"  - {k}: ¥{v}")
        lines.append("")

    return "\n".join(lines)


def _format_listing_text(listing: Dict[str, Any]) -> str:
    """纯俄语文本格式（最便于复制粘贴到 Ozon 后台对应字段）。"""
    parts = []
    parts.append("=== TITLE / Название ===")
    parts.append(listing.get("title_ru", ""))
    parts.append("")
    parts.append("=== KEYWORDS / Ключевые слова ===")
    parts.append(", ".join(listing.get("keywords_ru", [])))
    parts.append("")
    parts.append("=== BULLET POINTS / Преимущества ===")
    for b in listing.get("bullet_points_ru", []):
        parts.append(f"• {b}")
    parts.append("")
    parts.append("=== DESCRIPTION / Описание ===")
    parts.append(listing.get("description_ru", ""))
    return "\n".join(parts)


@app.get("/api/agents/listing/export/{candidate_id}")
def export_listing(
    candidate_id: str,
    format: str = Query("markdown", pattern="^(markdown|text|json)$"),
):
    """把候选的 listing 导出为可直接复制的格式：
       - markdown: 完整可读（含图片 brief、利润）
       - text:     纯俄语，分段标记 TITLE/KEYWORDS/... 便于贴 Ozon
       - json:     原始 JSON
    """
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM product_candidate WHERE candidate_id=?",
            (candidate_id,),
        ).fetchone()
    if not row:
        raise HTTPException(404, f"候选不存在: {candidate_id}")

    cand = dict(row)
    extra = {}
    if cand.get("extra_json"):
        try:
            extra = json.loads(cand["extra_json"])
        except Exception:
            pass

    listing = extra.get("listing") or {}
    if not listing:
        raise HTTPException(400, f"候选 {candidate_id} 尚未生成 listing。先调 /api/agents/listing")

    profit = extra.get("profit_result")

    if format == "json":
        return ok({"candidate_id": candidate_id, "listing": listing, "profit": profit})

    from fastapi.responses import PlainTextResponse
    if format == "markdown":
        content = _format_listing_markdown(cand, listing, profit)
        return PlainTextResponse(content, media_type="text/markdown; charset=utf-8")
    else:  # text
        content = _format_listing_text(listing)
        return PlainTextResponse(content, media_type="text/plain; charset=utf-8")


# ════════════════════════════════════════════════════════════════
# 6.8 ProfitCalculator（确定性服务，不走 LLM）
# ════════════════════════════════════════════════════════════════
@app.post("/api/services/profit")
def calc_profit(body: ProfitRequest):
    """利润计算（按俄罗斯 Ozon 跨境模型）。纯计算，无 LLM 调用。"""
    from services.profit_calculator import ProfitCalculator
    calc = ProfitCalculator()
    result = calc.calculate(
        purchase_price_cny=body.purchase_price_cny,
        sell_price_rub=body.sell_price_rub,
        weight_g=body.weight_g,
        commission_rate=body.commission_rate,
    )
    return ok(result.to_dict())


@app.post("/api/ops/retry-stuck-listings")
def retry_stuck_listings(
    platform: str = "OZON",
    limit: int = 10,
):
    """批量重试所有卡在 LISTING_PREPARING 状态的候选。
    会复用已有的 supplier_candidate 数据（不重新跑 sourcing），只重跑 listing。
    返回每个候选的重试结果。"""
    from agents.listing_agent import ListingAgent

    with get_db() as conn:
        stuck = conn.execute(
            "SELECT candidate_id, name_cn FROM product_candidate "
            "WHERE platform=? AND status='LISTING_PREPARING' "
            "ORDER BY updated_at DESC LIMIT ?",
            (platform, limit),
        ).fetchall()

    if not stuck:
        return ok({"retried": 0, "message": "无 LISTING_PREPARING 卡住的候选"})

    agent = ListingAgent(db_path=str(DB_PATH))
    results = []
    for row in stuck:
        cid = row["candidate_id"]
        try:
            listing = agent.generate(candidate_id=cid)
            success = listing.get("status") == "success"
            if success:
                # 更新候选状态到 READY_FOR_REVIEW
                with get_db() as conn:
                    existing_extra = conn.execute(
                        "SELECT extra_json FROM product_candidate WHERE candidate_id=?", (cid,)
                    ).fetchone()
                    merged = {}
                    if existing_extra and existing_extra[0]:
                        try:
                            merged = json.loads(existing_extra[0])
                        except json.JSONDecodeError:
                            pass
                    merged["listing"] = listing.get("data")
                    merged["listing_attempts"] = listing.get("attempts", [])
                    conn.execute(
                        "UPDATE product_candidate SET status='READY_FOR_REVIEW', "
                        "current_stage='listing', reason='批量重试成功', "
                        "extra_json=?, updated_at=CURRENT_TIMESTAMP WHERE candidate_id=?",
                        (json.dumps(merged, ensure_ascii=False, default=str), cid),
                    )
                    conn.commit()
            results.append({
                "candidate_id": cid,
                "name_cn": row["name_cn"],
                "status": "success" if success else "failed",
                "attempts": len(listing.get("attempts", [])),
                "error": listing.get("error", "")[:200] if not success else None,
            })
        except Exception as e:
            results.append({
                "candidate_id": cid,
                "name_cn": row["name_cn"],
                "status": "failed",
                "error": f"{type(e).__name__}: {e}"[:200],
            })

    success_count = sum(1 for r in results if r["status"] == "success")
    return ok({
        "retried": len(results),
        "success": success_count,
        "failed": len(results) - success_count,
        "details": results,
    })


@app.get("/api/dashboard/state-flow")
def dashboard_state_flow(platform: str = "OZON"):
    """候选商品状态机流转数据：
    - 各状态当前候选数
    - 状态间转移流量（用 daily_pipeline_run / orchestrator_job 历史推断）
    - 平均停留时间
    """
    with get_db() as conn:
        c = conn.cursor()

        # 1) 各状态当前数量
        rows = c.execute(
            "SELECT status, COUNT(*) AS n FROM product_candidate WHERE platform=? GROUP BY status",
            (platform,),
        ).fetchall()
        state_counts = {r["status"]: r["n"] for r in rows}

        # 2) 历史 orchestrator job 推断转移率
        # 每个 success 任务说明候选走完了完整链路 SELECTED → ... → READY_FOR_REVIEW
        # 通过 sourcing_task / candidate.status 变化估算各阶段失败率
        sourcing_stats = c.execute(
            """SELECT status, COUNT(*) AS n FROM sourcing_task GROUP BY status"""
        ).fetchall()
        sourcing_dist = {r["status"]: r["n"] for r in sourcing_stats}

        # 3) 平均 orchestrator 用时（从 started_at / finished_at 算）
        avg_dur = c.execute(
            """SELECT AVG((julianday(finished_at) - julianday(started_at)) * 86400) AS avg,
                       COUNT(*) AS n
               FROM orchestrator_job
               WHERE status='success' AND started_at IS NOT NULL AND finished_at IS NOT NULL"""
        ).fetchone()

        # 4) 候选随时间产出（按 source_type）
        source_dist = c.execute(
            """SELECT source_type, COUNT(*) AS n FROM product_candidate
               WHERE platform=? GROUP BY source_type""",
            (platform,),
        ).fetchall()

    # 计算转移率
    sourcing_total = sum(sourcing_dist.values()) or 1
    sourcing_success_rate = (sourcing_dist.get("success", 0) / sourcing_total) * 100

    # 状态机定义
    from agents.orchestrator import STATE_TRANSITIONS, TERMINAL_STATES

    return ok({
        "platform": platform,
        "state_counts": state_counts,
        "terminal_states": sorted(TERMINAL_STATES),
        "transitions": STATE_TRANSITIONS,
        "sourcing_success_rate": round(sourcing_success_rate, 1),
        "sourcing_distribution": sourcing_dist,
        "avg_orchestrator_seconds": round(avg_dur["avg"] or 0, 0),
        "completed_orchestrator_runs": avg_dur["n"] or 0,
        "candidate_sources": {r["source_type"] or "(空)": r["n"] for r in source_dist},
    })


@app.get("/api/dashboard/llm-usage")
def dashboard_llm_usage(days: int = 14):
    """LLM 用量统计（按 agent 类型、按日）。
    Ollama 本地推理虽然不收费，但 token 用量 = 算力消耗，跟踪有助于:
    - 评估硬件压力
    - 模型切换决策
    - 如果未来换云端 API（如 OpenAI / Claude）能立即看 $ 估算
    """
    with get_db() as conn:
        c = conn.cursor()

        # 1) 总览
        total = c.execute(
            """SELECT COUNT(*) AS calls,
                       SUM(CASE WHEN status='success' THEN 1 ELSE 0 END) AS success,
                       SUM(COALESCE(token_usage, 0)) AS tokens,
                       SUM(CASE WHEN date(created_at) >= date('now', ?) THEN 1 ELSE 0 END) AS calls_recent,
                       SUM(CASE WHEN date(created_at) >= date('now', ?) THEN COALESCE(token_usage,0) ELSE 0 END) AS tokens_recent
               FROM agent_report""",
            (f"-{days} days", f"-{days} days"),
        ).fetchone()

        # 2) 按 agent 类型
        by_type = c.execute(
            """SELECT report_type,
                       COUNT(*) AS calls,
                       SUM(CASE WHEN status='success' THEN 1 ELSE 0 END) AS success,
                       SUM(COALESCE(token_usage, 0)) AS tokens,
                       AVG(COALESCE(token_usage, 0)) AS avg_tokens
               FROM agent_report
               WHERE date(created_at) >= date('now', ?)
               GROUP BY report_type
               ORDER BY tokens DESC""",
            (f"-{days} days",),
        ).fetchall()

        # 3) 按日分布
        by_day = c.execute(
            """SELECT date(created_at) AS day,
                       COUNT(*) AS calls,
                       SUM(COALESCE(token_usage, 0)) AS tokens
               FROM agent_report
               WHERE date(created_at) >= date('now', ?)
               GROUP BY day
               ORDER BY day""",
            (f"-{days} days",),
        ).fetchall()

        # 4) 失败 Top 案例（最近 5 个 failed）
        failures = c.execute(
            """SELECT report_type, error_message, created_at
               FROM agent_report
               WHERE status='failed'
               ORDER BY id DESC LIMIT 10"""
        ).fetchall()

    # 成本估算（仅参考，按 1M tokens 单价；费率以各家官网为准）。
    # 当前 provider/model 动态取自配置，避免写死过时标签。
    total_tokens = total["tokens_recent"] or 0
    try:
        from agents.llm_config import load_config
        _cfg = load_config()
        _cur = f"{_cfg.provider}:{_cfg.model}"
        _is_local = _cfg.provider == "ollama"
    except Exception:
        _cur, _is_local = "未知", False
    if _is_local:
        _cur_label, _cur_cost = f"{_cur} (本地, 当前)", "免费"
    else:
        # deepseek-chat 约 $0.27/1M 输入（缓存未命中），仅作量级参考
        _cur_label = f"{_cur} (当前, 约 $0.27/1M)"
        _cur_cost = f"${total_tokens / 1_000_000 * 0.27:.4f}"
    cost_estimates = {
        _cur_label: _cur_cost,
        "OpenAI GPT-4o-mini ($0.15/1M)": f"${total_tokens / 1_000_000 * 0.15:.4f}",
        "OpenAI GPT-4o ($2.50/1M)": f"${total_tokens / 1_000_000 * 2.50:.4f}",
        "Claude Sonnet ($3/1M)": f"${total_tokens / 1_000_000 * 3.0:.4f}",
        "Claude Haiku ($0.80/1M)": f"${total_tokens / 1_000_000 * 0.80:.4f}",
    }

    return ok({
        "days": days,
        "total_calls": total["calls"] or 0,
        "total_success": total["success"] or 0,
        "total_tokens": total["tokens"] or 0,
        "recent_calls": total["calls_recent"] or 0,
        "recent_tokens": total["tokens_recent"] or 0,
        "by_agent_type": rows_to_dicts(by_type),
        "by_day": rows_to_dicts(by_day),
        "recent_failures": rows_to_dicts(failures),
        "cost_estimates": cost_estimates,
        "note": "Ollama 本地模型免费，估算仅供未来切换云端 API 时参考",
    })


@app.get("/api/dashboard/trends")
def dashboard_trends(
    platform: str = "OZON",
    days: int = 14,
    top_n: int = 10,
):
    """多日趋势数据。返回最近 N 天:
       - daily_market_summary: 每天的市场宏观指标（销售总额、平均增长、机会类目数）
       - top_categories_trend: Top N 增长类目的多日销售额时序
       - pipeline_runs: 流水线执行历史（用于"今天系统跑了什么"）
       - candidate_creation: 每天产出多少候选
    """
    with get_db() as conn:
        c = conn.cursor()

        # 1) 每天宏观指标
        daily_market = c.execute(
            """
            SELECT snapshot_date,
                   COUNT(*) AS total_categories,
                   SUM(revenue) AS total_revenue,
                   AVG(revenue_growth_rate) AS avg_growth,
                   AVG(return_rate) AS avg_return_rate,
                   SUM(CASE WHEN revenue_growth_rate >= 0.10 THEN 1 ELSE 0 END) AS high_growth_count,
                   SUM(CASE WHEN cross_border_share >= 0.30 THEN 1 ELSE 0 END) AS cross_friendly_count
            FROM category_daily
            WHERE platform=?
              AND snapshot_date >= date('now', ?)
            GROUP BY snapshot_date
            ORDER BY snapshot_date
            """,
            (platform, f"-{days} days"),
        ).fetchall()

        # 2) Top N 类目跨日销售额 trend（按最新一天 revenue 排）
        latest_date = c.execute(
            "SELECT MAX(snapshot_date) FROM category_daily WHERE platform=?",
            (platform,),
        ).fetchone()[0]

        top_cats_trend = []
        if latest_date:
            top_cat_ids = c.execute(
                "SELECT category_id, category_name FROM category_daily "
                "WHERE platform=? AND snapshot_date=? "
                "ORDER BY revenue DESC LIMIT ?",
                (platform, latest_date, top_n),
            ).fetchall()

            for cat in top_cat_ids:
                points = c.execute(
                    "SELECT snapshot_date, revenue, sales, revenue_growth_rate "
                    "FROM category_daily "
                    "WHERE platform=? AND category_id=? "
                    "  AND snapshot_date >= date('now', ?) "
                    "ORDER BY snapshot_date",
                    (platform, cat["category_id"], f"-{days} days"),
                ).fetchall()
                top_cats_trend.append({
                    "category_id": cat["category_id"],
                    "category_name": cat["category_name"],
                    "points": rows_to_dicts(points),
                })

        # 3) 流水线执行历史
        runs = c.execute(
            """SELECT run_id, triggered_by, status, started_at, duration_seconds,
                       import_status, score_status, selection_status, orchestrate_status,
                       date(started_at) AS day
               FROM daily_pipeline_run
               WHERE date(created_at) >= date('now', ?)
               ORDER BY id DESC
               LIMIT 50""",
            (f"-{days} days",),
        ).fetchall()

        # 4) 候选创建按日聚合
        cand_daily = c.execute(
            """SELECT date(created_at) AS day,
                       COUNT(*) AS total,
                       SUM(CASE WHEN status='READY_FOR_REVIEW' THEN 1 ELSE 0 END) AS ready,
                       SUM(CASE WHEN status='PROFIT_FAIL' THEN 1 ELSE 0 END) AS profit_fail,
                       SUM(CASE WHEN status='REJECTED' THEN 1 ELSE 0 END) AS rejected
               FROM product_candidate
               WHERE platform=?
                 AND date(created_at) >= date('now', ?)
               GROUP BY day
               ORDER BY day""",
            (platform, f"-{days} days"),
        ).fetchall()

        # 5) 每天 LLM 调用统计（agent_report）
        agent_daily = c.execute(
            """SELECT date(created_at) AS day,
                       report_type,
                       COUNT(*) AS calls,
                       SUM(CASE WHEN status='success' THEN 1 ELSE 0 END) AS success,
                       SUM(COALESCE(token_usage, 0)) AS tokens
               FROM agent_report
               WHERE date(created_at) >= date('now', ?)
               GROUP BY day, report_type
               ORDER BY day, report_type""",
            (f"-{days} days",),
        ).fetchall()

    return ok({
        "platform": platform,
        "days": days,
        "latest_snapshot": latest_date,
        "daily_market_summary": rows_to_dicts(daily_market),
        "top_categories_trend": top_cats_trend,
        "pipeline_runs": rows_to_dicts(runs),
        "candidate_creation": rows_to_dicts(cand_daily),
        "agent_calls": rows_to_dicts(agent_daily),
    })


@app.get("/api/services/exchange-rate")
def get_exchange_rate(force_refresh: bool = False):
    """获取 RUB → CNY 实时汇率（24h 缓存，多源 fallback）。
    force_refresh=true 强制重新拉取。"""
    from services.exchange_rate import get_rub_to_cny
    return ok(get_rub_to_cny(force_refresh=force_refresh))


# ════════════════════════════════════════════════════════════════
# 6.93 每日运营流水线（自动调度入口）
#   POST /api/ops/run-daily-pipeline   异步启动（立即返回 run_id）
#   GET  /api/ops/pipeline-runs        最近 N 次执行
#   GET  /api/ops/pipeline-runs/{id}   单次执行详情
# ════════════════════════════════════════════════════════════════
class PipelineRequest(BaseModel):
    platform: str = "OZON"
    do_import: bool = True
    do_score: bool = True
    do_selection: bool = True
    do_orchestrate: bool = False                # ⚠️ True 时全流程 30-40 分钟
    limit_pick: int = 5
    min_growth_rate: float = 0.10
    max_return_rate: float = 0.35
    only_cross_border: bool = False
    target_price_rub: float = 1290.0            # orchestrate 时使用
    max_orchestrate: int = 5                    # 最多 orchestrate 几个
    triggered_by: str = "api"


def _run_pipeline_job(req_dict: Dict[str, Any]):
    """BackgroundTasks 内执行 pipeline。"""
    from services.daily_pipeline import DailyPipeline
    pipeline = DailyPipeline(db_path=str(DB_PATH), platform=req_dict["platform"])
    try:
        pipeline.run(
            do_import=req_dict["do_import"],
            do_score=req_dict["do_score"],
            do_selection=req_dict["do_selection"],
            do_orchestrate=req_dict.get("do_orchestrate", False),
            selection_opts={
                "limit_pick": req_dict["limit_pick"],
                "min_growth_rate": req_dict["min_growth_rate"],
                "max_return_rate": req_dict["max_return_rate"],
                "only_cross_border": req_dict["only_cross_border"],
            },
            orchestrate_opts={
                "target_price_rub": req_dict.get("target_price_rub", 1290.0),
                "max_candidates": req_dict.get("max_orchestrate", 5),
            },
            triggered_by=req_dict["triggered_by"],
        )
    except Exception as e:
        print(f"[pipeline] BG 任务异常: {e}")


@app.post("/api/ops/run-daily-pipeline")
def run_daily_pipeline(body: PipelineRequest, bg: BackgroundTasks):
    """异步启动每日流水线 (Import → Score → Selection)。
    立即返回，前端轮询 /api/ops/pipeline-runs 看进度。
    完整跑约 30-60s（导入秒级 + 评分秒级 + 选品 LLM 30s）。"""
    _dispatch_job(
        bg,
        celery_task="run_pipeline_job_task",
        bg_func=_run_pipeline_job,
        args=(body.dict(),),
    )
    return ok({
        "status": "queued",
        "message": "流水线已后台启动，可通过 GET /api/ops/pipeline-runs 查最新执行",
        "executor": "celery" if _celery_on() else "background",
    })


@app.get("/api/ops/pipeline-runs")
def list_pipeline_runs(limit: int = 20, status: Optional[str] = None):
    """最近 N 次流水线执行。"""
    with get_db() as conn:
        sql = "SELECT * FROM daily_pipeline_run WHERE 1=1"
        params: List[Any] = []
        if status:
            sql += " AND status=?"
            params.append(status)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
    return ok(rows_to_dicts(rows))


@app.get("/api/ops/pipeline-runs/{run_id}")
def pipeline_run_detail(run_id: str):
    """单次执行详情（含各阶段 JSON 解析后的 summary）。"""
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM daily_pipeline_run WHERE run_id=?", (run_id,)
        ).fetchone()
    if not row:
        raise HTTPException(404, f"run 不存在: {run_id}")
    d = dict(row)
    # 解析 stage summaries
    for k in ("import_summary", "score_summary", "selection_summary", "orchestrate_summary"):
        if d.get(k):
            try:
                d[k.replace("_summary", "_data")] = json.loads(d[k])
            except Exception:
                pass
    return ok(d)


# ════════════════════════════════════════════════════════════════
# 6.95 每日运营总览（给运营回答"今天我该做什么"）
# ════════════════════════════════════════════════════════════════
@app.get("/api/dashboard/daily-ops")
def daily_ops_overview(platform: str = "OZON"):
    """聚合"今天的运营进度"，前端能直接展示成卡片：
    - 数据导入状态（今天有没有导 Seerfar CSV？）
    - 选品状态（今天有没有跑 ProductSelection？产出几个候选？）
    - 各候选当前阶段（流水线视图）
    - 异步任务汇总（running / failed）
    - 系统建议（next action）
    """
    today = date.today().isoformat()
    with get_db() as conn:
        c = conn.cursor()

        # ── 1) 今日 Seerfar 导入状态 ──
        today_imports = c.execute(
            "SELECT data_type, COUNT(*) AS files, SUM(row_count) AS rows "
            "FROM raw_import_file "
            "WHERE platform=? AND date(created_at)=? AND status='success' "
            "GROUP BY data_type",
            (platform, today),
        ).fetchall()
        import_summary = {r["data_type"]: {"files": r["files"], "rows": r["rows"]}
                          for r in today_imports}

        # ── 2) 最新一天的 category_daily 数据日期 ──
        latest_snapshot = c.execute(
            "SELECT MAX(snapshot_date) FROM category_daily WHERE platform=?",
            (platform,),
        ).fetchone()[0]

        # ── 3) 候选商品分阶段汇总 ──
        stage_counts = c.execute(
            """SELECT status, COUNT(*) AS n FROM product_candidate
               WHERE platform=? GROUP BY status""",
            (platform,),
        ).fetchall()
        candidates_by_status = {r["status"]: r["n"] for r in stage_counts}

        # ── 4) 今天创建的候选 ──
        today_candidates = c.execute(
            """SELECT candidate_id, name_cn, status, current_stage, updated_at
               FROM product_candidate
               WHERE platform=? AND date(created_at)=?
               ORDER BY id DESC""",
            (platform, today),
        ).fetchall()

        # ── 5) 异步任务汇总（最近 24h） ──
        job_stats = c.execute(
            """SELECT status, COUNT(*) AS n FROM orchestrator_job
               WHERE datetime(created_at) >= datetime('now', '-1 day')
               GROUP BY status"""
        ).fetchall()
        jobs_24h = {r["status"]: r["n"] for r in job_stats}

        # 当前正在跑的任务
        running_jobs = c.execute(
            """SELECT job_id, candidate_id, current_step, progress_pct
               FROM orchestrator_job WHERE status='running'
               ORDER BY id DESC LIMIT 10"""
        ).fetchall()

        # ── 6) 今天有 READY_FOR_REVIEW 的候选数（成果指标） ──
        ready_today = c.execute(
            """SELECT COUNT(*) FROM product_candidate
               WHERE platform=? AND status='READY_FOR_REVIEW'
                 AND date(updated_at)=?""",
            (platform, today),
        ).fetchone()[0]

    # ── 7) 系统建议（next_action） ──
    has_data_today = bool(import_summary)
    has_candidates_today = len(today_candidates) > 0
    running_count = len(running_jobs)

    if not has_data_today:
        next_action = {
            "step": 1,
            "title": "导入今日 Seerfar 数据",
            "cmd": "python import_seerfar.py",
            "or_api": "POST /api/import/auto-scan",
        }
    elif not has_candidates_today:
        next_action = {
            "step": 2,
            "title": "跑今日选品",
            "cmd": "curl -X POST /api/agents/product-selection ...",
            "or_api": "POST /api/agents/product-selection",
        }
    elif running_count > 0:
        next_action = {
            "step": 3,
            "title": f"等待 {running_count} 个任务跑完",
            "cmd": "python poll_job.py",
        }
    elif ready_today < len(today_candidates):
        pending = [c for c in today_candidates if c["status"] in ("SELECTED", "DISCOVERED")]
        next_action = {
            "step": 4,
            "title": f"对 {len(pending)} 个候选启动 orchestrator",
            "cmd": "curl -X POST /api/orchestrator/jobs/start ...",
        }
    else:
        next_action = {
            "step": 5,
            "title": "审核今日生成的上架包",
            "cmd": f"python view_candidate.py <candidate_id>",
        }

    # 实时汇率
    try:
        from services.exchange_rate import get_rub_to_cny
        fx = get_rub_to_cny()
    except Exception:
        fx = {"rate": 0.078, "source": "fallback"}

    return ok({
        "platform": platform,
        "today": today,
        "latest_data_snapshot": latest_snapshot,
        "data_status": {
            "imported_today": import_summary,
            "is_data_fresh": (latest_snapshot == today) if latest_snapshot else False,
        },
        "candidates": {
            "by_status": candidates_by_status,
            "today_created": rows_to_dicts(today_candidates),
            "ready_for_review_today": ready_today,
        },
        "jobs_24h": jobs_24h,
        "running_jobs": rows_to_dicts(running_jobs),
        "exchange_rate": fx,
        "next_action": next_action,
    })


# ════════════════════════════════════════════════════════════════
# 6.9 EcommerceOperatingAgent（阶段四：编排器）
# ════════════════════════════════════════════════════════════════
@app.post("/api/orchestrator/advance")
def orchestrator_advance(body: OrchestratorRequest):
    """推进一个候选商品一个状态。"""
    orch = EcommerceOperatingAgent(db_path=str(DB_PATH))
    return ok(orch.advance(body.candidate_id, target_price_rub=body.target_price_rub))


@app.post("/api/orchestrator/run-full")
def orchestrator_run_full(body: OrchestratorRequest):
    """连续推进直到候选进入终态。长时同步调用。"""
    orch = EcommerceOperatingAgent(db_path=str(DB_PATH))
    return ok(orch.run_full(
        body.candidate_id,
        target_price_rub=body.target_price_rub,
        max_steps=body.max_steps,
    ))


@app.get("/api/orchestrator/state-machine")
def orchestrator_states():
    """返回状态机定义，供前端绘图。"""
    from agents.orchestrator import STATE_TRANSITIONS, TERMINAL_STATES
    return ok({
        "transitions": STATE_TRANSITIONS,
        "terminal_states": sorted(TERMINAL_STATES),
    })


# ════════════════════════════════════════════════════════════════
# 6.7 Orchestrator 异步版（推荐生产用）
#   1) POST /api/orchestrator/jobs/start   → 立即返回 job_id
#   2) GET  /api/orchestrator/jobs/{job_id} → 轮询状态
#   3) GET  /api/orchestrator/jobs          → 列表
# ════════════════════════════════════════════════════════════════
import uuid as _uuid


def _run_orchestrator_job(job_id: str, candidate_id: str, target_price_rub: float, max_steps: int):
    """BackgroundTasks 后台执行体。"""

    def _update(**fields):
        cols = ", ".join(f"{k}=?" for k in fields)
        vals = list(fields.values()) + [job_id]
        with get_db() as conn:
            conn.execute(f"UPDATE orchestrator_job SET {cols} WHERE job_id=?", vals)
            conn.commit()

    def _report(step_name: str, pct: int):
        _update(current_step=step_name, progress_pct=pct)

    _update(status="running", started_at=datetime.now().isoformat(timespec="seconds"),
            current_step="启动", progress_pct=5)
    try:
        orch = EcommerceOperatingAgent(db_path=str(DB_PATH), progress_cb=_report)
        result = orch.run_full(
            candidate_id,
            target_price_rub=target_price_rub,
            max_steps=max_steps,
        )
        _update(
            status="success",
            progress_pct=100,
            current_step="完成",
            result_json=json.dumps(result, ensure_ascii=False, default=str),
            finished_at=datetime.now().isoformat(timespec="seconds"),
        )
    except Exception as e:
        import traceback
        _update(
            status="failed",
            current_step="异常终止",
            error_message=f"{type(e).__name__}: {e}\n{traceback.format_exc()[:1000]}",
            finished_at=datetime.now().isoformat(timespec="seconds"),
        )


@app.post("/api/orchestrator/jobs/start")
def orchestrator_job_start(body: OrchestratorRequest, bg: BackgroundTasks):
    """异步启动一次 run_full，立即返回 job_id。前端轮询 /jobs/{job_id} 查进度。
    幂等保护：同候选若已有 queued/running 任务，直接返回已有 job_id 不重复启动。"""
    with get_db() as conn:
        # 幂等检查
        existing = conn.execute(
            "SELECT job_id, status FROM orchestrator_job "
            "WHERE candidate_id=? AND status IN ('queued', 'running') "
            "ORDER BY id DESC LIMIT 1",
            (body.candidate_id,),
        ).fetchone()
        if existing:
            return ok({
                "job_id": existing["job_id"],
                "status": existing["status"],
                "poll_url": f"/api/orchestrator/jobs/{existing['job_id']}",
                "note": f"该候选已有进行中的任务，复用 {existing['job_id']}（不重复启动）",
            })

        job_id = f"job_{datetime.now().strftime('%Y%m%d')}_{_uuid.uuid4().hex[:8]}"
        conn.execute(
            """
            INSERT INTO orchestrator_job
              (job_id, candidate_id, mode, target_price_rub, status, current_step, progress_pct)
            VALUES (?, ?, 'run_full', ?, 'queued', '排队中', 0)
            """,
            (job_id, body.candidate_id, body.target_price_rub),
        )
        conn.commit()
    _dispatch_job(
        bg,
        celery_task="run_orchestrator_job_task",
        bg_func=_run_orchestrator_job,
        args=(job_id, body.candidate_id, body.target_price_rub, body.max_steps),
    )
    return ok({"job_id": job_id, "status": "queued",
               "poll_url": f"/api/orchestrator/jobs/{job_id}",
               "executor": "celery" if _celery_on() else "background"})


@app.get("/api/orchestrator/jobs/{job_id}")
def orchestrator_job_status(job_id: str):
    """查询异步任务状态。"""
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM orchestrator_job WHERE job_id=?", (job_id,)
        ).fetchone()
    if not row:
        raise HTTPException(404, f"job 不存在: {job_id}")
    d = dict(row)
    # result_json 解析回对象
    if d.get("result_json"):
        try:
            d["result"] = json.loads(d["result_json"])
            d["result_json"] = None  # 不重复返回
        except Exception:
            pass
    return ok(d)


@app.get("/api/orchestrator/jobs")
def orchestrator_jobs_list(
    candidate_id: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 30,
):
    """列出最近 N 条异步任务。"""
    with get_db() as conn:
        sql = "SELECT job_id, candidate_id, mode, status, current_step, progress_pct, started_at, finished_at, created_at, error_message FROM orchestrator_job WHERE 1=1"
        params: List[Any] = []
        if candidate_id:
            sql += " AND candidate_id=?"
            params.append(candidate_id)
        if status:
            sql += " AND status=?"
            params.append(status)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
    return ok(rows_to_dicts(rows))


@app.post("/api/orchestrator/jobs/{job_id}/cancel")
def orchestrator_job_cancel(job_id: str):
    """标记任务为 cancelled（后台已在跑的工作不会真停，但状态会标对）。"""
    with get_db() as conn:
        row = conn.execute(
            "SELECT status FROM orchestrator_job WHERE job_id=?", (job_id,)
        ).fetchone()
        if not row:
            raise HTTPException(404, f"job 不存在: {job_id}")
        if row["status"] in ("success", "failed", "cancelled"):
            return ok({"job_id": job_id, "status": row["status"], "note": "已是终态"})
        conn.execute(
            "UPDATE orchestrator_job SET status='cancelled', "
            "finished_at=CURRENT_TIMESTAMP WHERE job_id=?",
            (job_id,),
        )
        conn.commit()
    return ok({"job_id": job_id, "status": "cancelled"})


# ════════════════════════════════════════════════════════════════
# 7. Task Logs（同步任务、爬虫任务日志）
# ════════════════════════════════════════════════════════════════
@app.get("/api/tasks/logs")
def task_logs(limit: int = 100):
    """任务日志（爬虫、导入、AI 生成）。"""
    return ok({"logs": [], "message": "任务日志逻辑后填"})


# ════════════════════════════════════════════════════════════════
# 通知管理
# ════════════════════════════════════════════════════════════════
@app.get("/api/notify/status")
def notify_status():
    """查看通知渠道配置状态。"""
    from services.notifier import is_configured
    cfg = is_configured()
    return ok({
        "configured": cfg,
        "any_active": any(cfg.values()),
        "hint": "通过环境变量配置: DINGTALK_WEBHOOK / SMTP_HOST+SMTP_USER+SMTP_PASS+NOTIFY_TO",
    })


@app.post("/api/notify/test")
def notify_test():
    """发送测试通知，验证配置是否生效。"""
    from services.notifier import notify_test as _notify_test, is_configured
    cfg = is_configured()
    if not any(cfg.values()):
        raise HTTPException(400, "未配置任何通知渠道，请先设置环境变量")
    results = _notify_test()
    return ok({"results": results, "message": "测试通知已发送，请检查各渠道"})


# ════════════════════════════════════════════════════════════════
# Platform Config（多平台支持：OZON / WB）
# ════════════════════════════════════════════════════════════════
@app.get("/api/platforms")
def list_platforms():
    """返回系统支持的平台列表 + 每个平台的运营配置。

    前端可基于此动态生成平台切换器、提示用户平台差异等。
    """
    from services.platform_config import all_profiles
    import sqlite3
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT platform, level, COUNT(*) AS cnt "
            "FROM category_tree GROUP BY platform, level"
        ).fetchall()
    finally:
        conn.close()

    # 组装：每个平台下 L1/L2/L3 类目数
    stats: Dict[str, Dict[str, int]] = {}
    for r in rows:
        p = r["platform"]
        stats.setdefault(p, {"L1": 0, "L2": 0, "L3": 0, "total": 0})
        key = f"L{r['level']}"
        if key in stats[p]:
            stats[p][key] = r["cnt"]
        stats[p]["total"] += r["cnt"]

    profiles = []
    for prof in all_profiles():
        s = stats.get(prof.code, {})
        profiles.append({
            "code": prof.code,
            "display_name": prof.display_name,
            "display_name_zh": prof.display_name_zh,
            "fees": {
                "commission_rate": prof.commission_rate,
                "return_loss_rate": prof.return_loss_rate,
                "ad_reserve_rate": prof.ad_reserve_rate,
                "first_mile_per_kg_cny": prof.first_mile_per_kg_cny,
                "fx_loss_rate": prof.fx_loss_rate,
            },
            "listing_rules": {
                "title_max_chars": prof.title_max_chars,
                "title_recommend_chars": prof.title_recommend_chars,
                "bullet_count": prof.bullet_count,
                "image_count": prof.image_count,
                "rules": prof.listing_rules,
            },
            "prompt_traits": prof.prompt_traits,
            "category_count": s,
        })
    return ok({"platforms": profiles})


# ════════════════════════════════════════════════════════════════
# Entry
# ════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
