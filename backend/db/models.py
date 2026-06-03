# -*- coding: utf-8 -*-
"""SQLAlchemy Core 表定义 — schema 单一真源。

镜像 backend/init_schema.sql 的 21 张表, 1:1 对齐 (列名 / 类型 / 默认值 / 唯一约束 / 索引)。
含 5-28 通过 _migrate_add_column 加到 product_candidate 的 3 列 (sourcing_mode/mode_reason/mode_confidence)
和 daily_pipeline_run 的 2 列 (orchestrate_status/orchestrate_summary) —— 这里直接写进定义,
新库一次建全, 老库由 Alembic 增量迁移补上。

类型映射策略 (跨方言):
  SQLite REAL    → Float
  SQLite INTEGER → Integer
  SQLite TEXT    → Text
  时间默认值     → server_default=func.current_timestamp() (sqlite/pg 都认)
"""
from __future__ import annotations

from sqlalchemy import (
    Column,
    Float,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    func,
)

# 命名约定: 让 Alembic 自动生成的索引/约束名稳定可复现
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

metadata = MetaData(naming_convention=NAMING_CONVENTION)


def _ts():
    """TEXT DEFAULT CURRENT_TIMESTAMP 的跨方言等价。"""
    return Column("created_at", Text, server_default=func.current_timestamp())


# ────────────────────────── 1. category_tree ──────────────────────────
category_tree = Table(
    "category_tree", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("platform", Text, nullable=False),
    Column("category_id", Text, nullable=False),
    Column("parent_id", Text),
    Column("level", Integer, nullable=False),
    Column("cn_title", Text),
    Column("ru_title", Text),
    Column("en_title", Text),
    Column("path_id", Text),
    Column("path_cn", Text),
    Column("path_ru", Text),
    Column("children_count", Integer, server_default="0"),
    Column("cross_border_sellable", Integer, server_default="0"),
    Column("disabled", Integer, server_default="0"),
    Column("fbo_fee", Text),
    Column("fbs_fee", Text),
    Column("cb_fbp_fee_range", Text),
    Column("cb_rfbs_fee_range", Text),
    Column("created_at", Text, server_default=func.current_timestamp()),
    Column("updated_at", Text, server_default=func.current_timestamp()),
    UniqueConstraint("platform", "category_id", name="uq_category_tree_platform_cat"),
    Index("idx_tree_platform_level", "platform", "level"),
    Index("idx_tree_parent", "parent_id"),
    Index("idx_tree_cn_title", "cn_title"),
)

# ────────────────────────── 2. category_daily ──────────────────────────
category_daily = Table(
    "category_daily", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("platform", Text, nullable=False),
    Column("snapshot_date", Text, nullable=False),
    Column("category_id", Text),
    Column("category_name", Text, nullable=False),
    Column("sales_mode", Text),
    Column("revenue", Float),
    Column("revenue_growth_rate", Float),
    Column("cross_border_share", Float),
    Column("revenue_share", Float),
    Column("sales", Integer),
    Column("sales_growth_rate", Float),
    Column("avg_price", Float),
    Column("avg_revenue", Float),
    Column("avg_sales", Float),
    Column("rival_count", Integer),
    Column("product_count", Integer),
    Column("brand_count", Integer),
    Column("conversion_concentration", Float),
    Column("return_rate", Float),
    Column("avg_rating", Float),
    Column("avg_review_count", Float),
    Column("seasonality", Text),
    # 实际数据是文本 (如 "旺季 1.38"), 非纯数值; SQLite 容忍但 PG 会拒, 故定义为 Text
    Column("seasonality_coefficient", Text),
    Column("avg_weight", Float),
    Column("avg_volume", Float),
    Column("raw_file_id", Integer),
    Column("created_at", Text, server_default=func.current_timestamp()),
    UniqueConstraint("platform", "snapshot_date", "category_id",
                     name="uq_category_daily_pdc"),
    Index("idx_cd_platform_date", "platform", "snapshot_date"),
    Index("idx_cd_category", "category_id"),
    Index("idx_cd_revenue", "platform", "snapshot_date", "revenue"),
)

