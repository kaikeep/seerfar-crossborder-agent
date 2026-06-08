# 项目文件结构

> 截至 **2026-06-08** · Seerfar × 1688 × Ozon 跨境运营 Agent 系统的完整文件地图。
> 行数为近似值（不含空行过滤），用于快速定位代码；权威以仓库实际为准。
> 重要边界：`selection_data.js`、`categoryTree.txt`、`data/mapping/*` 是生成/数据资产，当前不完全受 Git 管理；Docker/CI 若要构建 Web 镜像，必须先生成、提交或改为挂载/下载。

## 总览

```
project2/  — 俄罗斯 Ozon/WB 跨境电商：选品 → 找货源 → 算利润 → 俄语 listing → 履约 → 补货
├─ 后端:  FastAPI <!--stat:endpoints-->126<!--/stat--> 端点 / <!--stat:tables-->27<!--/stat--> 表 / <!--stat:agents-->10<!--/stat--> Agent / <!--stat:services-->35<!--/stat--> 服务 / <!--stat:tests-->616<!--/stat--> 测试   (~<!--stat:py_kloc-->28.3<!--/stat-->k 行 Python)
├─ 前端:  4 个独立 HTML 看板（vanilla JS + Chart.js，无构建）
├─ 数据:  SQLite 主库 + 6 张 Seerfar CSV + 1.7 万条类目树
└─ 基建:  Docker / K8s / Prometheus / Celery / Alembic / CI（配置齐全，未上线）
```

**规模**：~28.3k 行 Python · 4 个 HTML 看板 · 21 份 Markdown 文档；根目录和 `data/` 下有若干较大的生成/数据文件。

**分层定位**：
- **固定代码层**（backend services/tools/db）：确定性业务动作——导入、评分、利润、履约、补货规则。
- **记忆 + 决策层**（agent_memory + planner + memory/decision service）：判断、偏好、复盘、自主调度。
- **入口层**（FastAPI + HTML 看板）：当前是 REST + 看板；OpenClaw 自然语言入口已正式立项但延后（见 [PROJECT.md](../PROJECT.md) §16 阶段十一）。

---

## 一、根目录 — 前端看板 + 顶层编排 + 文档

```
project2/
│  ── 📊 前端看板（4 个，纯静态 HTML；当前本机开发 API_BASE=localhost:8000，上线需改同源 /api）──
├─ dashboard.html              2915行 139KB  主看板：机会榜/风险榜/类目钻取（19 处 fetch）
├─ selection_dashboard.html     869行  41KB  选品漏斗看板（A/B/C/D 分级）
├─ react_replay.html           2805行 127KB  候选回放 + 实时流水线监控 + 运营反馈 Tab
├─ fulfillment_dashboard.html   411行  21KB  下半场运营看板：履约/补货/库存/记忆/偏好（5-30）
│  ── 看板数据（生成物）──
├─ selection_data.js           6.7MB        看板数据（build_selection_data 写出，单行压缩；gitignore，需生成/挂载）
│  ── 🔧 顶层脚本 ──
├─ build_selection_data.py      613行        CSV → 评分 → selection_data.js / category_scores.json
├─ extract_content.py           418行        Seerfar 抓取内容提取
├─ beast_gpu.py                 258行        GPU/批处理工具
├─ authorization_time.py         21行        token 时效检查小工具
├─ categoryTree.txt            10.4MB        OZON 原始类目树（导入源；当前未跟踪，需明确来源）
│  ── 📄 主文档 ──
├─ README.md                          一分钟上手 + 业务模型 + 数据流
├─ PROJECT.md                  1200+行  架构 / Agent 矩阵 / 数据库 / 路线图（最全）
├─ FEATURES.md                  900+行  完整功能清单（DB/API/前端逐条）
├─ DEV_GUIDE.md                 590行   开发者上手 + 11 步覆盖
├─ TESTING.md                   900+行  测试体系
│  ── ⚙️ 配置 ──
├─ pyproject.toml                     ruff / black / mypy / pytest 配置
├─ .pre-commit-config.yaml            pre-commit 钩子
├─ .env.example / .gitignore / .dockerignore
└─ .github/workflows/ci.yml           CI：pytest + ruff + alembic check + 构建镜像
```

---

## 二、backend/ — 核心后端

