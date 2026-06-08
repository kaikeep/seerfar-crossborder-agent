# Seerfar 跨境选品看板 — 开发文档（修订版）

> 平台：俄罗斯 Ozon / Wildberries  
> 版本：v1.3
> 最后更新：2026-06-08
>
> 2026-06-08 复核：本机后端测试可用 `C:\Users\yunchen12\miniconda3\envs\pycharm_project\python.exe` 跑通；系统 `py` 是空的 3.14，不要用于本项目。生产部署前必须处理 Web 生成资产、前端 `API_BASE`、写接口鉴权、SQLite/Postgres 统一、图片托管依赖。架构口径：规则型工作流是主干，LLM 只作为部分节点能力。

---

## 目录

1. [项目概述](#1-项目概述)
2. [技术栈](#2-技术栈)
3. [目录结构](#3-目录结构)
4. [数据库设计](#4-数据库设计)
5. [API 端点总览](#5-api-端点总览)
6. [Agent 模块](#6-agent-模块)
7. [数据流全链路](#7-数据流全链路)
8. [启动与部署](#8-启动与部署)
9. [当前完成状态](#9-当前完成状态)
10. [开发路线图](#10-开发路线图)
11. [前端接入指引](#11-前端接入指引)
12. [常见问题](#12-常见问题)

---

## 1. 项目概述

本项目是一个面向**俄罗斯跨境电商运营团队**的选品决策看板，核心功能：

- **类目市场分析**：接入 Seerfar 平台抓取的数据，展示 OZON/WB 17,073 个类目的销售额、增长率、跨境份额、退货风险等指标
- **机会评分引擎**：规则层自动计算每个类目的机会分（0-100）和风险分，按 A+/A/B/C/D 分级
- **测品池管理**：将类目标记为测试/观察/避坑池，支持批量操作
- **LLM 诊断报告**：接入本地 Ollama（qwen3）或云端 LLM，自动生成选品诊断、竞品分析、关键词建议

---

## 2. 技术栈

| 层级 | 技术 | 版本要求 |
|------|------|---------|
| 后端框架 | FastAPI | ≥ 0.100 |
| 数据库 | SQLite | 内置，无需安装 |
| ORM 层 | 原生 sqlite3 | — |
| 数据校验 | Pydantic v2 | ≥ 2.0 |
| 服务器 | Uvicorn | ≥ 0.22 |
| LLM 本地推理 | Ollama + qwen3 | 本地部署 |
| 前端 | 原生 HTML + JS | 无框架依赖 |
| Python 版本 | CPython | ≥ 3.10 |

---

## 3. 目录结构

```
project2/
├── DEV_GUIDE.md              # 本文档
├── dashboard.html            # 主看板前端
├── ozone_dashboard.html      # Ozon 专用看板（备用）
├── categoryTree.txt          # 原始类目树文本（Seerfar 导出）
├── extract_content.py        # 类目树提取脚本
├── beast_gpu.py              # GPU 辅助工具（预留）
├── authorization_time.py     # 授权时间工具
│
├── data/
│   ├── seerfar.db            # SQLite 主数据库（根目录备份）
│   └── mapping/
│       ├── seerfar_category_mapping.csv    # 类目 ID ↔ 名称映射表
│       ├── seerfar_category_mapping.json
│       ├── category_ids_all.txt
│       ├── category_ids_by_level.json
│       ├── category_ids_crossborder.txt    # 仅跨境可售类目
│       └── seerfar_category_mapping_stats.json
│
├── backend/
│   ├── main.py               # FastAPI 入口 + 所有 API 路由
│   ├── init_schema.sql       # 10 张表的 DDL（幂等）
│   ├── seed_tree.py          # 从 categoryTree.txt 导入类目树
│   ├── requirements.txt
│   ├── README.md             # 后端快速上手（精简版）
│   ├── data/
│   │   ├── seerfar.db        # SQLite 运行数据库
│   │   └── raw/              # 原始 CSV 导入暂存目录
│   └── agents/
│       ├── __init__.py
│       ├── base_agent.py     # Agent 基类（Ollama 调用、缓存、入库）
│       ├── category_diagnosis.py  # 类目诊断 Agent
│       └── ollama_client.py  # Ollama HTTP 客户端
│
└── progress/                 # 开发进度日志（按日期命名）
    └── 2026-05-22.md
```

---

## 4. 数据库设计

数据库路径：`backend/data/seerfar.db`  
初始化：启动时自动执行 `init_schema.sql`（全部 `CREATE TABLE IF NOT EXISTS`，幂等安全）

### 4.1 表关系一览

```
category_tree  ←──── category_daily          (platform + category_id + snapshot_date)
      │         ←──── seller_top100_daily
      │         ←──── sku_keyword_daily
      │         ←──── category_keyword_daily
      │         ←──── analysis_category_score
      │         ←──── category_pool
      └──────── ←──── data_availability

raw_import_file  （记录每次 CSV 导入的元信息）
agent_report     （记录 LLM 生成的报告）
```

### 4.2 各表说明

| # | 表名 | 主键/唯一键 | 数据来源 | 状态 |
|---|------|-----------|---------|------|
| 1 | `category_tree` | `(platform, category_id)` | `seed_tree.py` 导入 | ✅ 已有 17,073 条 |
| 2 | `category_daily` | `(platform, snapshot_date, category_id)` | Seerfar 热销类目 CSV | ⏳ 待导入逻辑 |
| 3 | `seller_top100_daily` | 无唯一约束 | Seerfar 类目 Top100 CSV | ⏳ 待导入逻辑 |
| 4 | `sku_keyword_daily` | 无唯一约束 | Seerfar 关键词反查 CSV | ⏳ 待导入逻辑 |
| 5 | `category_keyword_daily` | 无唯一约束 | Seerfar 关键词挖掘 CSV | ⏳ 待导入逻辑 |
| 6 | `analysis_category_score` | `(platform, snapshot_date, category_id)` | 规则层计算 | ⏳ 待评分逻辑 |
| 7 | `category_pool` | `(platform, category_id, pool_type)` | 前端用户操作 | ✅ 接口已通 |
| 8 | `raw_import_file` | 自增 | 导入时自动写入 | ⏳ 待导入逻辑 |
| 9 | `agent_report` | 自增 | LLM Agent 生成 | ✅ 诊断 Agent 已写入 |
| 10 | `data_availability` | `(platform, snapshot_date, category_id)` | 自动维护 | ⏳ 待导入后维护 |

### 4.3 核心字段速查

**category_daily**（对应 Seerfar「热销类目」CSV）

| 数据库字段 | CSV 列名 | 类型 |
|-----------|---------|------|
| `revenue` | 销售额 | REAL |
| `revenue_growth_rate` | 销售额增长率 | REAL |
| `cross_border_share` | 跨境商品份额 | REAL |
| `return_rate` | 退货取消率 | REAL |
| `rival_count` | 竞对数 | INTEGER |
| `avg_price` | 平均价格 | REAL |

**seller_top100_daily**（对应 Seerfar 类目 Top100 CSV）

| 数据库字段 | CSV 列名 | 类型 |
|-----------|---------|------|
| `rank_no` | 排名 | INTEGER |
| `title` | 标题 | TEXT |
| `sku` | SKU | TEXT |
| `brand` | 品牌 | TEXT |
| `price` | 售价 | REAL |
| `revenue` | 销售额 | REAL |
| `gross_margin` | 毛利率 | REAL |
| `return_rate` | 退货取消率 | REAL |

---

## 5. API 端点总览

基础地址：`http://localhost:8000`  
交互文档：`http://localhost:8000/docs`

所有接口统一返回格式：
```json
{
  "success": true,
  "data": { ... },
  "message": "success",
  "error": null
}
```

### 5.1 Dashboard

| 方法 | 路径 | 说明 | 状态 |
|------|------|------|------|
| GET | `/api/dashboard/bootstrap` | 页面初始化（类目统计 + 池子计数 + 数据状态） | ✅ |
| GET | `/api/dashboard/overview` | 首页驾驶舱（KPI + 4 榜单 + AI 简报） | ⏳ 骨架，待数据 |

### 5.2 Categories

| 方法 | 路径 | 说明 | 状态 |
|------|------|------|------|
| GET | `/api/categories/tree` | 完整类目树（扁平列表，含指标 JOIN） | ✅ |
| GET | `/api/categories/tree-root` | 仅返回 L1 | ✅ |
| GET | `/api/categories/children` | 子类目懒加载 `?parent_id=xxx` | ✅ |
| GET | `/api/categories/search` | 模糊搜索 `?q=xxx` | ✅ |
| GET | `/api/categories/{id}/summary` | 类目详情头（基础信息 + KPI + 评分） | ✅ |
| GET | `/api/categories/{id}/market-analysis` | 市场分析（L1/L2 下级机会榜） | ✅ |
| GET | `/api/categories/{id}/l3-decision` | L3 选品决策卡（红黄绿判断） | ✅ |
| GET | `/api/categories/{id}/competitors` | Top100 竞品 + 品牌份额 | ✅ |
| GET | `/api/categories/{id}/keywords` | 类目热度词 + SKU 反查词 | ✅ |
| GET | `/api/categories/{id}/trend` | 最近 N 天趋势 `?days=7` | ✅ |

### 5.3 Pools（测品池）

| 方法 | 路径 | 说明 | 状态 |
|------|------|------|------|
| GET | `/api/pools/list` | 列出池子（可按 `pool_type` 筛选） | ✅ |
| POST | `/api/pools/add` | 加入池子 | ✅ |
| DELETE | `/api/pools/remove` | 从池子移除 | ✅ |
| POST | `/api/pools/batch-add` | 批量加入 | ✅ |

`pool_type` 枚举：`test`（测品池）/ `watch`（观察池）/ `premium`（精品池）/ `avoid`（避坑池）

### 5.4 Imports（数据导入）

| 方法 | 路径 | 表目标 | 状态 |
|------|------|--------|------|
| POST | `/api/import/category-daily` | `category_daily` | ⏳ 接口留好，逻辑待填 |
| POST | `/api/import/seller-top100` | `seller_top100_daily` | ⏳ |
| POST | `/api/import/sku-keyword` | `sku_keyword_daily` | ⏳ |
| POST | `/api/import/category-keyword` | `category_keyword_daily` | ⏳ |
| POST | `/api/import/category-tree` | `category_tree` | ⏳ |
| GET | `/api/import/files` | 导入历史 | ✅ |

### 5.5 Analysis（评分）

| 方法 | 路径 | 说明 | 状态 |
|------|------|------|------|
| POST | `/api/analysis/recalculate` | 触发规则层重算（写入 `analysis_category_score`） | ⏳ |
| GET | `/api/analysis/opportunity-ranking` | 机会榜（按 opportunity_score 排序） | ✅ |
| GET | `/api/analysis/risk-ranking` | 风险榜（return_rate ≥ 35% 或负增长） | ✅ |

### 5.6 Agents（LLM 报告）

| 方法 | 路径 | 说明 | 状态 |
|------|------|------|------|
| GET | `/api/agents/health` | 检查 Ollama 是否在线 | ✅ |
| POST | `/api/agents/category-diagnosis` | 类目诊断（qwen3 本地） | ✅ 已接通 |
| POST | `/api/agents/market-brief` | 首页市场简报 | ⏳ 骨架 |
| POST | `/api/agents/category-strategy` | L3 选品策略 | ⏳ 骨架 |
| POST | `/api/agents/competitor-analysis` | 竞品拆解 | ⏳ 骨架 |
| POST | `/api/agents/keyword-suggestion` | 关键词运营建议 | ⏳ 骨架 |
| GET | `/api/agents/reports` | 历史报告列表 | ✅ |

### 5.7 Tasks

| 方法 | 路径 | 说明 | 状态 |
|------|------|------|------|
| GET | `/api/tasks/logs` | 任务日志（爬虫、导入、AI） | ⏳ 骨架 |

---

## 6. Agent 模块

### 6.1 架构

```
BaseAgent (base_agent.py)
  ├── db_path: str            # SQLite 路径
  ├── run(context)            # 主入口：build prompt → LLM 调用 → 解析 → 存库
  ├── get_cached_report()     # 查最近一次成功报告（use_cache=True 时优先返回）
  └── save_report()           # 写入 agent_report 表

CategoryDiagnosisAgent (category_diagnosis.py)
  ├── build_system_prompt()   # 专家角色 + 硬性输出规则
  ├── build_user_prompt(ctx)  # 组装类目基础信息 + 经营指标 + 评分
  └── diagnose_by_id(...)     # 从 DB 自动拉数据 → run()

OllamaClient (ollama_client.py)
  ├── base_url: str           # 默认 http://localhost:11434
  ├── model: str              # 默认 qwen3:latest
  ├── health()                # GET /api/tags 检查连通性
  └── chat(messages)          # POST /api/chat
```

### 6.2 调用示例

```bash
# 检查 Ollama 状态
curl http://localhost:8000/api/agents/health

# 类目诊断（需要 Ollama 在线）
curl -X POST http://localhost:8000/api/agents/category-diagnosis \
  -H "Content-Type: application/json" \
  -d '{"platform": "OZON", "category_id": "200000933", "use_cache": true}'
```

### 6.3 LLM 输出 Schema

`category-diagnosis` 返回的 `data.result`：
```json
{
  "conclusion": "一句话核心结论",
  "opportunity_level": "A+/A/B/C/D/数据不足",
  "suitable_for": ["适合的场景"],
  "not_suitable_for": ["不适合的场景"],
  "key_reasons": ["原因（引用数据字段）"],
  "risk_points": ["风险点"],
  "next_actions": ["可执行动作"]
}
```

---

## 7. 数据流全链路

```
【数据采集层】
Seerfar 网页 / API
  └─ curl / 爬虫脚本 ──► backend/data/raw/
                            ├── category_daily_YYYYMMDD.csv
                            ├── seller_top100_CATID_YYYYMMDD.csv
                            ├── sku_keyword_SKUID_YYYYMMDD.csv
                            └── category_keyword_CATID_YYYYMMDD.csv

【导入层】（待实现）
POST /api/import/category-daily      ──► category_daily
POST /api/import/seller-top100       ──► seller_top100_daily
POST /api/import/sku-keyword         ──► sku_keyword_daily
POST /api/import/category-keyword    ──► category_keyword_daily
  └─ 导入完成后自动更新 raw_import_file + data_availability

【评分层】（待实现）
POST /api/analysis/recalculate       ──► analysis_category_score
  规则：
    growth_score    = f(revenue_growth_rate, sales_growth_rate)
    competition     = f(rival_count, brand_count, conversion_concentration)
    profit_score    = f(gross_margin, avg_price, ad_cost_share)
    logistics_score = f(avg_weight, avg_volume, fbo_fee)
    risk_score      = f(return_rate, seasonality_coefficient)
    opportunity_score = weighted_sum(above scores)

【展示层】
前端 GET /api/dashboard/overview        ──► 驾驶舱
前端 GET /api/categories/{id}/...       ──► 类目详情
前端 GET /api/analysis/opportunity-ranking ──► 机会榜

【智能层】
POST /api/agents/category-diagnosis    ──► Ollama qwen3 ──► agent_report
POST /api/agents/market-brief          ──► 同上
```

---

## 8. 启动与部署

### 8.0 本机开发与生产部署边界

本机开发主路径仍是 SQLite + 静态 HTML + FastAPI：

```powershell
C:\Users\yunchen12\miniconda3\envs\pycharm_project\python.exe -m pytest backend\tests -q --tb=short
cd backend
C:\Users\yunchen12\miniconda3\envs\pycharm_project\python.exe -m uvicorn main:app --reload --port 8000
```

部署到 Docker/Nginx/K8s 前不要直接照搬本机状态：

- `selection_data.js`、`data/mapping/*` 是生成/数据资产，当前不在 Git 干净 checkout 里；Web 镜像要先生成、提交或改成运行时挂载。
- 四个静态 HTML 当前写死 `http://localhost:8000`；上线应改成同源 `/api`，否则浏览器会访问用户自己的本机端口。
- `AUTH_ENABLED=true` 只保护了部分写接口；导入、重算、Listing、流水线、编排器等写入口还要补 `require(...)`。
- K8s Secret 配了 `DATABASE_URL=postgresql+psycopg://...`，但主运行路径仍多处使用 `sqlite3` + 固定 `DB_PATH`；上 PG 前先统一数据访问层。
- 真实图片托管需要 `IMAGE_HOST_*` 和 `boto3`；当前生产 requirements 未包含 `boto3`。

### 8.1 首次启动

```powershell
cd C:\Users\yunchen12\Desktop\project2\backend

# 安装依赖
pip install -r requirements.txt

# 导入 17,073 个类目树（仅需运行一次）
python seed_tree.py

# 启动服务
uvicorn main:app --reload --port 8000
```

访问：
- API 文档：http://localhost:8000/docs
- 健康检查：http://localhost:8000/health
- Agent 状态：http://localhost:8000/api/agents/health

### 8.2 本地 LLM（Ollama）

```powershell
# 安装 Ollama（如未安装）
# 下载：https://ollama.com/download/windows

# 启动 Ollama 服务
ollama serve

# 拉取模型（首次，约 2-8GB）
ollama pull qwen3:latest

# 验证
ollama list
```

### 8.3 前端

直接用浏览器打开 `dashboard.html`，或通过 Python 起一个静态服务：

```powershell
python -m http.server 3000
# 访问 http://localhost:3000/dashboard.html
```

---

## 9. 当前完成状态

> 项目按 11 步业务链组织：上半场（选品 → 商品卡）已闭环；下半场已建表格级履约（订单/物流/库存）+ 补货/淘汰决策 + Agent 记忆/决策层，唯一硬缺口是 Step 8 上架 API（卡 Ozon 凭证）。

### 已完成 ✅

- **数据接入**：6 种 Seerfar CSV（Category / Market / Hashtag / Product / Brand / Shop）导入
- **数据库 Schema**：27 张表（业务/数据 + RBAC + 履约 + 记忆 + 发布 + 决策事件），字段严格对齐 Seerfar CSV 列名
- **类目树**：17,073 条 OZON 类目（L1/L2/L3 三级）+ WB 类目
- **API 路由**：约 126 个端点
- **评分引擎**：`CategoryScorer`（5 维加权）+ `analysis_category_score` 表 + `scorer_calibrator`（反馈校准提案）
- **Agent 矩阵**：10 个 Agent（CategoryDiagnosis / MarketBrief / CategoryStrategy / CompetitorAnalysis / KeywordSuggestion / ProductSelection / SourcingReAct / Listing / Orchestrator / **Planner 可选规划器**）
- **记忆+决策层**：`agent_memory` 表 + `services/memory_service.py`（长期记忆 recall/reflect，纯 SQL）+ `agents/planner.py`（ReAct 把现有 agent 包成工具，适合开放式规划）+ `services/decision_service.py`（否决/偏好捕获，激活记忆回路）+ `BaseAgent.USE_MEMORY` 开关
- **履约层（Step 9）**：`sales_order` / `shipment` / `inventory_item` + `services/fulfillment_service.py`（状态联动 + 库存扣减）+ `fulfillment_dashboard.html`
- **补货/淘汰决策（Step 11）**：`services/restock_advisor.py`（动销速度 + 评分 + 反馈 → RESTOCK/HOLD/DISCONTINUE，决策回流记忆）
- **平台双栈**：OZON + WB（`platform_config.py` 配置 + 6 个 Agent 平台化）
- **模式分叉（Step 6）**：`mode_advisor` + 双费率 ProfitCalculator + listing 模式注入
- **运营反馈闭环**：`feedback_service` 预测 vs 实际对账 + scorer 校准提案
- **Ozon 内容质量闭环**：`category_attr_spec.py` 读取类目真实属性规格，`ozon_score_booster.py` 根据 Ozon 内容评分提示补属性并重提。
- **ML 地基**：`preference_model.py`（偏好逻辑回归）+ `ope.py`（IPS/SNIPS 反事实评估脚手架）已建；真实库当前 `decision_event=0`，模型只可报告未就绪。
- **工程基建（A→D）**：SQLAlchemy/Alembic（head → 0007）、Docker/compose、Prometheus/Grafana、RBAC、Celery、LLM provider 抽象、CI（详见 PROJECT.md §18；本机 DB 迁移状态需对齐）
- **测试**：<!--stat:tests-->616<!--/stat--> 个单元测试，约 30-40s，100% 通过
- **前端**：4 个 HTML 看板（dashboard / selection_dashboard / react_replay / fulfillment_dashboard）

### 11 步业务链覆盖状态

| # | 步骤 | 状态 | 系统组件 |
|---|------|------|---------|
| 1 | Seerfar 数据选品 | ✅ | `services/seerfar_importer.py` |
| 2 | 判断市场机会 | ✅ | `services/category_scorer.py` |
| 3 | 1688 找供应商 | ✅ | `agents/sourcing_react.py` + 8 工具 |
| 4 | 工厂沟通 / 报价 | 🟡 | `supplier_candidate` 表（缺谈判日志） |
| 5 | 利润 + 物流测算 | ✅ | `services/profit_calculator.py` |
| 6 | 跨境 vs 本土模式判定 | ✅ | `services/mode_advisor.py` + 双费率 + listing 注入 |
| 7 | 俄语商品卡 | ✅ | `agents/listing_agent.py` |
| **8** | **上架到 Ozon** | 🔴 | 缺 `services/ozon_client.py` + `product_listing` 表（卡 Ozon 凭证）|
| **9** | **跟单履约** | 🟡 | `sales_order` / `shipment` / `inventory_item` + `fulfillment_service.py` + `fulfillment_dashboard.html`（表格级，手工录入）|
| 10 | 销售数据回流 | 🟡 | `feedback_service` 对账 + `memory_service.reflect_from_feedback` 已通；自动拉取缺 `ozon_seller_pull.py` |
| 11 | 补货 / 淘汰 | 🟡 | `services/restock_advisor.py` 决策引擎已建（动销+评分+反馈），缺真实回流数据驱动 |

---

## 10. 开发路线图

> 阶段一～四已完成（数据接入 / 评分引擎 / Agent 扩展 / 前端联调）。
> **当前位置**：业务链上半场闭环。下面是下半场的工程蓝图。

### 阶段五：跨境 vs 本土模式分叉（Step 6）— ✅ 已完成（2026-05-28）

让"新品测水温 → 跑出来转本土备货"的策略落进代码。**已落地**，以下为当时蓝图存档。

**新增 / 修改**：
```
backend/services/mode_advisor.py     # 新建：根据评分+品类特征建议模式
backend/services/profit_calculator.py # 修改：CalcInput 增加 mode 字段，分跨境/本土两套费率
backend/agents/listing_agent.py       # 修改：模式注入 prompt，生成不同的物流话术
backend/init_schema.sql               # ALTER: product_candidate.sourcing_mode TEXT
selection_dashboard.html              # 显示模式 chip（🌐跨境 / 🏠本土）
```

**模式建议规则**（在 `mode_advisor.py`）：
```python
if grade == 'A' and review_count < 1500 and weight_g <= 1000:
    return 'CROSSBORDER_FBP', '新品+轻小件，先跨境测水温'
if days_on_shelf > 30 and return_rate < 0.25 and stable_daily_sales:
    return 'DOMESTIC_FBS', '已验证爆品，转本土放量'
return 'UNDECIDED', '需要人工判断'
```

### 阶段六：Ozon 上架闭环（Step 8，3-5 天）

需要 Ozon Seller API key。

**新增**：
```
backend/services/ozon_client.py       # Seller API 包装（auth + 重试 + 限频）
backend/init_schema.sql               # 新表 product_listing：candidate_id ↔ ozon_product_id
backend/main.py                       # POST /api/listing/publish/{candidate_id}
```

**状态流转**：`READY_FOR_REVIEW → PUBLISHING → LISTED`

### 阶段七：履约层（Step 9，5-7 天） — **最重的一块**

**新增 3 张表**：
```sql
CREATE TABLE order (
    order_id TEXT PRIMARY KEY,
    candidate_id TEXT,
    sku TEXT,
    mode TEXT,        -- CROSSBORDER_FBP / DOMESTIC_FBS
    qty INTEGER,
    price REAL,
    customer_id TEXT,
    status TEXT,      -- NEW / PACKED / SHIPPED / DELIVERED / CANCELLED / RETURNED
    created_at TEXT,
    delivered_at TEXT
);
CREATE TABLE shipment (
    order_id TEXT,
    tracking_no TEXT,
    carrier TEXT,
    warehouse TEXT,
    shipped_at TEXT,
    delivered_at TEXT
);
CREATE TABLE inventory (
    candidate_id TEXT,
    warehouse TEXT,   -- domestic_cn / consolidation / russia_fbs
    on_hand INTEGER,
    on_route INTEGER,
    safety_stock INTEGER
);
```

**新增前端**：
- 跨境跟单工作台（按 status 看待办）
- 本土仓库存监控（断货预警）

### 阶段八：销售数据回流（Step 10，3-5 天）

**新增**：
```
backend/services/ozon_seller_pull.py  # 拉自家成交/评价/退货/广告 ROI
backend/init_schema.sql               # 新表 actual_performance
```

**评估对比**：`estimated_*` vs `actual_*`，在 candidate 详情页并排显示。

### 阶段九：补货 / 淘汰 Agent（Step 11，1-2 天）

需要阶段八的数据。

**新增**：
```
backend/init_schema.sql               # 新表 restock_queue
backend/agents/restock_agent.py       # 基于实际销量决策补货
```

**规则**：
- 连续 7 天日销 > 阈值 → 进补货队列
- 日销 < 阈值 + 上架 > 14 天 → 标记 `REJECTED_LOW_VELOCITY`

### 长期增强（背景任务）

1. CLIP 图片相似度（替换 jaccard）
2. 1688 真实爬虫（Playwright 替换半自动 CSV）
3. 多用户 / 权限
4. Docker + PostgreSQL 替换 SQLite
5. 价格自动追踪 / 调价建议

---

## 11. 前端接入指引

### 类目树（当前 mock → API）

```js
// 旧：mock
state.treeByPlatform = { OZON: MOCK_TREE, WB: [] };

// 新：API（扁平列表 → 在前端 build tree）
const r = await fetch('http://localhost:8000/api/categories/tree?platform=OZON');
const { data } = await r.json();
// data.nodes 是扁平列表，每个节点有 parent_id
// 用 parent_id 自行构建树形结构
```

### 驾驶舱概览

```js
const r = await fetch('http://localhost:8000/api/dashboard/overview?platform=OZON');
const { data } = await r.json();
// data.data_status === 'empty' 时展示空状态占位
// data.boards.opportunity → 机会榜列表
```

### 池子操作

```js
// 加入测品池
await fetch('http://localhost:8000/api/pools/add', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({
    platform: 'OZON',
    category_id: '200000933',
    pool_type: 'test',
  }),
});
```

---

## 12. 常见问题

**Q: 启动时报 `ModuleNotFoundError: agents`**  
A: 请从 `backend/` 目录启动，或添加 `backend/` 到 `PYTHONPATH`。

**Q: `seed_tree.py` 运行后类目数量不对**  
A: 检查 `categoryTree.txt` 是否完整，该文件应有 17,073 个类目记录。

**Q: 类目诊断 Agent 超时（>60s）**  
A: qwen3 首次推理需要加载模型，预热后约 30s 内返回。可先访问 `/api/agents/health` 触发预热。

**Q: CORS 报错**  
A: 开发环境已设置 `allow_origins=["*"]`，生产环境请改为具体域名。

**Q: `snapshot_date` 不传时用什么日期？**  
A: 默认使用服务器当日日期（`date.today().isoformat()`）。如果当天没有导入数据，相关指标字段会返回 `null`，前端按 `data_status: "empty"` 处理。