# ────────────────────────── 3. seller_top100_daily ──────────────────────────
seller_top100_daily = Table(
    "seller_top100_daily", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("platform", Text, nullable=False),
    Column("snapshot_date", Text, nullable=False),
    Column("category_id", Text, nullable=False),
    Column("rank_no", Integer),
    Column("main_image", Text),
    Column("title", Text),
    Column("detail_url", Text),
    Column("sku", Text),
    Column("brand", Text),
    Column("category_name", Text),
    Column("sales_mode", Text),
    Column("price", Float),
    Column("sales", Integer),
    Column("revenue", Float),
    Column("sales_growth_rate", Float),
    Column("revenue_growth_rate", Float),
    Column("gross_margin", Float),
    Column("impression_total", Integer),
    Column("exposure", Integer),
    Column("pdp_views", Integer),
    Column("add_to_cart_rate", Float),
    Column("order_conversion_rate", Float),
    Column("ad_cost_share", Float),
    Column("return_rate", Float),
    Column("lost_revenue", Float),
    Column("variant_count", Integer),
    Column("review_count", Integer),
    Column("rating", Float),
    Column("listed_at", Text),
    Column("weight", Float),
    Column("volume", Float),
    Column("shop", Text),
    Column("seller_type", Text),
    Column("shipping", Text),
    Column("qa_text", Text),
    Column("raw_file_id", Integer),
    Column("created_at", Text, server_default=func.current_timestamp()),
    Index("idx_top100_cat_date", "category_id", "snapshot_date"),
    Index("idx_top100_platform", "platform", "snapshot_date"),
    Index("idx_top100_brand", "brand"),
)

# ────────────────────────── 4. sku_keyword_daily ──────────────────────────
sku_keyword_daily = Table(
    "sku_keyword_daily", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("platform", Text, nullable=False),
    Column("snapshot_date", Text, nullable=False),
    Column("category_id", Text),
    Column("sku", Text),
    Column("keyword", Text, nullable=False),
    Column("related_products", Text),
    Column("exposure_share", Float),
    Column("conversion_share", Float),
    Column("cart_count", Integer),
    Column("cart_conversion_rate", Float),
    Column("monthly_search_heat", Integer),
    Column("monthly_search_growth", Float),
    Column("position_rank", Integer),
    Column("title_density", Float),
    Column("word_count", Integer),
    Column("keyword_type", Text),
    Column("product_count", Integer),
    Column("goods_count", Integer),
    Column("rival_count", Integer),
    Column("ad_competitor_count", Integer),
    Column("market_space", Float),
    Column("visibility", Float),
    Column("conversion_concentration", Float),
    Column("relative_rank", Integer),
    Column("competitor_avg_rank", Float),
    Column("related_product_count", Integer),
    Column("avg_ad_rank", Float),
    Column("ad_product_count", Integer),
    Column("return_rate", Float),
    Column("raw_file_id", Integer),
    Column("created_at", Text, server_default=func.current_timestamp()),
    Index("idx_sku_kw_sku", "sku", "snapshot_date"),
    Index("idx_sku_kw_cat", "category_id", "snapshot_date"),
    Index("idx_sku_kw_word", "keyword"),
)

# ────────────────────────── 5. category_keyword_daily ──────────────────────────
category_keyword_daily = Table(
    "category_keyword_daily", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("platform", Text, nullable=False),
    Column("snapshot_date", Text, nullable=False),
    Column("category_id", Text),
    Column("rank_no", Integer),
    Column("keyword", Text, nullable=False),
    Column("category_name", Text),
    Column("related_products", Text),
    Column("avg_price", Float),
    Column("sales", Integer),
    Column("revenue", Float),
    Column("monthly_search_heat", Integer),
    Column("monthly_search_growth", Float),
    Column("goods_count", Integer),
    Column("rival_count", Integer),
    Column("product_count", Integer),
    Column("review_count", Integer),
    Column("rating", Float),
    Column("market_space", Float),
    Column("visibility", Float),
    Column("conversion_concentration", Float),
    Column("return_rate", Float),
    Column("weight", Float),
    Column("volume", Float),
    Column("raw_file_id", Integer),
    Column("created_at", Text, server_default=func.current_timestamp()),
    Index("idx_catkw_cat", "category_id", "snapshot_date"),
    Index("idx_catkw_word", "keyword"),
)