### 入口与基础设施
```
backend/
├─ main.py                2839行  FastAPI app + 多数端点（已从 3270 行拆出 core/routers）
├─ core.py                 125行  ⭐ 共享基建：路径/DB 连接/init_db/响应包(ok/fail)/异步分发
├─ routers/                       分域路由（app.include_router 挂载）
│  ├─ agents.py            ~320行  Agent 报告/分析/找货源/选品端点（/api/agents/*）
│  ├─ fulfillment.py       197行  履约+补货端点（订单/物流/库存/restock，Step 9/11）
│  ├─ memory.py            168行  记忆决策端点（memory/preferences/decision/plan）
│  └─ ozon.py              ~70行  Ozon 上架端点（publish/status/health，Step 8）
├─ init_schema.sql                26 张表 DDL（幂等，raw sqlite 启动路径）
├─ logging_config.py       97行  结构化 JSON 日志 + request_id
├─ metrics.py             149行  Prometheus /metrics
└─ alembic.ini                   Alembic 配置
```
> **重构进行中**：main.py 原 3270 行单文件已抽出 `core.py`（共享基建）+ `routers/`（履约/记忆决策两域，~25 端点）。其余域（dashboard/categories/agents/orchestrator…）暂留 main.py，可按同模式继续增量抽出。

### agents/ — 10 个 Agent + LLM 抽象（~3,700 行）
```
agents/
│  ── 基类与 LLM 客户端 ──
├─ base_agent.py           279行  固定流程基类（单次 LLM 调用 + USE_MEMORY 钩子）
├─ react_base_agent.py     438行  ReAct 循环基类（Thought→Action→Observation）
├─ ollama_client.py        430行  Ollama 客户端（指数退避 + 4 级 JSON 修复器）
├─ openai_client.py        101行  vLLM/OpenAI 兼容客户端
├─ fallback_client.py      105行  主/备 LLM 故障转移（DeepSeek 兜底）
├─ llm_config.py           149行  provider 解析（env 驱动）
├─ rate_limiter.py          81行  token bucket 限流
│  ── 业务 Agent · 固定分析（5）──
├─ category_diagnosis.py   177行  类目诊断
├─ market_brief.py         163行  每日市场简报
├─ category_strategy.py    175行  类目策略
├─ competitor_analysis.py  188行  竞品分析
├─ keyword_suggestion.py   132行  关键词建议
│  ── 决策 / ReAct / 生成 / 编排 / 可选规划 ──
├─ product_selection.py    304行  选品决策（USE_MEMORY=True，recall 全局偏好）
├─ sourcing_react.py       172行  1688 找货源（ReAct + 8 工具）
├─ listing_agent.py        589行  俄语商品卡两阶段生成（强制 5 图）
├─ orchestrator.py         610行  状态机编排（DISCOVERED→…→READY_FOR_REVIEW）
└─ planner.py              225行  ⭐ Planner 可选规划器（把现有 agent 包成工具自主调度）
```

