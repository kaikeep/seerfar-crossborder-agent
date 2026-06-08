# Seerfar 跨境电商运营 Agent 系统

> **完整项目文档** · v1.5 · 最后更新 2026-06-08
>
> 说明：§6 数据库 / §10 API 的逐项明细以代码为准（schema 真源 = `backend/db/models.py`，
> 端点以 `backend/main.py` 为准）。本文档侧重定位/架构/路线图，明细数字可能略滞后。
> 阶段 A→D 的工程基建（容器化 / PG / 监控 / RBAC / Celery / CI）见本文 §18。
> 2026-06-08 复核：全量 pytest 已通过（<!--stat:tests-->616<!--/stat--> items / 55 files）；但“工程基建存在”不等于“生产可直接上线”。Web 静态资产、前端 API_BASE、写接口鉴权、SQLite/Postgres 运行时统一、图片托管依赖仍是上线前硬门槛。
> 架构口径：当前项目首先是**规则型业务工作流**；DeepSeek/Ollama 是选品、语义理解、listing、报告等节点能力，不是所有状态推进和异常处理的全局裁判。

---

## 目录

1. [项目定位](#1-项目定位)
- 🔄 [核心闭环：感知-决策-执行-反馈-记忆-反思（贯穿主线）](#-核心闭环感知--决策--执行--反馈--记忆--反思贯穿主线)
2. [系统架构](#2-系统架构)
3. [4 阶段路线图](#3-4-阶段路线图)
4. [技术栈](#4-技术栈)
5. [完整目录结构](#5-完整目录结构)
6. [数据库设计（27 张表）](#6-数据库设计27-张表)
7. [Agent 矩阵（10 个 Agent）](#7-agent-矩阵10-个-agent)
8. [工具与服务](#8-工具与服务)
9. [数据流全景](#9-数据流全景)
10. [API 端点全清单](#10-api-端点全清单)
11. [前端](#11-前端)
12. [启动与运维](#12-启动与运维)
13. [典型业务场景](#13-典型业务场景)
14. [当前实施进度](#14-当前实施进度)
15. [已知问题与技术债](#15-已知问题与技术债)
16. [未完成功能与路线图](#16-未完成功能与路线图)
17. [常见问题 FAQ](#17-常见问题-faq)
18. [工程基建（阶段 A→D）](#18-工程基建阶段-ad)

---

## 1. 项目定位

### 一句话定义

> **用 Seerfar 做俄罗斯市场数据判断，用 1688 做中国供应链选货，然后根据产品成熟度选择"本土仓模式"或"跨境发货模式"去跑 Ozon。**

### 业务模型

完整业务链是 11 步：

```
数据选品 → 1688 找货源 → 供应商沟通 → 商品卡制作 → 上架销售 → 履约跟单 → 数据复盘 → 补货/淘汰
```

**两条业务线（按产品成熟度分流）**：

| 模式 | 货在哪 | 适合什么 | 系统重点 |
|------|--------|---------|---------|
| 🌐 **跨境模式** | 中国 / 集运仓 | 新品测试、轻小件、不确定爆款 | 每单跟单 + 物流时效 |
| 🏠 **本土模式** | 俄罗斯本土仓 | 已验证爆品、稳定复购、放量阶段 | 库存管理 + 补货周期 |

> 现在新品 → 走跨境测水温 → 验证后 → 转本土备货放量。系统要支持这种**模式分叉**。

### 11 步业务链 vs 系统实现

| # | 业务步骤 | 状态 | 系统组件 |
|---|---------|------|---------|
| 1 | Seerfar 数据选品 | ✅ | login + Seerfar CSV 导入 + selection_dashboard |
| 2 | 判断市场机会 | ✅ | `CategoryScorer` + `analysis_category_score` 表 |
| 3 | 1688 找供应商 | ✅ | `SourcingReAct` Agent + 工具集 |
| 4 | 和工厂沟通 / 报价跟踪 | 🟡 | `supplier_candidate` 表（缺谈判日志） |
| 5 | 利润 + 物流测算 | ✅ | `ProfitCalculator`（双平台费率） |
| 6 | 跨境 vs 本土模式判定 | ✅ | `mode_advisor` + 双费率 + listing 模式注入 |
| 7 | 俄语商品卡 + 图片 brief | ✅ | `ListingAgent` 两阶段生成 |
| **8** | **上架到 Ozon** | 🟡 | 接入层已建（`ozon_client` mock/real + `ozon_publisher` + 3 端点 + 跟踪表），mock 端到端可跑；真实上架待凭证 + 类目映射 + 图片 |
| 9 | 跟单履约（订单/仓/物流） | 🟡 | `sales_order`/`shipment`/`inventory_item` + `fulfillment_service` + `fulfillment_dashboard`（表格级）|
| 10 | 复盘销量/退货/评价 | 🟡 | `feedback_service` 对账 + `memory_service` 反思已通；自动拉取卡 Ozon API |
| 11 | 好品补货 / 差品淘汰 | 🟡 | `restock_advisor` 决策引擎（动销+评分+反馈→RESTOCK/HOLD/DISCONTINUE）|

**项目现状**：选品 → 找货源 → 写商品卡（上半场）已闭环；下半场已建表格级履约（订单/物流/库存）+ 补货/淘汰规则 + Agent 长期记忆/反馈学习地基。硬缺口集中在 Step 8 真实稳定上架、订单回流、生产鉴权和数据库运行态统一。详见 [§14 当前实施进度](#14-当前实施进度)。

### 区别于常见系统

| 类型 | 区别 |
|------|------|
| 普通看板 | 这不是"看图表"，是"给决策" |
| ERP / 进销存 | 关注**选品决策 + 履约跟单**（履约层规划中） |
| 翻译软件 | 俄语输出是 **SEO + 业务文案**，不是直译 |
| ChatGPT 套壳 | 内置 **ReAct 工具调用 + 多 Agent 编排 + 真实数据驱动** |

### 用户场景

```
跨境运营每天上班：
  ┌──────────────────────────────────────────────────┐
  │ 1. 看市场总览 → 知道今天市场冷热 + 推荐方向        │
  │ 2. 看 5-10 个 AI 选品候选 → 直接点"找货源"         │
  │ 3. 系统自动跑完：1688 找款 → 算利润 → 写俄语 listing │
  │ 4. 人工只做最后确认 → 上架（手工复制到 Ozon）       │
  │   ─────────── 当前能力到此为止 ───────────           │
  │ 5. (规划) 跨境/本土模式自动建议                     │
  │ 6. (规划) 订单 + 跟单 + 物流状态                    │
  │ 7. (规划) 自家成交回流 → 校准评分模型               │
  │ 8. (规划) 好品补货 Agent / 差品自动淘汰             │
  └──────────────────────────────────────────────────┘
```

---

## 🔄 核心闭环：感知 → 决策 → 执行 → 反馈 → 记忆 → 反思（贯穿主线）

> **这是系统的纲。** 11 步业务链是"做什么"，本闭环是"怎么越做越准"——一个让 Agent 用历史经验影响当前决策、再用结果回头修正经验的学习回路。后续所有功能都应服务于把这个环转得更快、更准。

```
感知（市场 + 历史经验）
      ↓
决策（Agent 选品，注入历史经验 + 探索配额）
      ↓
执行（找货 → 算利润 → 写 listing）
      ↓
运营确认（微信/飞书：上架 / 跳过 + 结构化拒绝理由）   ← 高质量反馈信号
      ↓
  L1（当场可得：利润 / 货源）   L2（需接 API：真实销量 / 退货）
      ↓
记忆（每条决策-结果落库）
      ↓
反思（周期归因 → 更新经验条目）
      ↓
回到决策（经验注入下一轮）
```

### 每段 → 代码落点 → 状态

| 环节 | 系统落点 | 状态 |
|------|---------|------|
| **感知** 市场+历史经验 | `seerfar_importer`→`category_daily`/评分 ＋ `memory_service.recall` | 🟢 已建 |
| **决策** 经验注入 + **探索配额** | `ProductSelectionAgent`（`USE_MEMORY=True`，多 scope recall 注入）+ `exploration` ε-greedy slate + 未入选观测池 | 🟢 经验注入 ✅ / 探索配额 ✅（daily_pipeline Stage3.5，记 propensity） |
| **执行** 找货→利润→listing | `sourcing_react` + `profit_calculator` + `listing_agent` + `orchestrator` | 🟢 已建 |
| **运营确认** IM + 结构化拒绝理由 | `decision_service.record_decision(action, reason)` → 写记忆 | 🟡 反馈捕获 ✅ / **微信飞书双向通道 ❌** |
| **L1** 利润/货源（当场可得） | `profit_calculator` + `supplier_candidate` | 🟢 可得 |
| **L2** 真实销量/退货（需 API） | `candidate_feedback` 表就绪，无数据源 | 🔴 **卡 Step 8 Ozon 凭证** |
| **记忆** 决策-结果落库 | `agent_memory`（decision/outcome）+ `decision_service` | 🟢 已建 |
| **反思** 周期归因→更新经验 | `reflection.reflect`（强化/推翻/剪枝）+ `feedback_service`（偏差归因分解）+ `scorer_calibrator`（归因门控调权）+ `reflect_from_feedback` | 🟢 已接 daily_pipeline Stage5；定量 OPE 待数据 |
| **回到决策** 经验注入下一轮 | `BaseAgent` recall 注入机制 | 🟢 机制已通 |

### 缺口进度（2026-06-02 更新）

1. ✅ **探索配额（已做）**：`services/exploration.py` ε-greedy 组 slate + 记 propensity，已接 `daily_pipeline` Stage3.5；`ProductSelectionAgent` 支持存"未入选观测池"(DISCOVERED)给探索制造 overlap。
2. ✅ **反思接线（已做）**：`reflect_from_feedback` 已接 daily_pipeline Stage5；`reflection.reflect` 做强化/推翻/剪枝；`feedback_service` 加偏差归因分解（采购/退货/售价漂移 vs 模型残差），`scorer_calibrator` 据归因门控调权（避免把输入漂移误当模型错）。**定量 OPE/LTR 仍待数据**（见幸存者偏差体检）。
3. 🔴 **L2 真实动销 / 微信飞书通道（卡外部）**：L2 依赖 **Step 8 Ozon API**（卡凭证，见 §16）；IM 双向通道属 **OpenClaw 阶段十一**（已延后立项）或先用 Feishu bot webhook 轻量替代。

> **幸存者偏差**：实践只录 A 级成功反馈 → 结果端样本偏。已做：① `selection_coverage` 体检 + ML 就绪度门闸（`GET /api/analysis/selection-coverage`）量化偏差；② 执行面存未入选观测池让低分品能被展示/回流。**剩余靠人工**：把反馈录入扩到非 A 级。客观结论：偏差不能靠合成数据/提前造反事实解决，只能测量 + 探索采集 + 榨干 reject 负样本。

### 关键判断

**环的上半场（感知→决策→执行→运营确认→记忆→反思）现在已能完整跑且"会学习"**（探索配额 + 归因 + 校准均已接线，不依赖 Ozon）。**下半场（L2 真实动销）半阻塞**：能先用 L1+运营信号学"该不该做/货源好不好"，但要等 Step 8 才能学"实际卖得好不好"。学习目前是**启发式 + 描述统计**层级；换成训练出来的模型需先过幸存者偏差体检的四条腿（样本量/等级多样性/成败多样性/探索 overlap）。

---

## 2. 系统架构

### 顶层架构

```
┌──────────────────────────────────────────────────────────────────┐
│  数据采集层                                                       │
│  ├─ Seerfar 平台导出 CSV（5 种）  → backend/data/date_now/       │
│  └─ 1688 半自动导出 CSV          → backend/data/raw/1688_search/ │
└─────────────────────────┬────────────────────────────────────────┘
                          ▼
┌──────────────────────────────────────────────────────────────────┐
│  数据接入层                                                       │
│  ├─ SeerfarImporter（services/seerfar_importer.py）              │
│  └─ import_seerfar.py（命令行一键导入）                          │
└─────────────────────────┬────────────────────────────────────────┘
                          ▼
┌──────────────────────────────────────────────────────────────────┐
│  数据存储层 — SQLite 27 张表 (业务/数据+RBAC+履约+记忆+发布+决策) │
│  ├─ 主数据: category_tree (17073)                                │
│  ├─ 日数据: category_daily / seller_top100_daily /               │
│              sku_keyword_daily / category_keyword_daily          │
│  ├─ 分析:   analysis_category_score                              │
│  ├─ 业务流: product_candidate / sourcing_task /                  │
│              sourcing_tool_call / supplier_candidate             │
│  ├─ 履约:   sales_order / shipment / inventory_item              │
│  ├─ 记忆:   agent_memory                                         │
│  └─ 元数据: raw_import_file / agent_report / data_availability / │
│              category_pool                                       │
└─────────────────────────┬────────────────────────────────────────┘
                          ▼
┌──────────────────────────────────────────────────────────────────┐
│  Agent 业务层 — 10 个 Agent                                      │
│                                                                  │
│  阶段一 固定分析 (5)         阶段二 决策 (1)                     │
│  ├─ CategoryDiagnosis        └─ ProductSelection                 │
│  ├─ MarketBrief                                                  │
│  ├─ CategoryStrategy         阶段三 ReAct (1)                    │
│  ├─ CompetitorAnalysis       └─ SourcingReAct ── 8 个工具       │
│  └─ KeywordSuggestion           ├─ generate_1688_keywords        │
│                                 ├─ search_1688_products          │
│  阶段四 编排+生成 (2)            ├─ parse_1688_product_detail     │
│  ├─ EcommerceOperating (编排)   ├─ compare_product_similarity    │
│  └─ Listing (上架文案)           ├─ evaluate_supplier             │
│                                 ├─ calculate_profit              │
│  阶段五 可选规划器 (1)          ├─ rank_sourcing_candidates      │
│  └─ Planner (agent-as-tool)     └─ save_sourcing_result          │
│     + 长期记忆 recall/reflect                                    │
└─────────────────────────┬────────────────────────────────────────┘
                          ▼
┌──────────────────────────────────────────────────────────────────┐
│  LLM 层 — DeepSeek / Ollama / OpenAI-compatible 文本接口          │
│  └─ LLM 只用于开放式文本/语义节点；状态关口优先走规则             │
└─────────────────────────┬────────────────────────────────────────┘
                          ▼
┌──────────────────────────────────────────────────────────────────┐
│  API 层 — FastAPI 约 126 个端点                                   │
└─────────────────────────┬────────────────────────────────────────┘
                          ▼
┌──────────────────────────────────────────────────────────────────┐
│  前端                                                            │
│  ├─ react_replay.html (新版 SPA, 市场总览 + ReAct 回放)          │
│  └─ dashboard.html (老版, 待重构接通)                            │
└──────────────────────────────────────────────────────────────────┘
```

### 服务层分工

| 层级 | 职责 | 文件 |
|------|------|------|
| **agents/** | LLM 驱动的 Agent | base_agent.py / react_base_agent.py / 9 个具体 Agent |
| **tools/** | ReAct 可调用工具 | tool_registry.py + sourcing_tools.py (8 个工具) |
| **services/** | 确定性业务服务 | profit_calculator.py / seerfar_importer.py |
| **main.py** | API 路由 | 仍承载多数端点；全项目约 126 个端点 |

---

## 3. 4 阶段路线图

```
┌───────────────────────────────────────────────────────────────┐
│ 阶段一  外贸电商数据看板 + 固定分析 Agent         ✅ 已完成     │
│                                                               │
│  数据看板（KPI + 4 榜单 + 市场温度）                          │
│  + 5 个固定 Agent（看板每个 Tab 都有 AI 解释）                │
│  特点：流程固定，LLM 只是"文字生成器"                          │
└───────────────────────────────────────────────────────────────┘
                          ↓
┌───────────────────────────────────────────────────────────────┐
│ 阶段二  选品决策 Agent                            ✅ 已完成     │
│                                                               │
│  ProductSelectionAgent                                        │
│  从 200 个类目数据 → AI 选出 5-10 个候选 → 落库 SELECTED      │
│  特点：固定工作流 + 决策型 LLM                                 │
└───────────────────────────────────────────────────────────────┘
                          ↓
┌───────────────────────────────────────────────────────────────┐
│ 阶段三  1688 找货源 ReAct Agent                   ✅ 已完成     │
│                                                               │
│  SourcingReActAgent + 8 个工具                                │
│  LLM 自己决定调哪个工具、几次、什么参数                        │
│  特点：真 ReAct，控制权在模型                                  │
└───────────────────────────────────────────────────────────────┘
                          ↓
┌───────────────────────────────────────────────────────────────┐
│ 阶段四  选品→采购→利润→上架 完整运营 Agent         ✅ 已完成     │
│                                                               │
│  EcommerceOperatingAgent（7 状态编排）                        │
│  + ProfitCalculator（确定性算）+ ListingAgent（俄语上架包）   │
│  特点：编排+计算+生成混合                                      │
└───────────────────────────────────────────────────────────────┘
```

每阶段的 ReAct 性质对比：

| 阶段 | Agent 类型 | 控制权 | 工具调用 | 适用场景 |
|------|-----------|--------|---------|---------|
| 一 | 固定分析 | 代码 | 无 | 看板解释 |
| 二 | 决策 Agent | 代码 + LLM 打分 | 有限（查几张表） | 候选筛选 |
| 三 | **ReAct Agent** | **LLM** | 动态多次 | 开放搜索 |
| 四 | 编排 Agent | 编排代码 + 子 Agent | 各自决定 | 全链路 |

---

## 4. 技术栈

| 层级 | 技术 | 版本 |
|------|------|------|
| **后端框架** | FastAPI | 0.115.0 |
| **服务器** | Uvicorn | 0.30.6 |
| **数据库** | SQLite | 内置 |
| **Pydantic** | v2 | 2.9.2 |
| **CSV/Excel** | pandas / openpyxl | 2.2.3 / 3.1.5 |
| **HTTP 客户端** | requests | 任意 |
| **LLM 推理** | Ollama | 本地 |
| **模型** | qwen3.5:latest (9.7B, 6.6GB) | reasoning 但已关闭 thinking |
| **前端** | 原生 HTML + JS | 无构建无框架 |
| **Python** | CPython | ≥ 3.10 |
| **运行平台** | Windows 10 / 11 | conda env: pycharm_project |

### 模型选型理由

| 模型 | 显存 | 速度 | 用途 |
|------|------|------|------|
| qwen3:latest | 5.2GB | 最快 | （备用，未启用） |
| **qwen3.5:latest** ⭐ | 6.6GB | 中等 | **默认**，质量好 |
| deepseek-r1:14b | 9GB | 慢 | 思考标签破坏 JSON，已弃用 |
| qwen3.6:latest | 23GB | 超慢 | 超显存 → CPU 跑，禁用 |

---

## 5. 完整目录结构

```
project2/
├── PROJECT.md                        # 本文档
├── DEV_GUIDE.md                      # 开发文档（修订版）
├── react_replay.html                 # SPA 前端（推荐使用）
├── dashboard.html                    # 旧版前端（待重构）
├── ozone_dashboard.html              # Ozon 专用看板备用
├── categoryTree.txt                  # 类目树原始数据（17073 行）
├── extract_content.py                # 类目树提取脚本
│
├── data/                             # 项目级数据
│   ├── seerfar.db                    # SQLite 数据库副本
│   ├── date_now/                     # ⭐ Seerfar 每日导出 CSV 落地点
│   │   ├── Seerfar-CategoryReport*.csv
│   │   ├── Seerfar-Product*.csv
│   │   ├── Seerfar-Market*.csv
│   │   └── Seerfar-Hashtag*.csv
│   └── mapping/                      # 类目映射文件
│       ├── seerfar_category_mapping.csv
│       ├── seerfar_category_mapping.json
│       └── category_ids_*.txt/json
│
├── backend/                          # ⭐ 主代码
│   ├── main.py                       # FastAPI 入口（98 端点）
│   ├── init_schema.sql               # 基线 DDL（幂等；表数以 models.py/Alembic 为准）
│   ├── seed_tree.py                  # 类目树导入脚本
│   ├── import_seerfar.py             # ⭐ Seerfar CSV 一键导入
│   ├── requirements.txt
│   ├── README.md
│   │
│   ├── data/
│   │   ├── seerfar.db                # ⭐ 运行数据库
│   │   ├── raw/
│   │   │   ├── 1688_search/          # ⭐ 1688 CSV（半自动数据源）
│   │   │   │   ├── _SCHEMA.md
│   │   │   │   ├── 儿童车载方向盘玩具.csv
│   │   │   │   ├── 婴幼儿短裤.csv
│   │   │   │   ├── 婴幼儿T恤.csv
│   │   │   │   ├── 婴幼儿长裤.csv
│   │   │   │   ├── 宽袜圈.csv
│   │   │   │   └── 带檐帽.csv
│   │   │   └── 1688_detail/          # 详情 JSON（可选）
│   │   └── seerfar_config/           # Seerfar curl 模板（备用）
│   │       ├── category.curl.txt
│   │       ├── top100.curl.txt
│   │       └── sku_keyword.curl.txt
│   │
│   ├── agents/                       # ⭐ 10 个 Agent（含可选 Planner）
│   │   ├── __init__.py
│   │   ├── planner.py                # PlannerAgent：agent-as-tool 开放式规划
│   │   ├── ollama_client.py          # Ollama HTTP 客户端（重试+thinking 关闭）
│   │   ├── base_agent.py             # 固定 Agent 基类
│   │   ├── react_base_agent.py       # ReAct Agent 基类
│   │   │
│   │   ├── category_diagnosis.py     # 阶段一：类目诊断
│   │   ├── market_brief.py           # 阶段一：市场简报
│   │   ├── category_strategy.py      # 阶段一：类目策略
│   │   ├── competitor_analysis.py    # 阶段一：竞品分析
│   │   ├── keyword_suggestion.py     # 阶段一：关键词建议
│   │   │
│   │   ├── product_selection.py      # 阶段二：选品决策
│   │   ├── sourcing_react.py         # 阶段三：ReAct 找货源
│   │   ├── listing_agent.py          # 阶段四：俄语上架包
│   │   └── orchestrator.py           # 阶段四：编排器（状态机）
│   │
│   ├── tools/                        # ReAct 工具
│   │   ├── __init__.py
│   │   ├── tool_registry.py          # 工具注册器（装饰器 + 渲染 prompt）
│   │   └── sourcing_tools.py         # 8 个 1688 找货源工具
│   │
│   ├── services/                     # 确定性服务（无 LLM）
│   │   ├── __init__.py
│   │   ├── profit_calculator.py      # 利润计算（公式）
│   │   └── seerfar_importer.py       # ⭐ Seerfar CSV → DB
│   │
│   ├── 2.py                          # cand_test_001 CRUD
│   ├── reset_candidate.py            # 候选状态重置
│   ├── view_candidate.py             # 候选完整信息查看
│   └── view_suppliers.py             # 供应商表查看
│
└── progress/                         # 进度日志
    └── 2026-05-22.md                 # 今日进度（上中下三段）
```

---

## 6. 数据库设计（27 张表）

### ER 关系图

```
                                       ┌──────────────────┐
                                       │  category_tree   │ (17073 行, OZON)
                                       │  pk: category_id │
                                       └────────┬─────────┘
                                                │
                ┌───────────────────────────────┼───────────────────────────────┐
                ▼                               ▼                               ▼
       ┌──────────────────┐          ┌──────────────────┐          ┌──────────────────┐
       │  category_daily  │          │seller_top100_dai-│          │category_keyword_d-│
       │  (按日 + 类目)    │          │ly (按日+类目+商品)│          │aily (按日+类目+词) │
       │  200 行/天        │          │  100/200 行/类目  │          │  200 行/类目      │
       └──────────────────┘          └──────────────────┘          └──────────────────┘
                ▲                               ▲                               ▲
                └───────────────────────────────┼───────────────────────────────┘
                                                │ join by category_id
                                                ▼
                                       ┌──────────────────┐
                                       │analysis_category_│
                                       │score (评分层)     │
                                       └──────────────────┘

       ┌──────────────────┐    ┌──────────────────┐
       │  category_pool   │    │  sku_keyword_dai-│ (按 SKU 反查的关键词)
       │ (测品池/观察池)   │    │  ly              │
       └──────────────────┘    └──────────────────┘

       ┌─────────────────────────────────────────────────────────┐
       │ ★ 业务流核心 4 表                                        │
       │                                                         │
       │  product_candidate ────┬──── sourcing_task ──── sourcing_tool_call
       │  (候选商品主表)         │     (找货源任务)        (每步 LLM 调用)
       │                        │           │
       │                        │           └────── supplier_candidate
       │                        │                   (候选供应商)
       │                        │
       │                        └────── agent_report (任何 Agent 输出都记录)
       └─────────────────────────────────────────────────────────┘

       ┌──────────────────┐    ┌──────────────────────────┐
       │ raw_import_file  │    │ data_availability        │
       │ (导入历史)        │    │ (前端空状态判断)          │
       └──────────────────┘    └──────────────────────────┘
```

### 表清单速查

| # | 表名 | 唯一键 | 数据来源 | 当前数据量 |
|---|------|--------|---------|-----------|
| 1 | `category_tree` | (platform, category_id) | seed_tree.py | **17073 行** |
| 2 | `category_daily` | (platform, snapshot_date, category_id) | Seerfar CategoryReport | **199 行** |
| 3 | `seller_top100_daily` | 自增 | Seerfar Product | **300 行** |
| 4 | `sku_keyword_daily` | 自增 | Seerfar Backsearch | 0（待导入） |
| 5 | `category_keyword_daily` | 自增 | Seerfar Market | **200 行** |
| 6 | `analysis_category_score` | (platform, snapshot_date, category_id) | 评分规则 | 0（评分规则未实现） |
| 7 | `category_pool` | (platform, category_id, pool_type) | 前端操作 | 0 |
| 8 | `raw_import_file` | 自增 | 导入时写入 | 4 |
| 9 | `agent_report` | 自增 | Agent 调用 | 数十条 |
| 10 | `data_availability` | (platform, snapshot_date, category_id) | 待自动维护 | 0 |
| 11 | `product_candidate` | candidate_id | ProductSelectionAgent / 手工 | 6 |
| 12 | `sourcing_task` | task_id | SourcingReActAgent | 7 |
| 13 | `sourcing_tool_call` | 自增 | ReAct 每步 | 100+ |
| 14 | `supplier_candidate` | 自增 | save_sourcing_result | 18 |

### 关键字段（Seerfar 字段映射）

**category_daily**（22 列 CSV → 22 字段）

| Seerfar CSV | DB 字段 | 类型 | 解析 |
|-------------|---------|------|------|
| 类目 | category_name | TEXT | 拆分 `中文\nРусский`，取中文 |
| 销售额 | revenue | REAL | 去除 `₽` |
| 销售额增长率 | revenue_growth_rate | REAL | `2%` → 0.02 |
| 跨境商品份额 | cross_border_share | REAL | 同上 |
| 退货取消率 | return_rate | REAL | 同上 |
| 竞对数 | rival_count | INTEGER | |
| 平均价格 | avg_price | REAL | 去除 `₽` |
| 平均重量 | avg_weight | REAL | `414 g` → 414 |
| 平均体积 | avg_volume | REAL | `3.278 L` → 3.278 |
| 季节性 | seasonality | TEXT | `强季节性` |
| 季节性系数 | seasonality_coefficient | TEXT | `旺季 1.38` 含文本保留原样 |

完整映射见 [`backend/services/seerfar_importer.py`](backend/services/seerfar_importer.py) 中的 `CATEGORY_DAILY_MAP` / `SELLER_TOP100_MAP` / `CATEGORY_KEYWORD_MAP`。

---

## 7. Agent 矩阵（10 个 Agent）

### 类型矩阵

| Agent | 类型 | 基类 | 输入 | 输出 | 落库表 |
|-------|------|------|------|------|--------|
| **CategoryDiagnosisAgent** | 固定 | BaseAgent | category_id | 诊断报告 JSON | agent_report |
| **MarketBriefAgent** | 固定 | BaseAgent | 平台 + 日期 | 每日简报 JSON | agent_report |
| **CategoryStrategyAgent** | 固定 | BaseAgent | category_id | 类目策略 JSON | agent_report |
| **CompetitorAnalysisAgent** | 固定 | BaseAgent | category_id | 竞品分析 JSON | agent_report |
| **KeywordSuggestionAgent** | 固定 | BaseAgent | category_id | 关键词建议 JSON | agent_report |
| **ProductSelectionAgent** | 决策 | BaseAgent | 筛选条件 | 5-10 个候选 | product_candidate |
| **SourcingReActAgent** | **ReAct** | ReActBaseAgent | 候选商品 | 排序后供应商 | sourcing_task + sourcing_tool_call + supplier_candidate |
| **ListingAgent** | 生成 | BaseAgent | candidate_id | 俄语上架包 | extra_json |
| **EcommerceOperatingAgent** | **编排** | (不继承) | candidate_id | 状态推进 | product_candidate.status |
| **PlannerAgent** | **可选规划器** | ReActBaseAgent | candidate_id + goal | 自主调度现有 agent | sourcing_tool_call (plan_*) + agent_memory |

> **PlannerAgent**：把现有 agent/service 包成工具（inspect/recall/write_memory/run_sourcing/run_profit_check/run_restock_advice/run_listing），由 LLM 辅助规划下一步，决策前 recall 记忆、决策后 write 记忆。与 orchestrator 状态机并存——**orchestrator 管确定性主干，Planner 管开放式分析任务；发布、重试、缺项、暂停、人工确认应由规则型 DecisionGate 管**。

### 详细说明

#### 7.1 CategoryDiagnosisAgent（类目诊断）
- **用途**：给运营单类目"该不该做"的快速判断
- **数据源**：`category_tree` + `category_daily` + `analysis_category_score`
- **输出**：`conclusion / opportunity_level / suitable_for / risk_points / next_actions`
- **API**：`POST /api/agents/category-diagnosis`

#### 7.2 MarketBriefAgent（每日简报）
- **用途**：每天 1 条市场总结，类似晨会汇报
- **数据源**：`category_daily` 全平台聚合（增长 Top10 + 风险 Top10 + 统计）
- **输出**：`title / market_summary / hot_categories / risk_categories / actions`
- **API**：`POST /api/agents/market-brief`

#### 7.3 CategoryStrategyAgent（类目策略）
- **用途**：给某 L3 类目 "重点投入/谨慎/不建议" + 价格策略 + 关键词策略
- **数据源**：`category_daily + seller_top100_daily Top10 + category_keyword_daily Top10`
- **输出**：`decision / target_segments / price_strategy / competitive_landscape / risks`
- **API**：`POST /api/agents/category-strategy`

#### 7.4 CompetitorAnalysisAgent（竞品分析）
- **用途**：Top100 深度拆解，找差异化机会
- **数据源**：`seller_top100_daily` Top100 聚合
- **输出**：`market_structure / price_bands / winner_patterns / common_weaknesses / differentiation_opportunities`
- **API**：`POST /api/agents/competitor-analysis`

#### 7.5 KeywordSuggestionAgent（关键词建议）
- **用途**：俄语 SEO + 广告投放词建议
- **数据源**：`category_keyword_daily` Top30
- **输出**：`core_keywords / long_tail_keywords / risk_keywords / title_template_ru / ad_keywords / negative_keywords`
- **API**：`POST /api/agents/keyword-suggestion`

#### 7.6 ProductSelectionAgent（选品决策）
- **用途**：每天从 200 个类目里 AI 选出 5-10 个候选
- **数据源**：`category_daily + analysis_category_score`
- **筛选条件**：level / min_revenue / min_growth_rate / max_return_rate / only_cross_border / exclude_categories
- **输出**：`summary / picks (5-10 个候选) / rejected`
- **副作用**：每个 pick 自动写入 `product_candidate` 表（状态 `SELECTED`）
- **API**：`POST /api/agents/product-selection`

#### 7.7 SourcingReActAgent（找货源 ⭐ 真 ReAct）
- **用途**：根据候选商品，LLM 自主在 1688 找出 2-3 个最优供应商
- **执行格式**：
  ```
  Thought: 推理
  Action: 工具名
  Action Input: {JSON 参数}
  Observation: 工具返回
  ...循环...
  Final Answer: {最终 JSON}
  ```
- **工具集**：8 个（见下文"工具与服务"）
- **典型步数**：17-22 步
- **典型耗时**：2-4 分钟
- **MAX_STEPS**：25
- **API**：`POST /api/agents/sourcing`

#### 7.8 ListingAgent（俄语上架包）
- **用途**：基于候选 + 真实竞品 + 真实热搜词，写出可直接贴到 Ozon 后台的俄语 listing
- **数据源**：`product_candidate + supplier_candidate Top3 + seller_top100_daily Top10 + category_keyword_daily Top20`
- **输出**（严格 JSON）：
  - `title_ru` 主标题（150-200 字符）
  - `title_alt_ru` 2 个备选标题
  - `keywords_ru` ≥10 个俄语关键词
  - `bullet_points_ru` 5 个卖点（强制 `关键词:解释` 格式）
  - `description_ru` 3-5 段详情
  - `image_brief` **强制 5 张图**（CTR 主图 / 规格场景 / 使用场景 / 卖点对比 / 信任背书）
  - `pricing_advice` 锚定价 + 促销价 + 中文解释
- **API**：`POST /api/agents/listing`

#### 7.9 EcommerceOperatingAgent（编排器 ⭐ 阶段四核心）
- **不是聊天 Agent，是工作流编排器**
- **状态机**（7 个状态）：
  ```
  DISCOVERED/SELECTED → SOURCING → SOURCE_FOUND
                    → PROFIT_CHECKING → PROFIT_PASS/PROFIT_FAIL
                    → LISTING_PREPARING → READY_FOR_REVIEW
  ```
- **终态**（不再推进）：`READY_FOR_REVIEW / REJECTED / PROFIT_FAIL / LISTED / MONITORING`
- **两种调用**：
  - `advance()`：推进一步
  - `run_full()`：连续推进到终态（5-10 分钟）
- **API**：
  - `POST /api/orchestrator/advance`
  - `POST /api/orchestrator/run-full`
  - `GET /api/orchestrator/state-machine`

---

## 8. 工具与服务

### 8.1 ReAct 工具（8 个，供 SourcingReActAgent 调用）

| # | 工具名 | 性质 | 数据源 | 是否需 LLM |
|---|--------|------|--------|-----------|
| 1 | `generate_1688_keywords` | 文本扩展 | 规则字典 | ❌ 当前 stub |
| 2 | `search_1688_products` | 数据查询 | `1688_search/<keyword>.csv` | ❌ |
| 3 | `parse_1688_product_detail` | 数据查询 | `1688_detail/<id>.json` 或 search CSV 回退 | ❌ |
| 4 | `compare_product_similarity` | 相似度 | 当前文本 jaccard | ❌（待升级 CLIP） |
| 5 | `evaluate_supplier` | 评分公式 | 输入参数 | ❌ |
| 6 | `calculate_profit` | 利润公式 | 输入参数 | ❌（委托 ProfitCalculator） |
| 7 | `rank_sourcing_candidates` | 加权排序 | 输入参数 | ❌ |
| 8 | `save_sourcing_result` | 数据库写入 | supplier_candidate | ❌ |

**所有 8 个工具都是确定性的**——LLM 不会在工具内部"思考"，它只是按确定性规则计算或读数据库。LLM 的"智能"全在工具之间的**调度决策**上。

### 8.2 服务层

#### ProfitCalculator
```python
# 公式
RUB_TO_CNY = 0.078    # 1₽ ≈ 0.078 元
sell_cny  = sell_rub * RUB_TO_CNY
costs = purchase + domestic_shipping(3) + first_mile(weight*35元/kg)
       + fx_loss(2%) + commission(15%) + ad_reserve(8%) + return_loss(5%)
profit = sell_cny - total_cost
profit_rate = profit / sell_cny
verdict = 通过(>=30%) / 勉强(15-30%) / 不通过(<15%)
```

返回多档售价对比（0.8x / 1.0x / 1.2x / 1.5x 目标价）。

#### SeerfarImporter
```python
imp = SeerfarImporter(db_path="data/seerfar.db", platform="OZON")
imp.import_directory(Path("data/date_now/"))   # 一键扫目录
imp.import_csv(Path("Seerfar-XXX.csv"))        # 单文件

# 自动：
# - 从文件名抠 snapshot_date
# - 识别数据类型
# - 解析 ₽/% /g /L 后缀
# - 中文类目反查 category_id
# - 写 raw_import_file 元数据
# - 重导自动 DELETE + INSERT
```

---

## 9. 数据流全景

### 9.1 完整链路

```
┌─────────────────────────────────────────────────────────────────────┐
│ Step 0  日常数据采集（运营手工 / 后续可自动化）                       │
│         Seerfar 后台导出 5 份 CSV → 落到 data/date_now/              │
└──────────────────────────┬──────────────────────────────────────────┘
                           ▼
┌─────────────────────────────────────────────────────────────────────┐
│ Step 1  数据入库                                                     │
│         python import_seerfar.py                                     │
│         5 CSV → 700 行入 category_daily / seller_top100_daily /      │
│         category_keyword_daily                                       │
└──────────────────────────┬──────────────────────────────────────────┘
                           ▼
┌─────────────────────────────────────────────────────────────────────┐
│ Step 2  选品（人工或自动触发）                                       │
│         POST /api/agents/product-selection                          │
│         ProductSelectionAgent 从 200 个类目选 5-10 个 → 落候选表     │
└──────────────────────────┬──────────────────────────────────────────┘
                           ▼
┌─────────────────────────────────────────────────────────────────────┐
│ Step 3  对每个候选触发编排器                                          │
│         POST /api/orchestrator/run-full                             │
│         (循环 5-10 分钟)                                             │
│                                                                     │
│         状态机推进：                                                 │
│         SELECTED                                                    │
│            ↓ 调 SourcingReActAgent (~3 min, 17-22 步)               │
│         SOURCE_FOUND                                                │
│            ↓ 调 ProfitCalculator (秒级)                              │
│         PROFIT_PASS / FAIL                                          │
│            ↓ 调 ListingAgent (~30 秒)                                │
│         READY_FOR_REVIEW                                            │
└──────────────────────────┬──────────────────────────────────────────┘
                           ▼
┌─────────────────────────────────────────────────────────────────────┐
│ Step 4  人工审核 → Ozon 后台上架                                     │
│         前端打开 react_replay.html 看完整上架包                       │
│         （俄语标题 + 5 张图 brief + 定价 + 货源信息）                 │
└─────────────────────────────────────────────────────────────────────┘
```

### 9.2 1688 数据源策略

```
SourcingReActAgent 调 search_1688_products(keyword="婴幼儿短裤")
                         ↓
              backend/data/raw/1688_search/婴幼儿短裤.csv 存在？
                  ┌──────┴──────┐
                  ↓ 是          ↓ 否
            读 CSV 返回      回退到 stub mock
            data_source=    data_source=
              "csv"          "stub"
```

→ 建议跑选品后，针对选出的候选**人工/半自动**导出 1688 CSV 到 `1688_search/<候选中文名>.csv`，让 SourcingReAct 用真实数据。

---

## 10. API 端点全清单

### 10.1 Dashboard
| 方法 | 路径 | 状态 | 说明 |
|------|------|------|------|
| GET | `/api/dashboard/bootstrap` | ✅ | 页面初始化 |
| GET | `/api/dashboard/overview` | ✅ **新实现** | 真实 KPI + 4 榜单 + 市场温度 |

### 10.2 Categories
| 方法 | 路径 | 状态 |
|------|------|------|
| GET | `/api/categories/tree` | ✅ |
| GET | `/api/categories/tree-root` | ✅ |
| GET | `/api/categories/children` | ✅ |
| GET | `/api/categories/search` | ✅ |
| GET | `/api/categories/{id}/summary` | ✅ |
| GET | `/api/categories/{id}/market-analysis` | ✅ |
| GET | `/api/categories/{id}/l3-decision` | ✅ |
| GET | `/api/categories/{id}/competitors` | ✅ |
| GET | `/api/categories/{id}/keywords` | ✅ |
| GET | `/api/categories/{id}/trend` | ✅ |

### 10.3 Pools
| 方法 | 路径 | 状态 |
|------|------|------|
| GET | `/api/pools/list` | ✅ |
| POST | `/api/pools/add` | ✅ |
| DELETE | `/api/pools/remove` | ✅ |
| POST | `/api/pools/batch-add` | ✅ |

### 10.4 Imports
| 方法 | 路径 | 状态 |
|------|------|------|
| POST | `/api/import/category-daily` | ⏸ stub（用命令行 `import_seerfar.py` 代替） |
| POST | `/api/import/seller-top100` | ⏸ stub |
| POST | `/api/import/sku-keyword` | ⏸ stub |
| POST | `/api/import/category-keyword` | ⏸ stub |
| POST | `/api/import/category-tree` | ⏸ stub |
| GET | `/api/import/files` | ✅ |

### 10.5 Analysis
| 方法 | 路径 | 状态 |
|------|------|------|
| POST | `/api/analysis/recalculate` | ⏸ stub（评分规则未实现） |
| GET | `/api/analysis/opportunity-ranking` | ✅（无数据时返回空） |
| GET | `/api/analysis/risk-ranking` | ✅（同上） |
| GET | `/api/analysis/feedback-reconcile` | ✅ 预测 vs 实际对账 + 偏差归因分解 |
| POST | `/api/analysis/scorer-calibration/apply` · `/reset` | ✅ 权重校准应用/回滚（归因门控） |
| GET | `/api/analysis/decision-insights` | ✅ 决策画像 + 接受/拒绝特征对比 |
| POST | `/api/analysis/reflect` | ✅ 跑一轮反思（决策→经验，强化/推翻/剪枝） |
| GET | `/api/analysis/selection-coverage` | ✅ **新** 幸存者偏差体检 + ML 就绪度门闸 |

### 10.6 Agents（10 个 Agent 全部接通）
| 方法 | 路径 | Agent | 状态 |
|------|------|-------|------|
| GET | `/api/agents/health` | OllamaClient | ✅ |
| POST | `/api/agents/warmup` | ⭐ 主动预热 | ✅ |
| POST | `/api/agents/category-diagnosis` | CategoryDiagnosisAgent | ✅ |
| POST | `/api/agents/market-brief` | MarketBriefAgent | ✅ **新** |
| POST | `/api/agents/category-strategy` | CategoryStrategyAgent | ✅ **新** |
| POST | `/api/agents/competitor-analysis` | CompetitorAnalysisAgent | ✅ **新** |
| POST | `/api/agents/keyword-suggestion` | KeywordSuggestionAgent | ✅ **新** |
| POST | `/api/agents/product-selection` | ProductSelectionAgent | ✅ |
| POST | `/api/agents/sourcing` | SourcingReActAgent | ✅ |
| POST | `/api/agents/listing` | ListingAgent | ✅ |
| GET | `/api/agents/reports` | 历史报告 | ✅ |
| GET | `/api/agents/sourcing/tasks` | 找货源任务列表 | ✅ |
| GET | `/api/agents/sourcing/tasks/{id}` | 任务详情 + 步骤 | ✅ |

### 10.7 Services
| 方法 | 路径 | 状态 |
|------|------|------|
| POST | `/api/services/profit` | ✅ |

### 10.8 Candidates
| 方法 | 路径 | 状态 |
|------|------|------|
| GET | `/api/candidates` | ✅ |
| GET | `/api/candidates/{id}` | ✅ |

### 10.9 Orchestrator
| 方法 | 路径 | 状态 |
|------|------|------|
| POST | `/api/orchestrator/advance` | ✅ |
| POST | `/api/orchestrator/run-full` | ✅ |
| GET | `/api/orchestrator/state-machine` | ✅ |

### 10.10 杂项
| 方法 | 路径 | 状态 |
|------|------|------|
| GET | `/health` | ✅ |
| GET | `/docs` | ✅ FastAPI 自动文档 |
| GET | `/api/tasks/logs` | ⏸ stub |

---

## 11. 前端

### 11.1 react_replay.html ⭐ 推荐

```
┌────────────── Header ───────────────────────────┐
│ 🤖 外贸电商运营 Agent  [Ollama up] [API]         │
├──────────┬──────────────────────────────────────┤
│ 🏠 总览  │ ← 点击进入市场总览                    │
│          │                                      │
│ 候选商品 │ ← 点候选查看完整 4 阶段状态           │
│ □ cand1  │                                      │
│ □ cand2  │ Tabs: 总览 | ReAct 步骤 | 供应商 |   │
│ □ cand3  │       利润 | 上架包 | 原始数据        │
└──────────┴──────────────────────────────────────┘
```

#### 市场总览页（新增）
- 9 KPI 大格子（类目总数 / 增长数 / 高机会 / 高风险 / 跨境友好 / 平均增长 / 退货 / 跨境）
- 类目树层级 + 候选状态汇总
- 4 张榜单（机会 / 跨境 / 风险 / 变化），每条可点
- **点榜单某行** → 一键 AI 诊断弹窗
- **📰 生成今日市场简报** 按钮 → MarketBriefAgent 输出展开

#### 候选详情页
- 5 阶段进度条（选品 → 找货源 → 利润 → 上架 → 待复核）带颜色编码
- ⏵ 推进一步 / ⏭ 全流程跑完 / ⟳ 刷新
- **6 个 Tab**：
  - 总览（状态 + 任务 + Top 3 供应商 + 利润速览 + 标题预览）
  - ReAct 步骤（折叠时间线，每步 thought/action/observation）
  - 供应商（完整表格，相似度 + 供应商分进度条）
  - 利润（大数字 + 成本拆解 + 4 档售价对比）
  - 上架包（俄语标题 + 关键词云 + 卖点 + 详情 + 图片 brief + 定价）
  - 原始数据（JSON 调试）

### 11.2 dashboard.html（旧版，2710 行）

待重构接通真实数据。当前仍是 mock。

---

## 12. 启动与运维

### 12.1 首次启动

```powershell
# 1. 安装依赖
cd C:\Users\yunchen12\Desktop\project2\backend
pip install -r requirements.txt

# 2. 安装 Ollama + 拉模型
# 下载: https://ollama.com/download/windows
ollama pull qwen3.5:latest

# 3. 导入类目树（17073 行，仅需一次）
python seed_tree.py

# 4. 导入 Seerfar CSV（把当天 5 个 CSV 放到 data/date_now/ 后跑）
python import_seerfar.py

# 5. 启动 API 服务
uvicorn main:app --reload --port 8000

# 6. 浏览器打开
# - 主前端: 双击 C:\Users\yunchen12\Desktop\project2\react_replay.html
# - API 文档: http://localhost:8000/docs
```

### 12.2 每日运营 SOP

```
┌─ 早 ────────────────────────────────────────────────────┐
│ 1. Seerfar 后台导出 5 份 CSV → data/date_now/           │
│ 2. python import_seerfar.py                            │
│ 3. 浏览器看 react_replay.html → 市场总览                 │
│ 4. 点 "📰 生成今日市场简报"                              │
└─────────────────────────────────────────────────────────┘

┌─ 上午 ──────────────────────────────────────────────────┐
│ 5. curl POST /api/agents/product-selection (30s)        │
│    → 5-10 个候选自动写入 product_candidate              │
└─────────────────────────────────────────────────────────┘

┌─ 中午 ──────────────────────────────────────────────────┐
│ 6. 对每个候选去 1688 搜，导出 CSV 到                     │
│    backend/data/raw/1688_search/<候选名>.csv             │
└─────────────────────────────────────────────────────────┘

┌─ 下午 ──────────────────────────────────────────────────┐
│ 7. 对每个候选跑 orchestrator/run-full (~5-8 分钟/个)    │
│ 8. 完成的候选状态变 READY_FOR_REVIEW                    │
│ 9. 前端点开看俄语 listing → 复制到 Ozon 后台            │
└─────────────────────────────────────────────────────────┘
```

### 12.3 命令行工具一览

```powershell
# 数据
python import_seerfar.py                              # 导入今日 5 份 CSV
python import_seerfar.py <某文件>                      # 导入单文件

# 候选 CRUD
python 2.py                                           # 查看 cand_test_001
python 2.py reset                                     # 重置 cand_test_001
python 2.py delete                                    # 删除

python reset_candidate.py                             # 列出所有候选
python reset_candidate.py <cand_xxx>                  # 重置某个
python reset_candidate.py all                         # 重置所有
python reset_candidate.py <cand_xxx> --keep-extra     # 保留历史结果

python view_candidate.py                              # 看 cand_test_001 完整数据
python view_candidate.py <cand_xxx>                   # 看指定候选

python view_suppliers.py                              # 最近 10 条供应商
python view_suppliers.py <task_id>                    # 看某任务的全部供应商
```

### 12.4 性能数据

| 操作 | 耗时 | 备注 |
|------|------|------|
| Seerfar 导入 700 行 | ~2 秒 | 单线程批量 INSERT |
| Ollama 冷启动 | 60-90 秒 | 首次加载模型；用 warmup 提前 |
| MarketBrief | 15-30 秒 | 单次 LLM 调用 |
| ProductSelection | 18 秒 | 200 类目 → 5 候选 |
| CategoryDiagnosis | 15-30 秒 | 单类目 |
| SourcingReAct 完整 | 2-4 分钟 | 17-22 步 LLM 调用 |
| ProfitCalculator | <1 秒 | 纯公式 |
| Listing | 20-40 秒 | 单次 LLM 调用，输出长 |
| Orchestrator run_full | 5-8 分钟 | 串联所有 |

---

## 13. 典型业务场景

### 场景 1：日常选品 + 全自动产出上架包

```powershell
# 1. 导今日数据
python import_seerfar.py

# 2. 选品
curl -X POST http://localhost:8000/api/agents/product-selection ^
  -H "Content-Type: application/json" ^
  -d "{\"platform\":\"OZON\",\"min_growth_rate\":0.10,\"max_return_rate\":0.35,\"limit_pick\":5}"
# → 返回 5 个候选 ID

# 3. 准备 1688 数据（去 1688 搜，导 CSV 到 data/raw/1688_search/<候选名>.csv）

# 4. 跑全流程（每个候选 5-8 分钟）
curl -X POST http://localhost:8000/api/orchestrator/run-full ^
  -d "{\"candidate_id\":\"cand_xxx\",\"target_price_rub\":1290}"

# 5. 看结果
python view_candidate.py cand_xxx
```

### 场景 2：研究某个类目要不要做

```powershell
# 类目市场策略
curl -X POST http://localhost:8000/api/agents/category-strategy ^
  -d "{\"category_id\":\"15621031_200001520_98449\"}"

# 竞品深度分析
curl -X POST http://localhost:8000/api/agents/competitor-analysis ^
  -d "{\"category_id\":\"15621031_200001520_98449\"}"

# 关键词建议
curl -X POST http://localhost:8000/api/agents/keyword-suggestion ^
  -d "{\"category_id\":\"15621031_200001520_98449\"}"
```

### 场景 3：单独看俄语 listing

如果只是想给已有候选生成俄语上架包：

```powershell
curl -X POST http://localhost:8000/api/agents/listing ^
  -d "{\"candidate_id\":\"cand_xxx\",\"price_range_rub\":\"990-1490 RUB\"}"
```

---

## 14. 当前实施进度

### 14.1 业务链 11 步覆盖率

```
[1] Seerfar 数据选品           ████████████████ 100%
[2] 判断市场机会（评分）         ████████████████ 100%
[3] 1688 找供应商               ████████████████ 100%
[4] 工厂沟通 / 报价跟踪          ████████░░░░░░░░  50%   缺谈判日志 / 报价版本
[5] 利润 + 物流测算             ████████████████ 100%
[6] 跨境 vs 本土模式判定         ████████████████ 100%  mode_advisor + 双费率
[7] 俄语商品卡 + 图片 brief     ████████████████ 100%
[8] 上架到 Ozon                ███████░░░░░░░░░  45%   接入层(client/publisher/端点/表)已建+mock可跑，真实待凭证+类目+图片
[9] 跟单履约（订单/仓/物流）     ██████████░░░░░░  65%   表格级（订单/物流/库存）已建，缺自动拉单
[10] 复盘销量/退货/评价          ██████░░░░░░░░░░  40%   对账+记忆反思已通，缺真实回流数据
[11] 好品补货 / 差品淘汰         ██████████░░░░░░  65%   restock_advisor 决策引擎已建，缺回流驱动
```

**当前能力线**：✅ 选品 → 找货源 → 写商品卡 → 表格级履约 → 补货决策 → Ozon 上架接入层(mock/real adapter 已建)  ⛔ 真实稳定上架/订单回流（卡 Ozon 凭证、类目属性、图片公网托管、回流数据）

### 14.2 模块完成度

```
阶段一：固定分析 Agent           ████████████████ 100% (5/5)
阶段二：选品决策 Agent           ████████████████ 100% (1/1)
阶段三：ReAct 找货源 Agent       ████████████████ 100% (1/1 + 8 工具)
阶段四：编排 + 利润 + Listing    ████████████████ 100% (3/3)
阶段五：履约层 (订单/物流/库存)  ██████████░░░░░░  65% (表格级已建，缺 Ozon 自动拉单)
阶段六：记忆 + 决策层            ████████████░░░░  80% (agent_memory + Planner + restock_advisor)
阶段七：反馈回流 (销量/评价)     ██████░░░░░░░░░░  40% (对账+反思通，缺真实回流)

数据：
  Seerfar CSV 导入             ████████████████ 100% (6 种 → 12000 行)
  1688 半自动 CSV              ████████░░░░░░░░  60% (脚手架 + 6 份)
  类目树导入                   ████████████████ 100% (17073 行)
  评分规则（analysis_score）   ████████████████ 100% (CategoryScorer + 130 单元测试)

前端：
  react_replay.html SPA        ████████████████ 100% (市场总览 + 候选回放)
  dashboard.html               ██████████████░░  85% (评分回灌已接，按钮已绑)
  selection_dashboard.html     ████████████████ 100% (5-28 新增，含 Top 榜 + diff banner)
  ozone_dashboard.html         ░░░░░░░░░░░░░░░░   - (旧版备份，不维护)

工具升级：
  CLIP 图片相似度             ░░░░░░░░░░░░░░░░   0% (文本 jaccard 占位)
  实时汇率                    ████████████████ 100% (exchange_rate service)
  1688 真实爬虫               ░░░░░░░░░░░░░░░░   0% (半自动 CSV)

生产化：
  异步任务 + 状态轮询          ████████████████ 100% (BackgroundTasks + pipeline-runs)
  WB 平台支持                  ████████░░░░░░░░  60% (配置 + 类目树 OK，缺 CSV 数据)
  权限/多用户                  ████████░░░░░░░░  50% (RBAC 已建，写接口覆盖需补齐)
  Ozon Seller API 接入         ████████░░░░░░░░  50% (client/publisher/mock/real 分支已建，真实凭证与字段仍待坐实)
```

### 已端到端验证的候选

| 候选 ID | 类目 | 目标售价 | 最终状态 | 利润率 | 俄语 listing |
|---------|------|---------|---------|--------|-------------|
| cand_test_001 | 儿童车载方向盘玩具 | 1290₽ | READY_FOR_REVIEW | 35.8% | ✅ |
| cand_20260522_2021f471 | 婴幼儿短裤 | 1290₽ | READY_FOR_REVIEW | 35.8% | ✅ |
| cand_20260522_b3b388be | 婴幼儿长裤 | 1290₽ | READY_FOR_REVIEW | 40.3% | ✅ |
| cand_20260522_b7fbe9fd | 宽袜圈 | 290₽ | PROFIT_FAIL → 待修复后重跑 | -0.3% | ⏸ |
| cand_20260522_1f4a5b26 | 带檐帽 | 690₽ | READY_FOR_REVIEW | 28.3% | ✅ |
| cand_20260522_481c597d | 婴幼儿T恤 | — | SELECTED → 待跑 | — | — |

---

## 15. 已知问题与技术债

### 真 bug

| 严重度 | 描述 | 位置 | 状态 |
|--------|------|------|------|
| 🔴 | Orchestrator weight_g 默认 300g 导致宽袜圈被误判 PROFIT_FAIL | `orchestrator._handle_profit_check` | ✅ 已修复（3 级回退） |
| 🟡 | `supplier_candidate.final_score` 大部分为 NULL，LLM 调 save 时漏掉 | `tools/sourcing_tools.py:save_sourcing_result` | ✅ 已修（save 时自动补算 final_score/profit_score） |
| 🟡 | category_daily 199 行（预期 200，1 行重复 INSERT OR REPLACE） | `seerfar_importer._import_category_daily` | ⏸ 不影响 |
| 🟢 | dashboard `filter` 参数已校验但未实现分类过滤 | `main.py:dashboard_overview` | ⏸ 后续 |

### 设计取舍

| 项目 | 当前方案 | 限制 | 后续 |
|------|---------|------|------|
| 1688 数据 | 半自动 CSV | 用户要手动导出 | Playwright 自动化 |
| 图片相似度 | 文本 jaccard | 不精确 | 接 CLIP |
| 汇率 | 写死 0.078 | 真实波动 ±5% | 接实时 API |
| qwen3.5 thinking | 已关闭 | 推理质量略降 | （已是最佳实践） |
| 候选 ID 生成 | uuid4 | 不可读 | 可换语义 ID |
| API 同步阻塞 | run_full 阻塞 5-10 min | 不能并发 | BackgroundTasks |
| 评分规则层 | 未实现 | analysis_category_score 全空 | 写一个权重模型 |

### 2026-06-08 工程复核新增

| 严重度 | 问题 | 影响 | 后续 |
|---|---|---|---|
| P0 | Web 镜像依赖 `selection_data.js` / `data/`，但这些是生成或未跟踪资产 | 干净 checkout / CI 构建 Web 镜像可能失败 | 把生成步骤写进 Dockerfile/CI，或改为运行时挂载/下载 |
| P0 | 静态页 API 地址写死 `http://localhost:8000` | 远端访问时浏览器会请求用户本机，不走 Nginx `/api` 反代 | 改为同源相对路径 `/api`，保留本机覆盖开关 |
| P0 | `AUTH_ENABLED=true` 也只保护了部分写接口 | 导入、重算、Listing、流水线、编排器等高风险入口仍可能裸奔 | 为所有写接口补 `Depends(require(...))`，加 AST/测试守护 |
| P0 | K8s/Postgres 配置和运行时代码不一致 | migration 跑 PG，但业务 API 仍读写 SQLite，可能形成双库 | 统一数据访问层，让运行时代码真正吃 `DATABASE_URL` |
| P1 | 图片托管代码需要 `IMAGE_HOST_*` + `boto3`，full compose 配的是 `S3_*` | 真实上架图片 URL 可能无法生成，Ozon real publish 被挡 | 统一 env 命名，把 `boto3` 放进生产依赖 |
| P1 | 本地 `alembic current` 为 `0002_rbac`，head 为 `0007_decision_ope_cols` | SQLite 靠 `init_db()` 补列能跑，但 migration 状态不干净 | 对本地库执行迁移/标记，或明确 SQLite 运行库不受 Alembic 管 |

### Hashtag 未导入

`Seerfar-Hashtag20260522_200.csv` 暂未导入，因为它和 `Market` 都映射 `category_keyword_daily` 但字段不全。后续可加个 `keyword_type` 列区分。

---

## 16. 未完成功能与路线图

> 按"补全业务链下半场"的顺序排，每一项都对应 11 步业务链里的一步。
>
> **进度更新（2026-06-08）**：阶段五（模式分叉/Step6）、阶段七（履约层/Step9 表格级）、阶段九（补货淘汰/Step11 规则引擎）已落地；另新增记忆、决策事件、偏好模型、OPE、Ozon 属性补齐和内容评分反馈环。当前不是“唯一卡凭证”，而是同时卡 **Ozon 凭证/类目属性/图片公网托管/订单回流/生产鉴权/数据库运行态统一**。下方详细计划保留为设计存档。

### 阶段五：模式分叉（Step 6） — ✅ 已完成（2026-05-28）

把"跨境测新 / 本土放量"的业务策略落进代码。**已落地**，下为当时蓝图。

1. `product_candidate.sourcing_mode` 字段：`CROSSBORDER_FBP` / `DOMESTIC_FBS` / `UNDECIDED`
2. **模式建议规则**（写在 `services/mode_advisor.py`）：
   - 新进 A 级 + 评论数 < 1500 + 单件重量 ≤ 1kg → 建议跨境
   - 已 SOLD 30+ 天 + 退货率 < 25% + 月销稳定 → 建议本土
   - 季节性强 + 头部品牌集中 → 谨慎，标 UNDECIDED
3. `ProfitCalculator` 双模式：
   - 跨境：含头程 ¥/kg + 集运费 + 跨境佣金 + 退货损耗（高）
   - 本土：含一次性头程 + 俄罗斯仓储月费 + 本土佣金 + 退货损耗（低）
4. `ListingAgent` 注入模式：
   - 跨境模板强调"国际航空直邮 7-14 天"
   - 本土模板强调"莫斯科仓 3 天到货"
5. selection_dashboard 显示模式 chip：🌐跨境 / 🏠本土

### 阶段六：Ozon 上架闭环（Step 8）

3-5 天，需要 Ozon Seller API key。

1. `services/ozon_client.py`：Seller API 包装（auth + 重试 + 限频）
2. `product_listing` 表：本地 candidate 与 Ozon `product_id` 的映射
3. `POST /api/listing/publish/{candidate_id}` → 调 Ozon API 创建商品
4. `product_candidate.status` 流转：`READY_FOR_REVIEW` → `PUBLISHING` → `LISTED`

### 阶段七：履约层（Step 9） — ✅ 表格级已完成（2026-05-30）

**已落地**：`sales_order` / `shipment` / `inventory_item` 三表 + `fulfillment_service`（建包裹推 SHIPPED、签收联动 DELIVERED、本土单出库自动扣库存）+ `fulfillment_dashboard.html`。
**仍缺**：与 Ozon 自动拉单对接（卡阶段六凭证）；跨境跟单工作台 UI 可深化。
下为当时蓝图：

1. ✅ **订单表** `sales_order`：order_id / candidate_id / sku / mode / qty / price / status
2. ✅ **物流表** `shipment`：order_id / tracking_no / carrier / shipped_at / delivered_at
3. ✅ **库存表** `inventory_item`：candidate_id / warehouse / on_hand / reserved / reorder_point
4. 🟡 **跨境跟单工作台**：看板已有列表与状态，出货确认/贴单流程待深化
5. ✅ **本土仓监控**：低库存预警（`low-stock`）+ 补货周期估算（`restock_advisor`）

### 阶段七.5：记忆 + 决策层 — ✅ 已完成（2026-05-30）

- **长期记忆** `agent_memory` + `services/memory_service.py`：`recall()` 回喂 prompt，`reflect_from_feedback()` 盘活反馈表，`BaseAgent.USE_MEMORY` 开关
- **自主决策** `agents/planner.py`：ReAct 把现有 agent 包成工具自主调度，与 orchestrator 状态机并存
- **缺**：短期会话持久化 + embedding 语义检索（`embedding` 列已预留）

### 阶段八：反馈回流（Step 10）

3-5 天，是评分模型自我校准的前提。

1. `services/ozon_seller_pull.py`：拉自家成交 / 评价 / 退货 / 广告 ROI
2. `actual_performance` 表：candidate_id / sales / revenue / return_rate / actual_margin / review_avg
3. **评估对比**：`estimated_*` vs `actual_*`，在 candidate 详情页并排
4. **评分校准 Agent**：每周读 actual_performance，调整 scorer 权重

### 阶段九：补货 / 淘汰 Agent（Step 11） — ✅ 决策引擎已完成（2026-05-30）

**已落地**：`services/restock_advisor.py`——动销速度（近 N 天 `sales_order`）+ 评分 + 反馈 → **RESTOCK / HOLD / DISCONTINUE** + 建议补货量；`record_decisions()` 回流 `agent_memory`；端点 `/api/restock/advice`；Planner 工具 `run_restock_advice`。
**仍缺**：真实成交回流数据驱动（依赖阶段六/八）。原蓝图：

1. ✅ **补货决策规则**：可用量 ≤ 水位 或 覆盖天数 < 前置期+安全期 → RESTOCK
2. ✅ **淘汰决策规则**：试销 fail 或（老库存 + 零动销 + 评分弱）→ DISCONTINUE

### 阶段十：长期增强（背景任务）

1. **多用户 / 权限**：登录系统
2. **生产部署**：Docker + PostgreSQL 替换 SQLite
3. **价格自动追踪**：竞品价格变化 → 自动调价建议
4. **CLIP 图片相似度**：替换 `compare_product_similarity` 的 jaccard stub
5. **1688 真实爬虫**：Playwright 替换半自动 CSV

### 阶段十一：OpenClaw 入口层（自然语言操作台）— 🅿️ 延后立项

> **定位**：第三层"入口层"——用自然语言指挥系统。**代码管能不能做、记忆决策管该不该做、OpenClaw 管你怎么指挥它做。**
> OpenClaw 不做业务大脑（业务大脑是 Memory Manager + Decision Engine + DB），它是 Agent 操作台。

**为什么延后（不是 v1）**：它是"方向盘"不是"发动机"。当前真正阻塞是 Step 8 Ozon API（卡凭证）+ 决策层数据，先点着发动机再装方向盘。且它与已有的 Planner + `tool_registry` 有重叠，过早上会引入"多个决策权威打架"的风险。

**前置条件（满足才启动本阶段）**：
1. ✅ Step 8 Ozon 通道打通（自动拉单回流，让流程真有数据每天跑）
2. ✅ 反馈/偏好捕获在用（agent_memory 有真实偏好数据）—— 已建（decision_service）
3. 每日真在用这套流程（有持续的"指挥"需求，而非一次性）

**分阶段落地（按你给的官方分层，由轻到重）**：
- **第一步**：只用 **Gateway + Tools** ——OpenClaw tool 调已有 FastAPI 端点（如 `run_daily_pipeline` → `POST /api/ops/run-daily-pipeline`），**绝不让它碰业务逻辑**。OpenClaw 是控制层，FastAPI 是执行层。
- **第二步**：加 **Skills**（`SKILL.md` 写死选品规则/审查标准/操作约束）+ **Sessions**（按 `daily-ozon-日期` / `candidate-ID` 组织会话上下文）。
- **第三步**：**Multi-agent routing + Tool policy**——拆 `ecom_ops`（查询/调度）/ `ecom_listing`（只生成不操作账号）等 agent，按 profile 限权；高风险动作（上架提交）强制人工确认。

**权威分工（关键，避免多脑打架）**：
```
OpenClaw routing → 只翻译你的自然语言 → 调一个已存在的入口
orchestrator     → 管确定性主干（选品→货源→利润→listing，不让 LLM 碰）
PlannerAgent     → 管需判断的开放任务（选哪个供应商、失败后怎么办）
```

**业务记忆边界**：选品历史/供应商/listing 版本/否决原因必须放自己的 `agent_memory` + DB（长期可信记忆），**不依赖 OpenClaw 的 session 上下文**（那只是会话连续性）。

**第一版不做**：全自动上架提交、OpenClaw 直接持有 token / 操作浏览器、单 agent 拥有全权限、多聊天渠道（Telegram/WhatsApp）。

> 详细构想与逐能力分析见 [progress/2026-05-30.md](../progress/2026-05-30.md) §8。

---

## 17. 常见问题 FAQ

### Q1: Ollama 报 503 / 504
**A**: qwen3.5 冷启动加载需 60-90 秒，期间会拒绝请求。已加入 5s/15s/30s 退避重试 3 次。如果还是失败：
1. 先调 `POST /api/agents/warmup` 预热
2. 检查 `ollama ps` 看是否模型在内存里
3. `ollama list` 确认 `qwen3.5:latest` 已下载

### Q2: LLM 返回空 content
**A**: 已修复。`payload["think"] = False` 关闭了 qwen3.x 的 thinking 输出。如果还出现，从 `message.thinking` 字段兜底救回。

### Q3: uvicorn --reload 没拿到新代码
**A**: Windows 下偶发。手动操作：
```powershell
# 在 uvicorn 窗口
Ctrl+C
rmdir /s /q agents\__pycache__ services\__pycache__ tools\__pycache__ __pycache__ 2>nul
uvicorn main:app --reload --port 8000
```

### Q4: SourcingReAct 跑到 25 步还没出 Final Answer
**A**: 看 `GET /api/agents/sourcing/tasks/<task_id>` 的 steps 数组：
- 如果 LLM 在评估 4+ 个候选 → prompt 已说"2-3 个"，可能模型太"勤奋"
- 如果已经 rank 完但没 save → 给 prompt 加更强提示
- 实在不行调 `max_steps` 到 30

### Q5: 候选已经 READY_FOR_REVIEW 不能重跑
**A**: 编排器对终态保护。重置：`python reset_candidate.py <cand_xxx>`

### Q6: ProductSelection 报 "no_candidates"
**A**: `category_daily` 没数据。先 `python import_seerfar.py` 导入。

### Q7: 怎么选评分阈值？
**A**: 当前默认：
- 选品筛选：`min_growth_rate=0.10`, `max_return_rate=0.35`, `only_cross_border=False`
- 利润判定：≥ 30% 通过 / 15-30% 勉强 / < 15% 不通过
- 候选机会等级：A+ ≥ 75 / A ≥ 60 / B ≥ 40 / C < 40

按你的业务调整阈值。

### Q8: 前端打开报 CORS 错误
**A**: 后端已设 `allow_origins=["*"]`。如果还报错，确认 uvicorn 在跑（http://localhost:8000/health 能访问）。

### Q9: 怎么换模型？
**A**: 改 `backend/agents/ollama_client.py:22`：
```python
DEFAULT_MODEL = "qwen3.5:latest"  # 改成你想用的
```
要确保 `ollama pull` 过。

### Q10: 数据库在哪？怎么备份？
**A**: `backend/data/seerfar.db`（SQLite 单文件）。备份：
```powershell
copy backend\data\seerfar.db backend\data\seerfar.db.bak.20260522
```

---

## 18. 工程基建（阶段 A→D）

应用功能之外，已落地一批生产化基建（代码 + 配置，可验证部分均已测试，全套 <!--stat:tests-->616<!--/stat--> 单测通过）：

| 维度 | 落地内容 | 关键文件 |
|------|---------|---------|
| **数据层** | SQLAlchemy models（schema 真源）+ Alembic 迁移（0001 baseline → 0007 decision_ope_cols）+ SQLite→PG 迁移脚本；运行态仍以 SQLite `DB_PATH` 为主 | `backend/db/`、`backend/migrations/`、`scripts/migrate_sqlite_to_pg.py` |
| **可观测** | 结构化 JSON 日志（request_id）、Prometheus `/metrics`、Grafana 看板、6 条 SLO 告警 | `backend/logging_config.py`、`backend/metrics.py`、`deploy/monitoring/` |
| **容器化** | API/Web 镜像 + 最小栈 compose + 全栈 compose（PG/Redis/MinIO/Prom/Grafana/网关）+ K8s 清单；Web 生成资产和 K8s 外部依赖仍需补齐 | `deploy/` |
| **鉴权** | RBAC：4 角色（viewer/operator/approver/admin）+ `require()` + 审计表，`AUTH_ENABLED` 默认关；写接口覆盖仍需系统补齐 | `backend/auth/` |
| **异步** | Celery（有 Redis 走 Celery，否则回退 BackgroundTasks）+ 队列分层 | `backend/tasks/` |
| **LLM** | provider 抽象（Ollama / vLLM）+ env 驱动 + token bucket 限流 | `backend/agents/llm_config.py`、`openai_client.py`、`rate_limiter.py` |
| **CI** | GitHub Actions：pytest（PG+Redis）+ ruff + alembic check + 构建推镜像 | `.github/workflows/ci.yml` |

> 这些是**工程能力**就位；真正上线仍需服务器/集群、Ozon 店铺资质、外部数据通道，以及 §15 里列出的 Web 资产、鉴权、数据库、图片托管一致性修复。

---

## 附录 A：Agent 调用示例汇总

```bash
# 阶段一
curl -X POST http://localhost:8000/api/agents/market-brief -d "{\"platform\":\"OZON\"}"
curl -X POST http://localhost:8000/api/agents/category-diagnosis -d "{\"category_id\":\"...\"}"
curl -X POST http://localhost:8000/api/agents/category-strategy -d "{\"category_id\":\"...\"}"
curl -X POST http://localhost:8000/api/agents/competitor-analysis -d "{\"category_id\":\"...\"}"
curl -X POST http://localhost:8000/api/agents/keyword-suggestion -d "{\"category_id\":\"...\"}"

# 阶段二
curl -X POST http://localhost:8000/api/agents/product-selection -d "{\"limit_pick\":5}"

# 阶段三
curl -X POST http://localhost:8000/api/agents/sourcing -d "{\"product_name_cn\":\"...\",\"target_price_rub\":1290}"

# 阶段四
curl -X POST http://localhost:8000/api/agents/listing -d "{\"candidate_id\":\"...\"}"
curl -X POST http://localhost:8000/api/orchestrator/run-full -d "{\"candidate_id\":\"...\",\"target_price_rub\":1290}"

# 服务
curl -X POST http://localhost:8000/api/services/profit -d "{\"purchase_price_cny\":25,\"sell_price_rub\":1290,\"weight_g\":300}"
```

## 附录 B：项目核心理念

> **本系统不是聊天机器人，是分阶段的电商运营 Agentic 系统。**
>
> - **第一阶段** 以数据看板和固定分析 Agent 为核心，完成类目、关键词、竞品和利润的结构化诊断
> - **第二阶段** 引入选品决策 Agent，根据多源数据生成可测商品池
> - **第三阶段** 引入 1688 找货源 ReAct Agent，通过多轮搜索、观察、筛选和利润验证完成货源发现
> - **第四阶段** 形成从选品、采购、利润测算到上架准备的完整电商运营 Agent 工作流

### 核心设计原则

1. **可追溯**：每个 Agent 调用、每个 ReAct 步骤、每次状态变更都落库可回放
2. **可重跑**：状态机 + 重置工具，任何阶段都可以从头来
3. **真实驱动**：所有判断必须基于真实数据，禁止 LLM 编造
4. **混合架构**：确定性计算（Profit）+ 固定 Agent（解释）+ ReAct（探索）按需选择
5. **半自动起步**：1688 数据先半自动，将来再自动化（避免封号风险）

---

**文档结束**

📍 最近一次端到端验证：2026-05-22 婴幼儿长裤 → 1688 找货源 → 40.3% 利润 → 俄语上架包生成