# ────────────────────────── 6. analysis_category_score ──────────────────────────
analysis_category_score = Table(
    "analysis_category_score", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("platform", Text, nullable=False),
    Column("snapshot_date", Text, nullable=False),
    Column("category_id", Text, nullable=False),
    Column("growth_score", Float),
    Column("competition_score", Float),
    Column("profit_score", Float),
    Column("logistics_score", Float),
    Column("risk_score", Float),
    Column("opportunity_score", Float),
    Column("opportunity_level", Text),
    Column("tags", Text),
    Column("reason_json", Text),
    Column("created_at", Text, server_default=func.current_timestamp()),
    UniqueConstraint("platform", "snapshot_date", "category_id",
                     name="uq_analysis_score_pdc"),
    Index("idx_score_opp", "platform", "snapshot_date", "opportunity_score"),
)

# ────────────────────────── 7. category_pool ──────────────────────────
category_pool = Table(
    "category_pool", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("platform", Text, nullable=False),
    Column("category_id", Text, nullable=False),
    Column("pool_type", Text, nullable=False),
    Column("source", Text),
    Column("note", Text),
    Column("created_at", Text, server_default=func.current_timestamp()),
    Column("updated_at", Text, server_default=func.current_timestamp()),
    UniqueConstraint("platform", "category_id", "pool_type",
                     name="uq_category_pool_pcp"),
    Index("idx_pool_type", "platform", "pool_type"),
)

# ────────────────────────── 8. raw_import_file ──────────────────────────
raw_import_file = Table(
    "raw_import_file", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("file_name", Text),
    Column("file_path", Text),
    Column("file_hash", Text),
    Column("platform", Text),
    Column("data_type", Text),
    Column("snapshot_date", Text),
    Column("row_count", Integer),
    Column("status", Text),
    Column("error_message", Text),
    Column("created_at", Text, server_default=func.current_timestamp()),
    Index("idx_raw_status", "status"),
)

# ────────────────────────── 9. agent_report ──────────────────────────
agent_report = Table(
    "agent_report", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("report_type", Text, nullable=False),
    Column("platform", Text),
    Column("snapshot_date", Text),
    Column("category_id", Text),
    Column("title", Text),
    Column("content", Text),
    Column("input_json", Text),
    Column("output_json", Text),
    Column("model_name", Text),
    Column("token_usage", Integer),
    Column("status", Text),
    Column("error_message", Text),
    Column("created_at", Text, server_default=func.current_timestamp()),
)

# ────────────────────────── 10. data_availability ──────────────────────────
data_availability = Table(
    "data_availability", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("platform", Text, nullable=False),
    Column("snapshot_date", Text, nullable=False),
    Column("category_id", Text, nullable=False),
    Column("has_category_metric", Integer, server_default="0"),
    Column("has_competitor_data", Integer, server_default="0"),
    Column("has_keyword_data", Integer, server_default="0"),
    Column("has_agent_report", Integer, server_default="0"),
    Column("data_status", Text, server_default="empty"),
    Column("updated_at", Text, server_default=func.current_timestamp()),
    UniqueConstraint("platform", "snapshot_date", "category_id",
                     name="uq_data_availability_pdc"),
)

# ────────────────────────── 11. product_candidate ──────────────────────────
# 含 5-28 迁移列: sourcing_mode / mode_reason / mode_confidence
product_candidate = Table(
    "product_candidate", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("candidate_id", Text, nullable=False, unique=True),
    Column("platform", Text, nullable=False),
    Column("category_id", Text),
    Column("name_cn", Text),
    Column("name_ru", Text),
    Column("source_type", Text),
    Column("opportunity_score", Float),
    Column("risk_score", Float),
    Column("profit_score", Float),
    Column("final_score", Float),
    Column("status", Text, server_default="DISCOVERED"),
    Column("current_stage", Text, server_default="selection"),
    Column("sourcing_mode", Text),
    Column("mode_reason", Text),
    Column("mode_confidence", Float),
    Column("reason", Text),
    Column("extra_json", Text),
    Column("created_at", Text, server_default=func.current_timestamp()),
    Column("updated_at", Text, server_default=func.current_timestamp()),
    Index("idx_pc_status", "status"),
    Index("idx_pc_platform_cat", "platform", "category_id"),
    Index("idx_pc_sourcing_mode", "sourcing_mode"),
)

# ────────────────────────── 12. sourcing_task ──────────────────────────
sourcing_task = Table(
    "sourcing_task", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("task_id", Text, nullable=False, unique=True),
    Column("candidate_id", Text),
    Column("platform", Text),
    Column("product_name_cn", Text),
    Column("product_name_ru", Text),
    Column("target_category", Text),
    Column("target_price_rub", Float),
    Column("status", Text, server_default="running"),
    Column("current_step", Integer, server_default="0"),
    Column("total_steps", Integer),
    Column("final_decision", Text),
    Column("final_output_json", Text),
    Column("model_name", Text),
    Column("error_message", Text),
    Column("created_at", Text, server_default=func.current_timestamp()),
    Column("updated_at", Text, server_default=func.current_timestamp()),
    Index("idx_st_candidate", "candidate_id"),
    Index("idx_st_status", "status"),
)