### services/ — <!--stat:services-->35<!--/stat--> 个服务（~28.3k 行 Python 项目中的主要业务逻辑，可单测）
```
services/
│  ── 数据 / 评分 ──
├─ seerfar_importer.py     641行  6 种 CSV → DB（12 种字段解析器）
├─ category_scorer.py      398行  5 维加权机会分（A+/A/B/C/D）
├─ profit_calculator.py    344行  双平台费率利润测算
├─ common.py                28行  服务层共用 helper（connect/now_str/gen_id，消重）
├─ exchange_rate.py        168行  实时汇率 CNY↔RUB（带缓存）
├─ mode_advisor.py         291行  跨境/本土模式判定（Step 6）
├─ platform_config.py      130行  OZON/WB 平台费率配置
│  ── 流水线 / 通知 ──
├─ daily_pipeline.py       353行  Import→Score→Selection→Orchestrate 串联
├─ notifier.py             183行  钉钉/邮件通知
├─ image_gen.py            ~150行  ⭐ 生图接口（mock 默认 / OpenAI 可选；listing 5 图 brief→图）
├─ image_host.py           ~140行  ⭐ 图片公网托管（S3 兼容；图→公网 URL，Ozon 上架喂料口③）
├─ video_gen.py            ~110行  ⭐ 图片→轮播视频（ffmpeg 幻灯片→R2，提 Ozon 卡片质量分）
│  ── 反馈 / 记忆 / 决策 / 学习闭环 ──
├─ feedback_service.py     313行  预测 vs 实际对账 + 偏差归因分解（采购/退货/售价 vs 模型残差）
├─ scorer_calibrator.py    144行  评分权重校准提案（归因门控，只调模型残差那部分）
├─ memory_service.py       242行  长期记忆 recall/recall_multi/reflect（纯 SQL，记忆层）
├─ decision_service.py     135行  否决/偏好捕获 + 回读 propensity 戳（激活决策层）
├─ decision_insights.py    210行  决策画像 + 接受/拒绝特征对比（ML Phase 0/1）
├─ reflection.py           164行  反思引擎：决策→经验（强化/推翻/剪枝）
├─ exploration.py          153行  ε-greedy 探索 slate + propensity（OPE 地基，6-01）
├─ selection_coverage.py   110行  幸存者偏差体检 + ML 就绪度门闸（6-02）
├─ preference_model.py     ~260行  轻量偏好模型 logistic v1（decision_event → P(accept)）
├─ ope.py                  ~260行  离线反事实评估脚手架（IPS/SNIPS + propensity/reward 门闸）
│  ── 外部数据客户端 ──
├─ seerfar_client.py       138行  Seerfar Open API 客户端（SKU 反查/榜单/竞品）
├─ keyword_enrichment.py   137行  关键词扩展/富化
│  ── 履约 / 补货（下半场）──
├─ fulfillment_service.py  425行  订单/物流/库存 + 状态联动（Step 9）
├─ restock_advisor.py      199行  补货/淘汰决策 RESTOCK/HOLD/DISCONTINUE（Step 11）
├─ ozon_client.py          ~280行  ⭐ Ozon Seller API 客户端（import/info + 类目/属性发现，mock/real）
├─ ozon_discovery.py       ~230行  ⭐ 上架必填字段发现（类目树搜索→必填属性+字典取值）
├─ category_attr_spec.py   ~220行  Ozon 类目属性规格 + 必填字典属性保守补齐
├─ ozon_score_booster.py   ~210行  Ozon 内容评分反馈环：查短板→补属性→重提
└─ ozon_publisher.py       ~620行  listing→Ozon item（图/视频自动接入 + vat）+ 上架编排/轮询/评分联动
```
> **上架配套 CLI**：`backend/discover_ozon_category.py "品类"` —— 拿账号查某类目的 cat/type/必填属性/取值。

### tools/ · auth/ · db/ · tasks/ · migrations/
```
tools/
├─ tool_registry.py        152行  ReAct 工具注册器（Planner 复用）
└─ sourcing_tools.py       685行  8 个 1688 找货源工具（CSV 优先 + stub 回退）

auth/                              RBAC（AUTH_ENABLED 默认关）
├─ roles.py                 63行  4 内置角色 + 权限定义
├─ security.py             133行  鉴权 + 权限匹配（通配支持）
└─ audit.py                 50行  写操作审计

db/
├─ models.py               ~690行  ⭐ SQLAlchemy 27 表（schema 单一真源）
└─ engine.py                77行  引擎 + 会话工厂

migrations/                        Alembic
├─ env.py / script.py.mako
└─ versions/
   ├─ 0001_baseline.py             17 业务/数据表初始
   ├─ 0002_rbac.py                 RBAC 4 表
   ├─ 0003_fulfillment.py          履约 3 表（5-30）
   ├─ 0004_agent_memory.py         记忆 1 表（5-30）
   ├─ 0005_ozon_publish.py         Ozon 发布任务表
   ├─ 0006_decision_event.py       决策事件 / 反馈学习表
   └─ 0007_decision_ope_cols.py    决策 OPE/propensity 扩展列

> 本机复核备注：当前 SQLite 数据库版本可能停在 `0002_rbac`，而 Alembic head 是 `0007_decision_ope_cols`；`alembic check` 需要先统一本地库迁移状态。

tasks/                             Celery（有 Redis 走 Celery，否则回退 BackgroundTasks）
├─ celery_app.py / jobs.py
```

