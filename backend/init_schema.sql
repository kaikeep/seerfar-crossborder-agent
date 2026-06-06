-- ════════════════════════════════════════════════════════════════
--  Seerfar Dashboard SQLite Schema
--  字段名严格对应 Seerfar 平台导出 CSV 列名
-- ════════════════════════════════════════════════════════════════

-- ────────────────────────────────────────
-- 1. 类目树（来自 categoryTree.txt 解析后入库）
-- ────────────────────────────────────────
CREATE TABLE IF NOT EXISTS category_tree (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,                    -- OZON / WB
    category_id TEXT NOT NULL,
    parent_id TEXT,
    level INTEGER NOT NULL,                    -- 1/2/3
    cn_title TEXT,
    ru_title TEXT,
    en_title TEXT,
    path_id TEXT,                              -- 15621031 > 200000933 > ...
    path_cn TEXT,                              -- 服装 > 婴幼儿服饰 > 套装
    path_ru TEXT,
    children_count INTEGER DEFAULT 0,
    cross_border_sellable INTEGER DEFAULT 0,   -- 0/1
    disabled INTEGER DEFAULT 0,
    fbo_fee TEXT,
    fbs_fee TEXT,
    cb_fbp_fee_range TEXT,
    cb_rfbs_fee_range TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(platform, category_id)
);

CREATE INDEX IF NOT EXISTS idx_tree_platform_level ON category_tree(platform, level);
CREATE INDEX IF NOT EXISTS idx_tree_parent ON category_tree(parent_id);
CREATE INDEX IF NOT EXISTS idx_tree_cn_title ON category_tree(cn_title);


-- ────────────────────────────────────────
-- 2. category_daily 类目每日快照
-- 对应 Seerfar 「热销类目选品」导出 CSV
--
-- CSV 列名映射：
--   类目          → category_name
--   销售方式      → sales_mode
--   销售额        → revenue
--   销售额增长率  → revenue_growth_rate
--   跨境商品份额  → cross_border_share
--   销售额占比    → revenue_share
--   销量          → sales
--   销量增长率    → sales_growth_rate
--   平均价格      → avg_price
--   平均销售额    → avg_revenue
--   平均销量      → avg_sales
--   竞对数        → rival_count
--   竞品数        → product_count
--   品牌数量      → brand_count
--   转换集中度    → conversion_concentration
--   退货取消率    → return_rate
--   平均评分      → avg_rating
--   平均评论数    → avg_review_count
--   季节性        → seasonality
--   季节性系数    → seasonality_coefficient
--   平均重量      → avg_weight
--   平均体积      → avg_volume
-- ────────────────────────────────────────
-- ⚠️ 名实提醒：每行实为【近 30 天滚动聚合值】(销售额上亿/销量数十万)，不是单日；
--    snapshot_date = 抓取日，非数据日。任何"当日 × 30"式计算会错 30 倍。评分用相对排名无碍。
CREATE TABLE IF NOT EXISTS category_daily (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    snapshot_date TEXT NOT NULL,               -- YYYY-MM-DD
    category_id TEXT,                          -- 关联 category_tree
    category_name TEXT NOT NULL,
    sales_mode TEXT,
    revenue REAL,
    revenue_growth_rate REAL,
    cross_border_share REAL,
    revenue_share REAL,
    sales INTEGER,
    sales_growth_rate REAL,
    avg_price REAL,
    avg_revenue REAL,
    avg_sales REAL,
    rival_count INTEGER,
    product_count INTEGER,
    brand_count INTEGER,
    conversion_concentration REAL,
    return_rate REAL,
    avg_rating REAL,
    avg_review_count REAL,
    seasonality TEXT,
    seasonality_coefficient TEXT,             -- 实际含文本如 "旺季 1.38", 非纯数值
    avg_weight REAL,
    avg_volume REAL,
    raw_file_id INTEGER,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(platform, snapshot_date, category_id)
);

CREATE INDEX IF NOT EXISTS idx_cd_platform_date ON category_daily(platform, snapshot_date);
CREATE INDEX IF NOT EXISTS idx_cd_category ON category_daily(category_id);
CREATE INDEX IF NOT EXISTS idx_cd_revenue ON category_daily(platform, snapshot_date, revenue);