# ────────────────────────── 13. sourcing_tool_call ──────────────────────────
sourcing_tool_call = Table(
    "sourcing_tool_call", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("task_id", Text, nullable=False),
    Column("step_index", Integer, nullable=False),
    Column("thought", Text),
    Column("action_name", Text),
    Column("action_input", Text),
    Column("observation", Text),
    Column("status", Text, server_default="success"),
    Column("duration_ms", Integer),
    Column("error_message", Text),
    Column("created_at", Text, server_default=func.current_timestamp()),
    Index("idx_stc_task", "task_id", "step_index"),
)

# ────────────────────────── 14. supplier_candidate ──────────────────────────
supplier_candidate = Table(
    "supplier_candidate", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("task_id", Text, nullable=False),
    Column("candidate_id", Text),
    Column("supplier_name", Text),
    Column("product_title", Text),
    Column("product_url", Text),
    Column("product_image", Text),
    Column("purchase_price_cny", Float),
    Column("moq", Integer),
    Column("location", Text),
    Column("supplier_years", Integer),
    Column("supplier_repurchase_rate", Float),
    Column("is_factory", Integer, server_default="0"),
    Column("similarity_score", Float),
    Column("supplier_score", Float),
    Column("profit_score", Float),
    Column("final_score", Float),
    Column("estimated_profit_rate", Float),
    Column("estimated_profit_cny", Float),
    Column("rank_no", Integer),
    Column("recommendation", Text),
    Column("risk_points", Text),
    Column("raw_json", Text),
    Column("status", Text, server_default="candidate"),
    Column("created_at", Text, server_default=func.current_timestamp()),
    Index("idx_sc_task", "task_id"),
    Index("idx_sc_candidate", "candidate_id"),
    Index("idx_sc_score", "final_score"),   # 原 schema 为 DESC, SQLite 双向扫描索引无差
)

# ────────────────────────── 15. orchestrator_job ──────────────────────────
orchestrator_job = Table(
    "orchestrator_job", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("job_id", Text, nullable=False, unique=True),
    Column("candidate_id", Text, nullable=False),
    Column("mode", Text, nullable=False),
    Column("target_price_rub", Float),
    Column("status", Text, server_default="queued"),
    Column("current_step", Text),
    Column("progress_pct", Integer, server_default="0"),
    Column("result_json", Text),
    Column("error_message", Text),
    Column("started_at", Text),
    Column("finished_at", Text),
    Column("created_at", Text, server_default=func.current_timestamp()),
    Index("idx_oj_candidate", "candidate_id"),
    Index("idx_oj_status", "status"),
)

# ────────────────────────── 16. daily_pipeline_run ──────────────────────────
# 含 5-28 迁移列: orchestrate_status / orchestrate_summary
daily_pipeline_run = Table(
    "daily_pipeline_run", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_id", Text, nullable=False, unique=True),
    Column("triggered_by", Text),
    Column("platform", Text, server_default="OZON"),
    Column("status", Text, server_default="running"),
    Column("import_status", Text),
    Column("import_summary", Text),
    Column("score_status", Text),
    Column("score_summary", Text),
    Column("selection_status", Text),
    Column("selection_summary", Text),
    Column("orchestrate_status", Text),
    Column("orchestrate_summary", Text),
    Column("started_at", Text),
    Column("finished_at", Text),
    Column("duration_seconds", Integer),
    Column("error_message", Text),
    Column("created_at", Text, server_default=func.current_timestamp()),
    Index("idx_dpr_status", "status"),
    Index("idx_dpr_started", "started_at"),   # 原 schema 为 DESC
)