### tests/ — <!--stat:test_files-->55<!--/stat--> 文件 / <!--stat:tests-->616<!--/stat--> 测试（本机约 30-40s 全过）
```
tests/
├─ conftest.py                     sys.path 配置
│  ── 核心业务 ──
├─ test_profit_calculator.py       利润计算确定性逻辑
├─ test_category_scorer.py         类目机会分规则层
├─ test_similarity.py              商品相似度（LLM + n-gram）
├─ test_json_repair.py             LLM 输出 JSON 修复器
├─ test_platform_config.py         OZON/WB 多平台费率
├─ test_mode_advisor.py            跨境/本土模式判定
├─ test_feedback_service.py        运营反馈对账闭环
├─ test_scorer_calibrator.py       评分权重校准提案
├─ test_selection_scoring.py       build_selection_data 评分/解析
│  ── 基建 ──
├─ test_db_schema.py               schema 漂移守护（models ↔ init_schema.sql）
├─ test_auth_rbac.py               RBAC 鉴权 + 权限 + 审计
├─ test_cors_config.py             CORS 白名单 env 解析
├─ test_rate_limiter.py            LLM token bucket 限流
├─ test_llm_provider.py            LLM provider 工厂（Ollama/vLLM）
├─ test_deepseek_fallback.py       主/备 LLM 故障转移
├─ test_celery_tasks.py            Celery 任务层
├─ test_csv_fuzzy_match.py         类目名模糊匹配
│  ── 下半场 + 记忆决策（5-30 新增）──
├─ test_fulfillment.py             履约：订单/物流/库存 + 状态联动 + 扣库存
├─ test_memory.py                  长期记忆：recall/dedup/反馈反思
├─ test_planner.py                 PlannerAgent：工具层 + ReAct 闭环（脚本化 client）
├─ test_restock_advisor.py         补货/淘汰决策：RESTOCK/HOLD/DISCONTINUE
├─ test_decision_service.py        决策捕获 + 偏好：否决/采纳 + 选品 Agent recall
│  ── 选品学习闭环（6-01/6-02 新增）──
├─ test_exploration.py             ε-greedy slate + propensity（OPE 地基）
├─ test_reflection.py              反思引擎：强化/推翻/剪枝
├─ test_selection_memory_scope.py  选品多 scope recall（global + category）
├─ test_daily_pipeline_reflect.py  流水线反思 stage（反馈→记忆 + 决策→经验）
├─ test_daily_pipeline_explore.py  流水线探索 stage + propensity 端到端
├─ test_selection_coverage.py      幸存者偏差体检 + ML 就绪度门闸
└─ test_selection_pool.py          未入选观测池 + 探索 overlap
```

### backend 运维脚本 + 数据
```
backend/
├─ backup_db.py           176行  备份 / 恢复 / 验证
├─ daily_pipeline.py      171行  每日流水线 CLI
├─ seed_tree.py            96行  类目树导入
├─ import_seerfar.py       54行  CSV 一键导入 CLI
├─ cleanup_candidates.py  293行  候选清理
├─ poll_job.py            108行  异步任务轮询
├─ reset_candidate.py / view_candidate.py / view_suppliers.py / 2.py   调试脚本
├─ schedule_daily.bat            定时任务
├─ requirements.txt / requirements.in / requirements-dev.in
└─ data/
   ├─ seerfar.db                  主数据库（17073 类目 + 候选 + 供应商 + 履约 …）
   ├─ backups/seerfar_*.db        备份快照
   ├─ fx_cache.json               汇率缓存
   ├─ raw/1688_search/*.csv       6 份 1688 商品 CSV + _SCHEMA.md
   └─ seerfar_config/*.curl.txt   Seerfar 抓取 curl 模板
```

---

## 三、login/ — Seerfar 自动登录（Playwright）

```
login/
├─ seerfar_auto_login.py          ⭐ Playwright 自动登录 + token 持久化
├─ get_token.py / full_login.py / check_state.py / debug_login.py   登录链路变体
├─ run_seerfar_auto_login.bat     一键登录（含滑块人工拖拽）
├─ seerfar_state.json             浏览器登录态
├─ .secrets/                      token / authorization（gitignore）
├─ .env
└─ logs/debug/*.png/.html         登录超时调试快照
```

---

## 四、data/ — 项目级数据资产（根目录）

```
data/
│  （根级 seerfar.db 已删——是 0 字节 orphan；唯一权威库 = backend/data/seerfar.db）
├─ date_now/Seerfar-*.csv         6 张当日 CSV（Category/Market/Hashtag/Product/Brand/Shop）
├─ mapping/
│  ├─ seerfar_category_mapping.{csv,json}   类目映射
│  ├─ category_ids_*.txt/json               类目 ID 清单（全部/分级/跨境）
│  └─ category_scores.json                  评分回灌表（喂 dashboard 机会榜）
└─ snapshots/                     每日评分归档 + diff_latest.json
```