-- ────────────────────────────────────────
-- 3. seller_top100_daily Top100 商品/商家
-- 对应 Seerfar 类目详情页"100"链接导出的 CSV
--
-- CSV 列名映射：
--   排名          → rank_no
--   主图          → main_image
--   标题          → title
--   详情页地址    → detail_url
--   SKU           → sku
--   品牌          → brand
--   类目          → category_name
--   销售方式      → sales_mode
--   售价          → price
--   销量          → sales
--   销售额        → revenue
--   销量增长率    → sales_growth_rate
--   销售额增长率  → revenue_growth_rate
--   毛利率        → gross_margin
--   展示总数      → impression_total
--   曝光量        → exposure
--   产品卡浏览量  → pdp_views
--   加购率        → add_to_cart_rate
--   订单转化率    → order_conversion_rate
--   广告费用份额  → ad_cost_share
--   退货取消率    → return_rate
--   错失销售额    → lost_revenue
--   变体数        → variant_count
--   评论数        → review_count
--   评分          → rating
--   上架时间      → listed_at
--   重量          → weight
--   体积          → volume
--   店铺          → shop
--   卖家类型      → seller_type
--   配送方式      → shipping
--   Q&A           → qa_text
-- ────────────────────────────────────────
-- ⚠️ 名实提醒：表名像"店铺榜"，实为【商品 SKU 榜】(sku/title/detail_url/单品销量)，
--    每行带 category_id，是连接"类目分析↔真实单品"的桥。数值同为 30 天聚合。
CREATE TABLE IF NOT EXISTS seller_top100_daily (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    snapshot_date TEXT NOT NULL,
    category_id TEXT NOT NULL,
    rank_no INTEGER,
    main_image TEXT,
    title TEXT,
    detail_url TEXT,
    sku TEXT,
    brand TEXT,
    category_name TEXT,
    sales_mode TEXT,
    price REAL,
    sales INTEGER,
    revenue REAL,
    sales_growth_rate REAL,
    revenue_growth_rate REAL,
    gross_margin REAL,
    impression_total INTEGER,
    exposure INTEGER,
    pdp_views INTEGER,
    add_to_cart_rate REAL,
    order_conversion_rate REAL,
    ad_cost_share REAL,
    return_rate REAL,
    lost_revenue REAL,
    variant_count INTEGER,
    review_count INTEGER,
    rating REAL,
    listed_at TEXT,
    weight REAL,
    volume REAL,
    shop TEXT,
    seller_type TEXT,
    shipping TEXT,
    qa_text TEXT,
    raw_file_id INTEGER,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_top100_cat_date ON seller_top100_daily(category_id, snapshot_date);
CREATE INDEX IF NOT EXISTS idx_top100_platform ON seller_top100_daily(platform, snapshot_date);
CREATE INDEX IF NOT EXISTS idx_top100_brand ON seller_top100_daily(brand);


-- ────────────────────────────────────────
-- 4. sku_keyword_daily SKU 级关键词
-- 对应 Seerfar 「关键词反查」导出的 SKU 详细字段
--
-- CSV 列名映射：
--   关键词              → keyword
--   关键词相关产品      → related_products (JSON)
--   曝光贡献率          → exposure_share
--   转化贡献率          → conversion_share
--   加购数              → cart_count
--   加购转化率          → cart_conversion_rate
--   月搜热度            → monthly_search_heat
--   月搜增长            → monthly_search_growth
--   位置排名            → position_rank
--   标题密度            → title_density
--   字数                → word_count
--   类型                → keyword_type
--   竞品数              → product_count
--   商品数              → goods_count
--   竞对数              → rival_count
--   广告竞品数          → ad_competitor_count
--   市场空间            → market_space
--   商品可见度          → visibility
--   转化集中度          → conversion_concentration
--   相对排名            → relative_rank
--   竞品平均排名        → competitor_avg_rank
--   关联商品数          → related_product_count
--   平均广告排名        → avg_ad_rank
--   广告商品数          → ad_product_count
--   退货取消率          → return_rate
-- ────────────────────────────────────────
CREATE TABLE IF NOT EXISTS sku_keyword_daily (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    snapshot_date TEXT NOT NULL,
    category_id TEXT,
    sku TEXT,
    keyword TEXT NOT NULL,
    related_products TEXT,
    exposure_share REAL,
    conversion_share REAL,
    cart_count INTEGER,
    cart_conversion_rate REAL,
    monthly_search_heat INTEGER,
    monthly_search_growth REAL,
    position_rank INTEGER,
    title_density REAL,
    word_count INTEGER,
    keyword_type TEXT,
    product_count INTEGER,
    goods_count INTEGER,
    rival_count INTEGER,
    ad_competitor_count INTEGER,
    market_space REAL,
    visibility REAL,
    conversion_concentration REAL,
    relative_rank INTEGER,
    competitor_avg_rank REAL,
    related_product_count INTEGER,
    avg_ad_rank REAL,
    ad_product_count INTEGER,
    return_rate REAL,
    raw_file_id INTEGER,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_sku_kw_sku ON sku_keyword_daily(sku, snapshot_date);
CREATE INDEX IF NOT EXISTS idx_sku_kw_cat ON sku_keyword_daily(category_id, snapshot_date);
CREATE INDEX IF NOT EXISTS idx_sku_kw_word ON sku_keyword_daily(keyword);


-- ────────────────────────────────────────
-- 5. category_keyword_daily 类目热度词榜
-- 对应 Seerfar 「关键词挖掘 / 类目热度词」导出
--
-- CSV 列名映射：
--   排名                → rank_no
--   关键词              → keyword
--   类目                → category_name
--   关键词相关产品(前10条) → related_products
--   平均价格            → avg_price
--   销量                → sales
--   销售额              → revenue
--   月搜热度            → monthly_search_heat
--   月搜增长            → monthly_search_growth
--   商品数              → goods_count
--   竞对数              → rival_count
--   竞品数              → product_count
--   评论数              → review_count
--   评分                → rating
--   市场空间            → market_space
--   商品可见度          → visibility
--   转化集中度          → conversion_concentration
--   退货取消率          → return_rate
--   重量                → weight
--   体积                → volume
-- ────────────────────────────────────────
CREATE TABLE IF NOT EXISTS category_keyword_daily (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    snapshot_date TEXT NOT NULL,
    category_id TEXT,
    rank_no INTEGER,
    keyword TEXT NOT NULL,
    category_name TEXT,
    related_products TEXT,
    avg_price REAL,
    sales INTEGER,
    revenue REAL,
    monthly_search_heat INTEGER,
    monthly_search_growth REAL,
    goods_count INTEGER,
    rival_count INTEGER,
    product_count INTEGER,
    review_count INTEGER,
    rating REAL,
    market_space REAL,
    visibility REAL,
    conversion_concentration REAL,
    return_rate REAL,
    weight REAL,
    volume REAL,
    raw_file_id INTEGER,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_catkw_cat ON category_keyword_daily(category_id, snapshot_date);
CREATE INDEX IF NOT EXISTS idx_catkw_word ON category_keyword_daily(keyword);


-- ────────────────────────────────────────
-- 6. analysis_category_score 评分结果（规则层计算）
-- ────────────────────────────────────────
CREATE TABLE IF NOT EXISTS analysis_category_score (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    snapshot_date TEXT NOT NULL,
    category_id TEXT NOT NULL,
    growth_score REAL,
    competition_score REAL,
    profit_score REAL,
    logistics_score REAL,
    risk_score REAL,
    opportunity_score REAL,
    opportunity_level TEXT,                   -- A+ / A / B / C / D
    tags TEXT,                                -- JSON array
    reason_json TEXT,                         -- JSON 解释
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(platform, snapshot_date, category_id)
);

CREATE INDEX IF NOT EXISTS idx_score_opp ON analysis_category_score(platform, snapshot_date, opportunity_score);


-- ────────────────────────────────────────
-- 7. category_pool 测品池 / 观察池 / 避坑池
-- ────────────────────────────────────────
CREATE TABLE IF NOT EXISTS category_pool (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    category_id TEXT NOT NULL,
    pool_type TEXT NOT NULL,                  -- test / watch / premium / avoid
    source TEXT,                              -- dashboard / manual / batch
    note TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(platform, category_id, pool_type)
);

CREATE INDEX IF NOT EXISTS idx_pool_type ON category_pool(platform, pool_type);


-- ────────────────────────────────────────
-- 8. raw_import_file 导入文件记录
-- ────────────────────────────────────────
CREATE TABLE IF NOT EXISTS raw_import_file (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_name TEXT,
    file_path TEXT,
    file_hash TEXT,
    platform TEXT,
    data_type TEXT,                           -- category_daily / seller_top100 / sku_keyword / category_keyword / category_tree
    snapshot_date TEXT,
    row_count INTEGER,
    status TEXT,                              -- success / partial / failed
    error_message TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_raw_status ON raw_import_file(status);


-- ────────────────────────────────────────
-- 9. agent_report Agent 输出报告
-- ────────────────────────────────────────
CREATE TABLE IF NOT EXISTS agent_report (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_type TEXT NOT NULL,                -- market_brief / category_diagnosis / competitor / keyword / strategy
    platform TEXT,
    snapshot_date TEXT,
    category_id TEXT,
    title TEXT,
    content TEXT,
    input_json TEXT,
    output_json TEXT,
    model_name TEXT,
    token_usage INTEGER,
    status TEXT,
    error_message TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);


-- ────────────────────────────────────────
-- 10. data_availability 数据可用性（前端空状态判断）
-- ────────────────────────────────────────
CREATE TABLE IF NOT EXISTS data_availability (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    snapshot_date TEXT NOT NULL,
    category_id TEXT NOT NULL,
    has_category_metric INTEGER DEFAULT 0,
    has_competitor_data INTEGER DEFAULT 0,
    has_keyword_data INTEGER DEFAULT 0,
    has_agent_report INTEGER DEFAULT 0,
    data_status TEXT DEFAULT 'empty',         -- real / partial / demo / empty / error
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(platform, snapshot_date, category_id)
);


-- ════════════════════════════════════════════════════════════════
-- 阶段三：ReAct 找货源 Agent 相关表
-- ════════════════════════════════════════════════════════════════

-- ────────────────────────────────────────
-- 11. product_candidate 商品候选主表（贯穿选品→采购→上架全流程）
-- ────────────────────────────────────────
CREATE TABLE IF NOT EXISTS product_candidate (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id TEXT UNIQUE NOT NULL,         -- 业务 ID，cand_xxxx
    platform TEXT NOT NULL,
    category_id TEXT,
    name_cn TEXT,
    name_ru TEXT,
    source_type TEXT,                          -- product_selection / manual / sourcing_back
    opportunity_score REAL,
    risk_score REAL,
    profit_score REAL,
    final_score REAL,
    status TEXT DEFAULT 'DISCOVERED',          -- 见 22 节状态机
    current_stage TEXT DEFAULT 'selection',    -- selection / sourcing / profit / listing / launched
    sourcing_mode TEXT,                        -- CROSSBORDER_FBP / DOMESTIC_FBS / UNDECIDED (mode_advisor 输出)
    mode_reason TEXT,                          -- 模式建议的人类可读理由
    mode_confidence REAL,                      -- 模式建议置信度 0-1
    reason TEXT,
    extra_json TEXT,                           -- 自由扩展字段
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_pc_status ON product_candidate(status);
CREATE INDEX IF NOT EXISTS idx_pc_platform_cat ON product_candidate(platform, category_id);
-- idx_pc_sourcing_mode: 依赖 sourcing_mode 列,放在 main.py 迁移完该列后建立(否则旧库 executescript 会报 no such column)


-- ────────────────────────────────────────
-- 12. sourcing_task 找货源任务（一次 ReAct 调用 = 一个 task）
-- ────────────────────────────────────────
CREATE TABLE IF NOT EXISTS sourcing_task (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT UNIQUE NOT NULL,              -- src_YYYYMMDD_xxx
    candidate_id TEXT,                         -- 关联 product_candidate
    platform TEXT,
    product_name_cn TEXT,
    product_name_ru TEXT,
    target_category TEXT,
    target_price_rub REAL,
    status TEXT DEFAULT 'running',             -- running / success / failed / max_steps_exceeded
    current_step INTEGER DEFAULT 0,
    total_steps INTEGER,
    final_decision TEXT,
    final_output_json TEXT,                    -- ReAct 最终 Final Answer
    model_name TEXT,
    error_message TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_st_candidate ON sourcing_task(candidate_id);
CREATE INDEX IF NOT EXISTS idx_st_status ON sourcing_task(status);


-- ────────────────────────────────────────
-- 13. sourcing_tool_call ReAct 每一步的工具调用日志
-- 这是 ReAct 系统最关键的可追溯表
-- ────────────────────────────────────────
CREATE TABLE IF NOT EXISTS sourcing_tool_call (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,                     -- 关联 sourcing_task.task_id
    step_index INTEGER NOT NULL,
    thought TEXT,                              -- LLM 的推理过程
    action_name TEXT,                          -- 调了哪个工具
    action_input TEXT,                         -- 工具入参 JSON
    observation TEXT,                          -- 工具返回结果（截断后）
    status TEXT DEFAULT 'success',             -- success / failed / parsing_error
    duration_ms INTEGER,
    error_message TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_stc_task ON sourcing_tool_call(task_id, step_index);


-- ────────────────────────────────────────
-- 14. supplier_candidate 候选供应商（ReAct 找到的货源）
-- ────────────────────────────────────────
CREATE TABLE IF NOT EXISTS supplier_candidate (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    candidate_id TEXT,                         -- 关联 product_candidate
    supplier_name TEXT,
    product_title TEXT,
    product_url TEXT,
    product_image TEXT,
    purchase_price_cny REAL,
    moq INTEGER,                               -- 最小起订量
    location TEXT,                             -- 发货地
    supplier_years INTEGER,
    supplier_repurchase_rate REAL,
    is_factory INTEGER DEFAULT 0,              -- 是否源头工厂
    similarity_score REAL,                     -- 与目标商品相似度 0-1
    supplier_score REAL,                       -- 供应商综合分 0-100
    profit_score REAL,                         -- 利润评分
    final_score REAL,                          -- 综合排序分
    estimated_profit_rate REAL,                -- 预估毛利率
    estimated_profit_cny REAL,
    rank_no INTEGER,                           -- ReAct 给出的排名
    recommendation TEXT,                       -- 推荐理由
    risk_points TEXT,                          -- JSON array
    raw_json TEXT,                             -- 原始数据
    status TEXT DEFAULT 'candidate',           -- candidate / shortlisted / sampled / rejected
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_sc_task ON supplier_candidate(task_id);
CREATE INDEX IF NOT EXISTS idx_sc_candidate ON supplier_candidate(candidate_id);
CREATE INDEX IF NOT EXISTS idx_sc_score ON supplier_candidate(final_score DESC);


-- ────────────────────────────────────────
-- 15. orchestrator_job 异步任务跟踪
--    用于 run_full / advance 的后台执行，前端轮询查状态
-- ────────────────────────────────────────
CREATE TABLE IF NOT EXISTS orchestrator_job (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT UNIQUE NOT NULL,                -- job_YYYYMMDD_xxxxxxxx
    candidate_id TEXT NOT NULL,
    mode TEXT NOT NULL,                         -- 'advance' / 'run_full'
    target_price_rub REAL,
    status TEXT DEFAULT 'queued',               -- queued / running / success / failed / cancelled
    current_step TEXT,                          -- 人类可读的当前进度，比如 "调用 SourcingReAct"
    progress_pct INTEGER DEFAULT 0,             -- 0-100
    result_json TEXT,                           -- 完成时存最终结果
    error_message TEXT,
    started_at TEXT,
    finished_at TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_oj_candidate ON orchestrator_job(candidate_id);
CREATE INDEX IF NOT EXISTS idx_oj_status ON orchestrator_job(status);


-- ────────────────────────────────────────
-- 16. daily_pipeline_run 每日运营流水线执行记录
--    每次跑 import → score → selection 串联流程都落一行
-- ────────────────────────────────────────
CREATE TABLE IF NOT EXISTS daily_pipeline_run (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT UNIQUE NOT NULL,                 -- run_YYYYMMDD_HHMMSS
    triggered_by TEXT,                           -- cron / api / cli / frontend
    platform TEXT DEFAULT 'OZON',
    status TEXT DEFAULT 'running',               -- running / success / partial / failed
    -- 各阶段结果
    import_status TEXT,                          -- 'skipped'/'success'/'failed'
    import_summary TEXT,                         -- JSON: {files: N, rows: M}
    score_status TEXT,
    score_summary TEXT,                          -- JSON: {scored_count, level_distribution}
    selection_status TEXT,
    selection_summary TEXT,                      -- JSON: {candidates_saved: [ids]}
    orchestrate_status TEXT,                     -- 'skipped'/'success'/'failed'
    orchestrate_summary TEXT,                    -- JSON: {ready_for_review_count, details}
    -- 时间 / 错误
    started_at TEXT,
    finished_at TEXT,
    duration_seconds INTEGER,
    error_message TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_dpr_status ON daily_pipeline_run(status);
CREATE INDEX IF NOT EXISTS idx_dpr_started ON daily_pipeline_run(started_at DESC);


-- ────────────────────────────────────────
-- 17. candidate_feedback 运营反馈闭环
--     A 级候选打样后回写实际成本/成交/退货,用于反向校准评分模型
--     一个 candidate 可有多条记录(不同 trial 批次)
-- ────────────────────────────────────────
CREATE TABLE IF NOT EXISTS candidate_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id TEXT NOT NULL,                  -- 关联 product_candidate.candidate_id
    -- 预测值快照(录入时点从 candidate / supplier_candidate 拷过来,锁住对账基线)
    predicted_score REAL,                        -- opportunity_score
    predicted_grade TEXT,                        -- A+/A/B/C/D
    predicted_purchase_cny REAL,
    predicted_sell_rub REAL,
    predicted_profit_rate REAL,
    predicted_return_rate REAL,                  -- 取类目均值
    -- 实际值
    actual_purchase_cny REAL,
    actual_sell_rub REAL,
    actual_units_sold INTEGER,
    actual_revenue_rub REAL,
    actual_return_rate REAL,
    actual_profit_cny REAL,
    actual_profit_rate REAL,
    -- 元信息
    trial_started_at TEXT,                       -- 打样日期
    trial_period_days INTEGER,                   -- 观察天数
    outcome TEXT DEFAULT 'pending',              -- pending / success / fail / paused
    notes TEXT,                                  -- 运营备注
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_cf_candidate ON candidate_feedback(candidate_id);
CREATE INDEX IF NOT EXISTS idx_cf_outcome ON candidate_feedback(outcome);


-- ════════════════════════════════════════════════════════════════
-- 阶段 C：鉴权与审计 (RBAC)
-- ════════════════════════════════════════════════════════════════

-- 18. app_user 用户
CREATE TABLE IF NOT EXISTS app_user (
    user_id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    display TEXT NOT NULL,
    sso_sub TEXT UNIQUE,                          -- OIDC subject
    is_active INTEGER DEFAULT 1,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- 19. app_role 角色 (viewer/operator/approver/admin)
CREATE TABLE IF NOT EXISTS app_role (
    role_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    permissions TEXT NOT NULL,                    -- JSON array
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- 20. app_user_role 用户-角色关联
CREATE TABLE IF NOT EXISTS app_user_role (
    user_id TEXT NOT NULL,
    role_id TEXT NOT NULL,
    UNIQUE(user_id, role_id)
);

-- 21. audit_log 操作审计 (所有写操作)
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT,
    action TEXT NOT NULL,
    resource TEXT,
    before_state TEXT,
    after_state TEXT,
    ip TEXT,
    request_id TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_audit_user_time ON audit_log(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_log(action);


-- ════════════════════════════════════════════════════════════════
-- 履约层（Step 9）：销售订单 / 物流跟踪 / 本土仓库存
-- 当前手工录入；将来 Ozon Seller API 到位后自动回填。
-- ════════════════════════════════════════════════════════════════

-- 22. sales_order 销售订单（Ozon 客户单，跨境=每单触发采购，本土=扣库存）
CREATE TABLE IF NOT EXISTS sales_order (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT UNIQUE NOT NULL,             -- 业务 ID ord_xxxx（或 Ozon posting_number）
    candidate_id TEXT,                         -- 关联 product_candidate.candidate_id（可空，允许杂单）
    platform TEXT DEFAULT 'ozon',
    sku TEXT,
    qty INTEGER DEFAULT 1,
    sell_price_rub REAL,                        -- 单价
    revenue_rub REAL,                          -- 订单金额（qty*price，录入时算好）
    fulfillment_mode TEXT,                     -- CROSSBORDER_FBP / DOMESTIC_FBS
    status TEXT DEFAULT 'NEW',                 -- NEW/PROCURING/SHIPPED/DELIVERED/RETURNED/CANCELLED
    warehouse TEXT,                            -- 本土单从哪个仓发
    customer_region TEXT,
    ordered_at TEXT,                           -- 下单时间
    note TEXT,
    extra_json TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_so_candidate ON sales_order(candidate_id);
CREATE INDEX IF NOT EXISTS idx_so_status ON sales_order(status);

-- 23. shipment 物流跟踪（一个订单可有多个包裹）
CREATE TABLE IF NOT EXISTS shipment (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shipment_id TEXT UNIQUE NOT NULL,          -- 业务 ID shp_xxxx
    order_id TEXT NOT NULL,                     -- 关联 sales_order.order_id
    carrier TEXT,                              -- 承运商
    tracking_no TEXT,
    status TEXT DEFAULT 'PENDING',             -- PENDING/IN_TRANSIT/DELIVERED/EXCEPTION
    shipped_at TEXT,
    eta TEXT,                                  -- 预计送达
    delivered_at TEXT,
    cost_rub REAL,                             -- 物流费
    note TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_shp_order ON shipment(order_id);
CREATE INDEX IF NOT EXISTS idx_shp_status ON shipment(status);

-- 24. inventory_item 本土仓库存（本土模式核心，低于 reorder_point 触发补货）
CREATE TABLE IF NOT EXISTS inventory_item (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id TEXT NOT NULL,                -- 关联 product_candidate.candidate_id
    sku TEXT,                                  -- Ozon SKU / 本地 SKU
    warehouse TEXT NOT NULL,                    -- 仓库标识，如 RU_MOSCOW / CN_TRANSIT
    on_hand INTEGER DEFAULT 0,                 -- 当前在库
    reserved INTEGER DEFAULT 0,                -- 已占用（待发）
    reorder_point INTEGER DEFAULT 0,           -- 补货水位
    reorder_qty INTEGER DEFAULT 0,             -- 建议补货量
    unit_cost_cny REAL,                        -- 单位采购成本
    note TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(candidate_id, warehouse, sku)
);

CREATE INDEX IF NOT EXISTS idx_inv_candidate ON inventory_item(candidate_id);


-- ════════════════════════════════════════════════════════════════
-- Agent 记忆层：长期记忆（跨任务/跨天的事实/决策/结果/偏好）
-- 与 agent_report（只写日志）不同：本表的记忆会被 recall 回喂进 prompt。
-- ════════════════════════════════════════════════════════════════

-- 25. agent_memory 长期记忆（recall 按 scope 过滤 + importance×recency 排序）
CREATE TABLE IF NOT EXISTS agent_memory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_id TEXT UNIQUE NOT NULL,            -- 业务 ID mem_xxxx
    scope TEXT NOT NULL,                        -- 'global' / 'category:123' / 'candidate:cand_x' / 'supplier:xxx'
    mem_type TEXT NOT NULL DEFAULT 'fact',     -- fact / decision / outcome / preference
    content TEXT NOT NULL,                      -- 记忆正文（人类可读）
    importance REAL DEFAULT 0.5,               -- 0-1，recall 排序权重
    embedding BLOB,                            -- 预留：语义检索向量（第4层填，现为空）
    source_run TEXT,                           -- 哪个 agent/任务写的（report_type/task_id）
    use_count INTEGER DEFAULT 0,               -- 被 recall 命中次数
    last_used_at TEXT,
    expires_at TEXT,                           -- 可选过期时间，NULL=永久
    extra_json TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_mem_scope ON agent_memory(scope);
CREATE INDEX IF NOT EXISTS idx_mem_type ON agent_memory(mem_type);
CREATE INDEX IF NOT EXISTS idx_mem_scope_imp ON agent_memory(scope, importance);


-- ════════════════════════════════════════════════════════════════
-- Step 8：Ozon 上架（Seller API 接入）
-- 每次发起上架记一条 task，轮询 import/info 更新状态 + 拿到 ozon product_id。
-- mode=mock 时为模拟（无凭证），real 时为真实 Ozon API。
-- ════════════════════════════════════════════════════════════════

-- 26. ozon_publish_task 上架任务跟踪
CREATE TABLE IF NOT EXISTS ozon_publish_task (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id TEXT NOT NULL,                -- 关联 product_candidate.candidate_id
    offer_id TEXT NOT NULL,                     -- 卖家侧商品编码（提交给 Ozon 的 offer_id）
    task_id TEXT,                              -- Ozon /v3/product/import 返回的 task_id
    status TEXT DEFAULT 'PENDING',             -- PENDING/IMPORTING/PUBLISHED/FAILED
    ozon_product_id TEXT,                       -- 成功后 Ozon 分配的 product_id
    mode TEXT DEFAULT 'mock',                   -- mock / real
    error TEXT,
    payload_json TEXT,                         -- 提交给 Ozon 的完整 item（审计/重放）
    result_json TEXT,                          -- import/info 返回原文
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_ozon_candidate ON ozon_publish_task(candidate_id);
CREATE INDEX IF NOT EXISTS idx_ozon_task ON ozon_publish_task(task_id);


-- ════════════════════════════════════════════════════════════════
-- ML 数据资产：决策事件（Phase 0）
-- 每次运营拍板落一条 append-only 事件，关键是 features_json —— 决策那一刻的
-- 特征快照（绝不用当前值回算，避免标签泄漏/漂移）。
-- 偏好学习用 action+features（现在就有）；销量归因等 L2 把 outcome_json 填上再训。
-- 与 agent_memory(decision) 并存：那是给 LLM recall 的文本，这是给 ML 的结构化样本。
-- ════════════════════════════════════════════════════════════════

-- 27. decision_event 决策事件（ML 训练样本）
CREATE TABLE IF NOT EXISTS decision_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id TEXT NOT NULL,
    action TEXT NOT NULL,                      -- accept / reject / defer
    reason_raw TEXT,                           -- 运营原文理由
    reason_category TEXT,                      -- 归类后（Phase 1 taxonomy；可空，可批量回填）
    features_json TEXT,                        -- ⭐ 决策时特征快照（JSON）
    category_id TEXT,                          -- 冗余出来便于按类目聚合
    decided_by TEXT,                           -- 运营 user_id
    outcome_json TEXT,                         -- L2 接通后回填真实成交（现为空）
    -- ── OPE 地基（支点二）：这些只能在决策时记，事后补不回来 ──
    slate_id TEXT,                             -- 同批一起展示给运营的候选集 ID（pairwise LTR 用）
    propensity REAL,                           -- 该候选被当时策略"展示"的概率（IPS/DR 反事实加权用）
    is_exploration INTEGER DEFAULT 0,          -- 1=ε-greedy 探索强制留的（制造 overlap）
    policy_version TEXT,                       -- 当时的选品策略/模型版本
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_de_candidate ON decision_event(candidate_id);
CREATE INDEX IF NOT EXISTS idx_de_action ON decision_event(action);
CREATE INDEX IF NOT EXISTS idx_de_category ON decision_event(category_id);