# ────────────────────────── 17. candidate_feedback ──────────────────────────
candidate_feedback = Table(
    "candidate_feedback", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("candidate_id", Text, nullable=False),
    Column("predicted_score", Float),
    Column("predicted_grade", Text),
    Column("predicted_purchase_cny", Float),
    Column("predicted_sell_rub", Float),
    Column("predicted_profit_rate", Float),
    Column("predicted_return_rate", Float),
    Column("actual_purchase_cny", Float),
    Column("actual_sell_rub", Float),
    Column("actual_units_sold", Integer),
    Column("actual_revenue_rub", Float),
    Column("actual_return_rate", Float),
    Column("actual_profit_cny", Float),
    Column("actual_profit_rate", Float),
    Column("trial_started_at", Text),
    Column("trial_period_days", Integer),
    Column("outcome", Text, server_default="pending"),
    Column("notes", Text),
    Column("created_at", Text, server_default=func.current_timestamp()),
    Column("updated_at", Text, server_default=func.current_timestamp()),
    Index("idx_cf_candidate", "candidate_id"),
    Index("idx_cf_outcome", "outcome"),
)


# ────────────────────────── 18. app_user ──────────────────────────
app_user = Table(
    "app_user", metadata,
    Column("user_id", Text, primary_key=True),
    Column("email", Text, nullable=False, unique=True),
    Column("display", Text, nullable=False),
    Column("sso_sub", Text, unique=True),          # OIDC subject (后接 SSO 用)
    Column("is_active", Integer, server_default="1"),
    Column("created_at", Text, server_default=func.current_timestamp()),
)

# ────────────────────────── 19. app_role ──────────────────────────
app_role = Table(
    "app_role", metadata,
    Column("role_id", Text, primary_key=True),     # viewer/operator/approver/admin
    Column("name", Text, nullable=False),
    Column("permissions", Text, nullable=False),   # JSON array
    Column("created_at", Text, server_default=func.current_timestamp()),
)

# ────────────────────────── 20. app_user_role ──────────────────────────
app_user_role = Table(
    "app_user_role", metadata,
    Column("user_id", Text, nullable=False),
    Column("role_id", Text, nullable=False),
    UniqueConstraint("user_id", "role_id", name="uq_user_role"),
)

# ────────────────────────── 21. audit_log ──────────────────────────
audit_log = Table(
    "audit_log", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("user_id", Text),
    Column("action", Text, nullable=False),        # approve_listing / publish_ozon ...
    Column("resource", Text),                      # candidate_id / order_id
    Column("before_state", Text),                  # JSON
    Column("after_state", Text),                   # JSON
    Column("ip", Text),
    Column("request_id", Text),
    Column("created_at", Text, server_default=func.current_timestamp()),
    Index("idx_audit_user_time", "user_id", "created_at"),
    Index("idx_audit_action", "action"),
)


# ────────────────────────── 22. sales_order ──────────────────────────
sales_order = Table(
    "sales_order", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("order_id", Text, unique=True, nullable=False),  # ord_xxxx / Ozon posting_number
    Column("candidate_id", Text),                  # 关联 product_candidate.candidate_id
    Column("platform", Text, server_default="ozon"),
    Column("sku", Text),
    Column("qty", Integer, server_default="1"),
    Column("sell_price_rub", Float),
    Column("revenue_rub", Float),
    Column("fulfillment_mode", Text),              # CROSSBORDER_FBP / DOMESTIC_FBS
    Column("status", Text, server_default="NEW"),  # NEW/PROCURING/SHIPPED/DELIVERED/RETURNED/CANCELLED
    Column("warehouse", Text),
    Column("customer_region", Text),
    Column("ordered_at", Text),
    Column("note", Text),
    Column("extra_json", Text),
    Column("created_at", Text, server_default=func.current_timestamp()),
    Column("updated_at", Text, server_default=func.current_timestamp()),
    Index("idx_so_candidate", "candidate_id"),
    Index("idx_so_status", "status"),
)

# ────────────────────────── 23. shipment ──────────────────────────
shipment = Table(
    "shipment", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("shipment_id", Text, unique=True, nullable=False),  # shp_xxxx
    Column("order_id", Text, nullable=False),      # 关联 sales_order.order_id
    Column("carrier", Text),
    Column("tracking_no", Text),
    Column("status", Text, server_default="PENDING"),  # PENDING/IN_TRANSIT/DELIVERED/EXCEPTION
    Column("shipped_at", Text),
    Column("eta", Text),
    Column("delivered_at", Text),
    Column("cost_rub", Float),
    Column("note", Text),
    Column("created_at", Text, server_default=func.current_timestamp()),
    Column("updated_at", Text, server_default=func.current_timestamp()),
    Index("idx_shp_order", "order_id"),
    Index("idx_shp_status", "status"),
)