---

## 五、deploy/ — 企业级部署基建（配置齐全，未上线）

```
deploy/
├─ Dockerfile.api / Dockerfile.web        API / Web 镜像
├─ docker-compose.yml                     最小栈
├─ docker-compose.full.yml                全栈（PG/Redis/MinIO/Prometheus/Grafana/网关）
├─ k8s/                                    5 个 manifest（namespace/api/worker/web/migrate）
├─ monitoring/
│  ├─ prometheus.yml / alerts.yml          指标 + SLO 告警
│  └─ grafana/                             数据源 + 看板 provisioning
├─ nginx.conf / nginx-gateway.conf         反代 / 网关
└─ pgbouncer/                              连接池配置
```

---

## 六、docs/ · progress/ · scripts/

```
docs/
├─ OVERVIEW.md                       ⭐ 全景脊柱:定义/命题拆解/现状/限制/路线(先看这个)
├─ SELECTION_DASHBOARD.md     173行  选品漏斗看板专项
├─ DATA_SOURCES.md                   Seerfar 数据源字典
├─ IO_PORTS.md                       系统 I/O 口清单
└─ PROJECT_STRUCTURE.md              本文件

progress/                            每日开发日志（点对点快照，不回改）
├─ 2026-05-22 ~ 05-29.md
└─ 2026-05-30.md                     下半场 + 记忆决策层的完整记录

scripts/                             顶层编排
├─ daily_run.py                      每日一键（登录→导入→评分→快照→进度模板）
├─ new_progress.py                   起明日进度模板
├─ snapshot_diff.py                  评分归档 + 日 diff
├─ migrate_sqlite_to_pg.py           SQLite→PG 迁移桥
└─ backup_pg.sh                      PG 备份
```

---

## 七、数据流（文件视角）

```
Seerfar 后台
  │ login/seerfar_auto_login.py（Playwright 登录 + token）
  ▼
data/date_now/Seerfar-*.csv（6 张当日 CSV）
  │ build_selection_data.py
  ├─→ selection_data.js                  → selection_dashboard.html
  └─→ data/mapping/category_scores.json  → dashboard.html
       │ scripts/snapshot_diff.py
  data/snapshots/*.json + diff_latest.json
       │ backend 启动后：services/seerfar_importer.py
  backend/data/seerfar.db（26 表）
       │ agents 编排（orchestrator / planner）
  CategoryDiagnosis → ProductSelection → SourcingReAct → ProfitCalc → Listing
       │ status=READY_FOR_REVIEW
  履约层：sales_order / shipment / inventory_item → restock_advisor
       │ 记忆回路：decision_service / feedback_service → agent_memory → recall
  （人工复制 listing 到 Ozon 后台 — 当前能力到此，Step 8 待接 API）
```

---

## 八、读完后的关键观察

| 维度 | 现状 / 建议 |
|---|---|
| **代码集中度** | `main.py` 已从 3270 行拆到 2839 行（抽出 core.py + routers/ 两域）；剩余域可继续按 router 模式增量抽出。`sourcing_tools` 685 行、`db/models` 643 行仍偏大 |
| **双 SQLite** | ✅ 已解决（2026-06-04）：根 `data/seerfar.db` 是 0 字节 orphan，已删；唯一权威库 = `backend/data/seerfar.db` |
| **散落文件** | `backend/2.py` 是测试候选调试脚本（命名随意）；`backend/data/raw` 把数据混在代码目录 |
| **基建超前于业务** | deploy/ 的 Docker/K8s/监控配置齐全，但属"搭好架子没上线"，与单人自用现状不完全匹配 |
| **分层清晰（健康面）** | agents（决策）/ services（业务逻辑）/ tools（ReAct）/ db（schema 真源）边界明确，是项目最健康的部分；schema 双写由 `test_db_schema.py` 守护不漂移 |
| **业务链状态** | 上半场（选品→商品卡）闭环；下半场表格级履约 + 补货决策 + 记忆决策层已建；唯一硬阻塞是 **Step 8 Ozon 上架 API（卡凭证）** |