# ────────────────────────── 24. inventory_item ──────────────────────────
inventory_item = Table(
    "inventory_item", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("candidate_id", Text, nullable=False),  # 关联 product_candidate.candidate_id
    Column("sku", Text),
    Column("warehouse", Text, nullable=False),     # RU_MOSCOW / CN_TRANSIT ...
    Column("on_hand", Integer, server_default="0"),
    Column("reserved", Integer, server_default="0"),
    Column("reorder_point", Integer, server_default="0"),
    Column("reorder_qty", Integer, server_default="0"),
    Column("unit_cost_cny", Float),
    Column("note", Text),
    Column("created_at", Text, server_default=func.current_timestamp()),
    Column("updated_at", Text, server_default=func.current_timestamp()),
    UniqueConstraint("candidate_id", "warehouse", "sku", name="uq_inventory_item_candidate_id"),
    Index("idx_inv_candidate", "candidate_id"),
)


# ────────────────────────── 25. agent_memory ──────────────────────────
agent_memory = Table(
    "agent_memory", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("memory_id", Text, unique=True, nullable=False),  # mem_xxxx
    Column("scope", Text, nullable=False),         # global / category:x / candidate:x / supplier:x
    Column("mem_type", Text, nullable=False, server_default="fact"),  # fact/decision/outcome/preference
    Column("content", Text, nullable=False),
    Column("importance", Float, server_default="0.5"),
    Column("embedding", LargeBinary),              # 预留语义向量
    Column("source_run", Text),
    Column("use_count", Integer, server_default="0"),
    Column("last_used_at", Text),
    Column("expires_at", Text),
    Column("extra_json", Text),
    Column("created_at", Text, server_default=func.current_timestamp()),
    Column("updated_at", Text, server_default=func.current_timestamp()),
    Index("idx_mem_scope", "scope"),
    Index("idx_mem_type", "mem_type"),
    Index("idx_mem_scope_imp", "scope", "importance"),
)


# ────────────────────────── 26. ozon_publish_task ──────────────────────────
ozon_publish_task = Table(
    "ozon_publish_task", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("candidate_id", Text, nullable=False),  # 关联 product_candidate.candidate_id
    Column("offer_id", Text, nullable=False),      # 卖家侧 offer_id
    Column("task_id", Text),                       # Ozon import 返回 task_id
    Column("status", Text, server_default="PENDING"),  # PENDING/IMPORTING/PUBLISHED/FAILED
    Column("ozon_product_id", Text),
    Column("mode", Text, server_default="mock"),   # mock / real
    Column("error", Text),
    Column("payload_json", Text),
    Column("result_json", Text),
    Column("created_at", Text, server_default=func.current_timestamp()),
    Column("updated_at", Text, server_default=func.current_timestamp()),
    Index("idx_ozon_candidate", "candidate_id"),
    Index("idx_ozon_task", "task_id"),
)

# ────────────────────────── 27. decision_event ──────────────────────────
decision_event = Table(
    "decision_event", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("candidate_id", Text, nullable=False),
    Column("action", Text, nullable=False),        # accept / reject / defer
    Column("reason_raw", Text),
    Column("reason_category", Text),               # Phase 1 taxonomy
    Column("features_json", Text),                 # 决策时特征快照
    Column("category_id", Text),
    Column("decided_by", Text),
    Column("outcome_json", Text),                  # L2 回填
    Column("slate_id", Text),                      # OPE: 同批候选集
    Column("propensity", Float),                   # OPE: 展示概率（IPS/DR 加权）
    Column("is_exploration", Integer, server_default="0"),  # OPE: ε-greedy 探索标记
    Column("policy_version", Text),                # OPE: 策略版本
    Column("created_at", Text, server_default=func.current_timestamp()),
    Index("idx_de_candidate", "candidate_id"),
    Index("idx_de_action", "action"),
    Index("idx_de_category", "category_id"),
)


ALL_TABLES = [
    category_tree, category_daily, seller_top100_daily, sku_keyword_daily,
    category_keyword_daily, analysis_category_score, category_pool,
    raw_import_file, agent_report, data_availability, product_candidate,
    sourcing_task, sourcing_tool_call, supplier_candidate, orchestrator_job,
    daily_pipeline_run, candidate_feedback,
    app_user, app_role, app_user_role, audit_log,
    sales_order, shipment, inventory_item,
    agent_memory, ozon_publish_task, decision_event,
]
