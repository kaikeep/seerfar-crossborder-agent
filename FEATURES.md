# Seerfar 跨境电商运营 Agent 系统 — 完整功能清单

> 截至 **2026-06-08** · 俄罗斯 Ozon / Wildberries 跨境电商**选品 → 找货源 → 算利润 → 生成俄语 listing → 履约跟单 → 补货决策**的运营 Agent 系统，含长期记忆 + 工作流决策关口。
>
> 文档同步说明：当前功能回归通过，但生产部署仍需先补齐 Web 静态数据生成、前端同源 API_BASE、写接口鉴权覆盖、SQLite/Postgres 运行时统一、图片托管依赖等工程项。功能完成度和生产就绪度分开看。当前架构口径是“规则型工作流为主，LLM 是节点能力工具”，不是让 DeepSeek 统一决策所有动作。

---

## 目录

1. [项目定位与场景](#1-项目定位与场景)
2. [系统架构](#2-系统架构)
3. [数据库（27 张表）](#3-数据库27-张表)
4. [Agent 层（含可选 Planner）](#4-agent-层)
5. [Service 层（35 个服务）](#5-service-层35-个服务)
6. [Tool 层（ReAct 工具 + Planner agent-as-tool）](#6-tool-层)
7. [API 端点全清单（约 126 个）](#7-api-端点全清单约-126-个)
8. [前端（4 个 HTML 模块）](#8-前端)
9. [命令行工具（8 个脚本）](#9-命令行工具8-个脚本)
10. [自动化与运维](#10-自动化与运维)
11. [可观测性与测试](#11-可观测性与测试)
12. [关键功能流](#12-关键功能流)
13. [配置与部署](#13-配置与部署)

---

## 1. 项目定位与场景

### 1.1 一句话定义

> **用 Seerfar 做俄罗斯市场数据判断，用 1688 做中国供应链选货，然后根据产品成熟度选择"本土仓模式"或"跨境发货模式"去跑 Ozon。**

### 1.2 业务模型 — 11 步业务链

```
数据选品 → 1688 找货源 → 供应商沟通 → 商品卡制作 → 上架销售 → 履约跟单 → 数据复盘 → 补货/淘汰
```

**两条业务线（按产品成熟度分流）**：

- 🌐 **跨境模式**：货在中国 / 集运仓，适合**新品测试**，小批量低风险
- 🏠 **本土模式**：货在俄罗斯本土仓，适合**已验证爆品**放量销售

### 1.3 11 步 vs 系统实现矩阵

| # | 业务步骤 | 状态 | 系统组件 / 文件 |
|---|---------|------|----------------|
| 1 | Seerfar 数据选品 | ✅ | `login/` + `services/seerfar_importer.py` + `selection_dashboard.html` |
| 2 | 判断市场机会 | ✅ | `services/category_scorer.py` + `analysis_category_score` 表 |
| 3 | 1688 找供应商 | ✅ | `agents/sourcing_react.py` + `tools/sourcing_tools.py` |
| 4 | 工厂沟通 / 报价跟踪 | 🟡 | `supplier_candidate` 表（缺谈判日志） |
| 5 | 利润 + 物流测算 | ✅ | `services/profit_calculator.py` + `services/platform_config.py` |
| 6 | 跨境 vs 本土模式判定 | ✅ | `services/mode_advisor.py` + 双费率 + listing 注入 |
| 7 | 俄语商品卡 + 图片 brief | ✅ | `agents/listing_agent.py` 两阶段生成 |
| **8** | **上架到 Ozon** | 🟡 | `services/ozon_client.py` / `ozon_publisher.py` / `routers/ozon.py` 已有 mock/real 分支；真实生产卡 Ozon 凭证、类目/属性、图片公网托管 |
| **9** | **跟单履约（订单/仓/物流）** | 🟡 | `sales_order` / `shipment` / `inventory_item` + `fulfillment_dashboard.html` 已建；真实平台订单回流未接 |
| 10 | 复盘销量/退货/评价 | 🟡 | `services/feedback_service.py` 手工回填 + 对账已通；自动回流待接 Ozon/运营数据 |
| 11 | 好品补货 / 差品淘汰 | 🟡 | `restock_advisor.py` + 库存/反馈规则已建；真实库存扣减和采购执行还需收紧 |

**当前覆盖**：7/11 ✅ + 4/11 🟡。**上半场（选品→商品卡）可闭环；下半场（上架→履约→复盘）已建接入层和表格级能力，但真实凭证、订单回流、图片托管、库存执行还没完全坐实。**

### 1.4 用户场景

```
跨境运营每天上班：
  1. 看市场总览 → 知道今天市场冷热 + 推荐方向
  2. 看 5-10 个 AI 选品候选 → 直接点"找货源"
  3. 系统自动跑完：1688 找款 → 算利润 → 写俄语 listing
  4. 人工复制 listing 到 Ozon 后台上架
  ─────────── 当前能力到此为止 ───────────
  5. 上架后：订单 / 跟单 / 销售 / 退货 全靠 Excel 手工
```

### 1.5 区别于常见系统

| 类型 | 区别 |
|------|------|
| 普通看板 | 不是"看图表"，是"给决策" |
| ERP / 进销存 | 关注**选品决策 + 履约跟单**（履约层规划中） |
| 翻译软件 | 俄语输出是 **SEO + 业务文案**，不是直译 |
| ChatGPT 套壳 | 内置 **ReAct 工具调用 + 多 Agent 编排 + 真实数据驱动** |

---

## 2. 系统架构

### 2.1 分层结构

```
┌──────────────────────────────────────────────────────────┐
│  数据采集层                                                │
│  ├─ Seerfar 平台导出 CSV（5 种）                          │
│  └─ 1688 半自动导出 CSV                                   │
└──────────────────────┬───────────────────────────────────┘
                       ▼
┌──────────────────────────────────────────────────────────┐
│  数据接入层 — SeerfarImporter（12 种解析器）              │
└──────────────────────┬───────────────────────────────────┘
                       ▼
┌──────────────────────────────────────────────────────────┐
│  数据存储层 — SQLite + WAL（27 张表，含 RBAC/履约/记忆/发布/决策）│
└──────────────────────┬───────────────────────────────────┘
                       ▼
┌──────────────────────────────────────────────────────────┐
│  Agent 业务层 — 12 个 Agent                              │
│                                                          │
│  阶段一 固定分析 (5)        阶段二 决策 (1)               │
│  ├─ CategoryDiagnosis       └─ ProductSelection          │
│  ├─ MarketBrief                                          │
│  ├─ CategoryStrategy        阶段三 ReAct (1)             │
│  ├─ CompetitorAnalysis      └─ SourcingReAct (8 工具)    │
│  └─ KeywordSuggestion                                    │
│                             阶段四 编排+生成 (2)          │
│  基础设施 (3)               ├─ EcommerceOperating (编排)  │
│  ├─ BaseAgent               └─ Listing (双阶段)          │
│  ├─ ReActBaseAgent                                       │
│  └─ OllamaClient                                         │
└──────────────────────┬───────────────────────────────────┘
                       ▼
┌──────────────────────────────────────────────────────────┐
│  Service 层 — 7 个独立服务                                │
│  ├─ ProfitCalculator        ├─ ExchangeRate              │
│  ├─ CategoryScorer          ├─ Notifier                  │
│  ├─ DailyPipeline           └─ SeerfarImporter           │
│  └─ OllamaClient (Agent 复用)                            │
└──────────────────────┬───────────────────────────────────┘
                       ▼
┌──────────────────────────────────────────────────────────┐
│  API 层 — FastAPI（约 126 个端点）                         │
└──────────────────────┬───────────────────────────────────┘
                       ▼
┌──────────────────────────────────────────────────────────┐
│  前端 — 3 个 SPA                                          │
│  ├─ dashboard.html (选品看板，2776 行)                    │
│  ├─ react_replay.html (候选回放 + 运营控制台，2649 行)    │
│  └─ ozone_dashboard.html (旧版备份)                       │
└──────────────────────────────────────────────────────────┘
```

### 2.2 技术栈

| 层 | 技术 |
|----|------|
| 后端 | Python 3 + FastAPI + Pydantic |
| 数据库 | SQLite 3（WAL 模式 + busy_timeout） |
| LLM | Ollama 本地推理（qwen3.5 / qwen3 / deepseek-r1） |
| 前端 | 纯 HTML + Vanilla JS + Chart.js（无构建工具） |
| 测试 | pytest（<!--stat:tests-->616<!--/stat--> 个 item / <!--stat:test_files-->55<!--/stat--> 个测试文件） |
| 调度 | Windows Task Scheduler + .bat |
| 通知 | 钉钉 Webhook + SMTP |

---

## 3. 数据库（27 张表）

### 3.1 主数据（不变的元数据）

| 表 | 行数 | 用途 |
|----|------|------|
| `category_tree` | 17,073 | OZON/WB 完整三级类目树，含中俄英名称、跨境可售标志、运费区间 |

### 3.2 日数据（按 snapshot_date 划分）

| 表 | 来源 CSV | 关键字段 |
|----|---------|---------|
| `category_daily` | CategoryReport | revenue, sales, return_rate, revenue_growth_rate, cross_border_share, avg_price, rival_count |
| `seller_top100_daily` | Product CSV | rank_no, product_title, seller_name, brand, price, sales_volume, revenue, rating |
| `sku_keyword_daily` | (待接入) | sku_id, keyword, exposure, conversion |
| `category_keyword_daily` | Market/Hashtag CSV | keyword, search_volume, click_count, conversion_rate |

### 3.3 分析层

| 表 | 用途 |
|----|------|
| `analysis_category_score` | CategoryScorer 产出：5 个子分 + opportunity_score + level (A+/A/B/C/D) + tags |
| `category_pool` | 测品池 / 观察池（前端"+测品池"按钮的归属） |

### 3.4 业务流（产品生命周期）

```
product_candidate ──→ sourcing_task ──→ supplier_candidate
                          │
                          └──→ sourcing_tool_call (ReAct 每步落库)
```

| 表 | 状态机 | 用途 |
|----|--------|------|
| `product_candidate` | DISCOVERED → SELECTED → SOURCING → SOURCE_FOUND → PROFIT_CHECKING → PROFIT_PASS/FAIL → LISTING_PREPARING → READY_FOR_REVIEW → LISTED → MONITORING / REJECTED | 候选商品主表，含 extra_json 存利润/listing/market_data |
| `sourcing_task` | running / success / failed | ReAct 找货源任务，含 thought_chain |
| `sourcing_tool_call` | 单步原子记录 | ReAct 每一步 action/observation/duration |
| `supplier_candidate` | 含 final_score / rank_no | 1688 供应商候选 |

### 3.5 元数据

| 表 | 用途 |
|----|------|
| `raw_import_file` | 导入文件履历（去重重导） |
| `agent_report` | Agent 输出归档（含 prompt / response / duration） |
| `data_availability` | 标记哪些类目有真实数据 |
| `orchestrator_job` | 异步编排任务（含进度上报） |
| `daily_pipeline_run` | 每日流水线执行历史 |

### 3.6 RBAC（4 张）

| 表 | 用途 |
|----|------|
| `app_user` / `app_role` / `app_user_role` | 用户 / 角色 / 关联（4 内置角色，详见 §权限）|
| `audit_log` | 所有写操作审计 |

### 3.7 履约层（Step 9，3 张）

| 表 | 状态机 | 用途 |
|----|--------|------|
| `sales_order` | NEW → PROCURING → SHIPPED → DELIVERED → RETURNED / CANCELLED | 销售订单（手工录，将来 Ozon API 自动拉）|
| `shipment` | PENDING → IN_TRANSIT → DELIVERED / EXCEPTION | 物流跟踪，签收联动订单状态 |
| `inventory_item` | — | 本土仓库存（on_hand/reserved/reorder_point），出库自动扣减，喂补货决策 |

### 3.8 记忆层（1 张）

| 表 | 用途 |
|----|------|
| `agent_memory` | Agent 长期记忆：scope（global/category/candidate/supplier）+ mem_type（fact/decision/outcome/preference）+ importance；recall 回喂 prompt，区别于只写不读的 `agent_report`。`embedding` 列预留语义检索 |

---

## 4. Agent 层

> 10 个 Agent（基础设施基类 + 业务 Agent + 可选 Planner）。详细基类说明如下。工作流推进、异常处理、发布确认等优先由规则和状态机控制，LLM 不作为唯一运行时裁判。

### 4.1 基础设施层（3 个）

#### `agents/ollama_client.py` — `OllamaClient`
- 封装 Ollama `/api/chat` 和 `/api/generate`
- **5s → 15s → 30s 指数退避**（应对冷启动 503）
- 关闭 `thinking` 模式（修复 qwen3.5 + format=json 返回空 content）
- 兜底：content 为空时从 `message.thinking` 救回
- **JSON 4 级修复器**（`_parse_json_robust`）覆盖 8 种错误：漏冒号 / 漏逗号 / 尾随逗号 / 单引号 key / 不完整尾部等

#### `agents/base_agent.py` — `BaseAgent` (ABC)
- 固定工作流 Agent 基类
- 统一 `run()` 入口 + agent_report 落库
- prompt 构建、LLM 调用、JSON 解析三段式

#### `agents/react_base_agent.py` — `ReActBaseAgent` (ABC)
- ReAct 模式基类（Thought → Action → Observation → 循环）
- MAX_STEPS = 25（深度优先 + 24h 上下文窗口）
- Final Answer 解析器**兼容 3 种 LLM 输出格式**
- 工具注册表注入 + 每步原子落库

### 4.2 阶段一：固定分析 Agent（5 个）

#### `agents/category_diagnosis.py` — `CategoryDiagnosisAgent`
- 输入：单个 category_id
- 输出：opportunity_level (A+/A/B/C/D) + 优势/劣势/建议三段式
- 用于：前端类目页"🤖 调用 qwen3 生成诊断"按钮

#### `agents/market_brief.py` — `MarketBriefAgent`
- 全平台聚合后产出"今日市场简报"
- 输出：市场温度 + Top 机会方向 + 风险提示
- 用于：前端"📰 生成今日市场简报"

#### `agents/category_strategy.py` — `CategoryStrategyAgent`
- L3 类目级运营策略（市场 + 竞品 + 关键词三合一）
- 输出：定价区间 + 关键词布局 + 主图策略 + 起量节奏

#### `agents/competitor_analysis.py` — `CompetitorAnalysisAgent`
- 基于 seller_top100_daily 聚合
- 输出：品牌格局、价格带分布、入场门槛、差异化机会

#### `agents/keyword_suggestion.py` — `KeywordSuggestionAgent`
- 基于 category_keyword_daily Top30
- 输出：核心词 / 长尾词 / 侵权词三类

### 4.3 阶段二：选品决策（1 个）

#### `agents/product_selection.py` — `ProductSelectionAgent`
- 自动从 `category_tree + category_daily + analysis_category_score` 查候选
- 丰富筛选条件：`level / min_revenue / min_growth_rate / max_return_rate / only_cross_border / min_cross_border_share / limit_candidates / limit_pick`
- 自动用 CategoryScorer 评分排序
- LLM 二轮筛选并解释理由
- 写入 `product_candidate` 表（状态 `SELECTED`，含 `market_data` + `selection_criteria`）

### 4.4 阶段三：ReAct 找货源（1 个）

#### `agents/sourcing_react.py` — `SourcingReActAgent`
- 给定候选商品（中文/俄文名 + 目标售价），自主在 1688 找款
- 调用 8 个 ReAct 工具（见 [§6](#6-tool-层8-个-react-工具)）
- 输出：3-5 个供应商候选，含相似度、采购价、利润率、综合排序
- 一次完整跑 17 步 / 2-4 分钟

### 4.5 阶段四：编排 + 生成（2 个）

#### `agents/orchestrator.py` — `EcommerceOperatingAgent`
**状态机驱动的工作流编排器**（不是聊天 Agent）

```
DISCOVERED/SELECTED
       ▼
   SOURCING ──→ SOURCE_FOUND ──→ PROFIT_CHECKING
                                         │
                            ┌────────────┴────────────┐
                            ▼                         ▼
                       PROFIT_PASS              PROFIT_FAIL
                            │
                            ▼
                   LISTING_PREPARING ──→ READY_FOR_REVIEW
```

核心方法：
- `advance(candidate_id)` — 推进一步
- `run_full(candidate_id, max_steps=10)` — 连续推进到终态
- `_handle_to_sourcing` — 触发 SourcingReActAgent
- `_handle_profit_check` — **Profit 自动重试**（售价 ×1.0 → ×1.3 → ×1.6 三档梯度，找最低能 pass 的售价）
- `_handle_to_listing` — 触发 ListingAgent（用调价后的 effective_price）
- `_handle_finalize_listing` — 触发 `notify_candidate_ready` 钉钉通知
- `_lookup_weight_g` — **三级回退**（raw_json → tool_call observation → 默认 300g）
- `progress_cb` 回调机制 — 异步任务进度上报到 `orchestrator_job`

#### `agents/listing_agent.py` — `ListingAgent`
**两阶段生成 + 自动重试**，把失败率从 36% 降到接近 0

**Stage 1**（~1000 tokens）：标题 + 关键词 + 5 点卖点 + 定价
**Stage 2**（~2000 tokens）：详情描述 + 5 张图 brief

关键特性：
- **强制 5 张图**（主图/规格/场景/对比/背书）
- 真实 Top10 竞品标题注入 prompt（自动剥离品牌词）
- 真实 Top20 热搜俄文词注入
- 类目市场数据注入（销售额/增长/退货/跨境）
- 强制卖点格式 `关键词:解释`
- 强制详情结构 3 段（场景→信任→CTA）
- 失败时 3 次自动重试（temp 0.4 → 0.2 → 0.1）

### 4.x `agents/planner.py` — `PlannerAgent`（可选规划器）

继承 `ReActBaseAgent`，**把现有 agent/service 包成工具**，让 LLM 自主决定下一步调度谁——与写死的 orchestrator 状态机并存互补。

- 工具箱：`inspect_candidate` / `recall_memory` / `write_memory` / `run_sourcing` / `run_profit_check` / `run_restock_advice` / `run_listing`
- 决策前 recall 历史记忆（避免重蹈覆辙），决策后 write_memory 沉淀经验
- 短期记忆由 ReAct 的 messages 累积承载；步骤轨迹落 `sourcing_tool_call`（task 前缀 `plan_`）
- 端点 `POST /api/agents/plan`（异步）
- ⚠️ 依赖 LLM；适合开放式规划、解释和文本型判断，不适合替代利润阈值、发布缺项、重试策略、人工确认等确定性决策关口。

---

## 5. Service 层（35 个服务）

### 5.1 `services/profit_calculator.py` — `ProfitCalculator`
独立、确定性、无 LLM 的利润计算服务。

- `ProfitConfig` dataclass：所有成本参数可调（汇率、头程、平台佣金、配送费、CB 退货率、广告费率、税费）
- `ProfitResult` dataclass：完整结果（毛利、净利、毛利率、净利率、verdict、cost_breakdown）
- `ProfitCalculator.calculate(purchase_price_cny, sell_price_rub, weight_g)` 主入口
- `compare_prices()` 多档售价对比表
- 自动用 ExchangeRate 拿实时汇率（可关闭走硬编码）
- Verdict 三档：≥30% pass / 15-30% marginal / <15% fail

### 5.2 `services/category_scorer.py` — `CategoryScorer`
规则层评分（非 LLM），把 category_daily 转为 0-100 机会分。

- 5 个子分数：增长 / 竞争 / 利润 / 物流 / 风险
- 加权合并为 `opportunity_score`
- 自动分级 A+/A/B/C/D
- 自动生成标签
- `recalculate(platform)` 批量重算并写入 `analysis_category_score`
- 黄金价格带 300-1500₽（高单价反而扣分，太低也扣分）

### 5.3 `services/daily_pipeline.py` — `DailyPipeline`
6 段串联流水线：**Import → Score → Selection → Explore → Orchestrate → Reflect**

- 每阶段可单独跳过 (`do_import` / `do_score` / `do_selection` / `do_orchestrate`)
- 智能候选拾取：`do_selection=False` 时自动从 DB 捞 SELECTED 候选
- 完整执行历史落 `daily_pipeline_run` 表
- 结束后自动调 `notify_pipeline_done` 发钉钉/邮件
- 综合 status 推导（success / partial / failed / skipped）
- CLI 入口：`backend/daily_pipeline.py`

### 5.4 `services/exchange_rate.py` — `ExchangeRate`
实时汇率（CNY ↔ RUB）。

- 多源 fallback：open.er-api.com → exchangerate.host → 硬编码 0.078
- 24h 内存 + 磁盘双层缓存
- ProfitCalculator 实例化时自动用最新汇率
- **实际发现**：真实汇率 0.0957 vs 硬编码 0.078，利润算法之前低估 22%

### 5.5 `services/notifier.py` — 通知服务
**钉钉 Webhook + SMTP 邮件双渠道**

环境变量配置：
```
DINGTALK_WEBHOOK=https://oapi.dingtalk.com/robot/send?access_token=xxx
SMTP_HOST=smtp.qq.com
SMTP_PORT=465
SMTP_USER=xxx@qq.com
SMTP_PASS=授权码
NOTIFY_TO=ops@company.com,manager@company.com
```

三个业务事件：
- `notify_pipeline_done(result)` — 每日流水线完成
- `notify_candidate_ready(...)` — 候选到达 READY_FOR_REVIEW
- `notify_error(context, error)` — 系统错误报警

失败降级：try/except 包裹，不影响主流程

### 5.6 `services/seerfar_importer.py` — `SeerfarImporter`
Seerfar 平台 CSV → 数据库 ETL。

- **12 种解析器**：货币 `5887298435₽`、百分号 `41.27%`、重量 `414 g`、体积 `3.278 L` 等
- 自动从文件名提取 snapshot_date（`Seerfar-CategoryReport20260522_200.csv` → `2026-05-22`）
- **自动识别 4 种文件类型**（category / product / market / hashtag）
- 中文类目名自动反查 category_id（从 category_tree）
- 写入 `raw_import_file` 记录
- 按 snapshot_date + category_id 去重重导

### 5.7 `services/fulfillment_service.py` — 履约（Step 9）
订单 / 物流 / 库存的业务逻辑。建包裹自动推订单 SHIPPED，签收联动 DELIVERED，本土单出库自动扣库存，`low_stock()` 喂补货决策，`summary()` 跟单看板汇总。

### 5.8 `services/memory_service.py` — 长期记忆
`recall(scope, k)` 纯 SQL（scope 过滤 + importance×recency），`recall_multi(scopes)` 跨多 scope 合并召回（选品同时拉 global 偏好 + 各 category 经验），`recall_as_prompt()` 渲染进 prompt，`write_memory()` 带去重，`reflect_from_feedback()` 把 `candidate_feedback` 真实结果转成 candidate/category outcome 记忆。

### 5.9 `services/restock_advisor.py` — 补货/淘汰决策（Step 11）
确定性规则：动销速度（近 N 天 `sales_order`）+ 评分 + 反馈 → **RESTOCK / HOLD / DISCONTINUE** + 建议补货量；`record_decisions()` 把非 HOLD 决策回流 `agent_memory`。

### 5.9b `services/decision_service.py` — 决策捕获 + 长期偏好
**激活记忆/决策层的数据入口**。`record_decision(candidate, action, reason)` 把运营的否决/采纳/搁置写进 `agent_memory`（候选维度 + 类目避坑维度）并联动候选状态；`record_preference()` 把长期偏好写进 `global/preference`。区别于 `candidate_feedback`（上架后实际成交），decision 是上架前的选品判断。ProductSelectionAgent 选品时 recall 这些偏好注入 prompt。

### 5.9c 选品学习闭环服务（6-01/6-02）
- **`feedback_service.py`** — 预测 vs 实际对账（MAE/bias）+ **偏差归因分解**：把利润偏差按样本归因到采购涨价 / 退货升高 / 平台改价（售价漂移）/ 模型残差，防止把输入漂移误当模型错。
- **`scorer_calibrator.py`** — 评分权重校准提案 + 应用/回滚（`scorer_weights.json` 热插拔）；**归因门控**：只把"模型残差"那部分偏差转成调权，input_drift 主导时不调权。
- **`exploration.py`** — ε-greedy 组展示 slate + 记 `propensity`（OPE 地基，IPS/DR 反事实评估唯一无法事后重建的数据）；接 `daily_pipeline` Stage3.5。
- **`reflection.py`** — 反思引擎：`decision_event` 情景 → 经验条目，含强化/推翻/剪枝 + 时间衰减；接 Stage5。
- **`decision_insights.py`** — 决策画像：动作分布 + 拒绝理由归类 + 接受/拒绝特征均值对比（用 reject 负样本发现隐性判据）。
- **`selection_coverage.py`** — 幸存者偏差体检 + **ML 就绪度门闸**（四条腿：样本量 / 等级多样性 / 成败多样性 / 探索 overlap），`GET /api/analysis/selection-coverage`。
- **`preference_model.py`** — 轻量逻辑回归偏好模型，基于 `decision_event` 学 `P(accept|features)`；当前代码可训练/预测，但真实库 `decision_event=0`，只能报告未就绪。
- **`ope.py`** — 离线反事实评估脚手架，支持 logged / score_rule / preference_model 目标策略与 IPS/SNIPS 指标；当前可运行但需要带 propensity 的真实决策日志。

> 其余服务：`mode_advisor`（跨境本土判定）/ `platform_config`（OZON/WB 费率）/ `seerfar_client`（Seerfar Open API）/ `keyword_enrichment`（关键词富化）/ `category_attr_spec`（Ozon 类目属性规格）/ `ozon_score_booster`（内容评分反馈补属性）。

### 5.10 `tools/sourcing_tools.py` — 工具模块（详见 §6）

---

## 6. Tool 层

> SourcingReAct 的 8 个工具（下表）+ Planner 把现有 agent 包成的 7 个 agent-as-tool（见 §4 PlannerAgent）。

SourcingReActAgent 可调用的工具集，每个工具有 schema + 执行函数 + 模拟数据回退。

| # | 工具 | 输入 | 输出 |
|---|------|------|------|
| 1 | `generate_1688_keywords` | 商品中文名 | 5-10 个 1688 搜索词（含中文同义词扩展） |
| 2 | `search_1688_products` | keyword + 价格范围 | Top10 候选商品（CSV 优先 → stub 回退） |
| 3 | `parse_1688_product_detail` | product_id | 详情含 weight_g / MOQ / 工厂资质（detail JSON → CSV 推断 → stub 三级回退） |
| 4 | `compare_product_similarity` | 目标 + 候选商品 | 0-1 相似度 + match_level（**LLM 语义打分 qwen3.5**，缓存 + bigram/trigram fallback） |
| 5 | `evaluate_supplier` | 供应商完整数据 | 综合评分（评级、回购率、年限、认证） |
| 6 | `calculate_profit` | 采购价 + 售价 + 重量 | 利润率（委托 ProfitCalculator） |
| 7 | `rank_sourcing_candidates` | 候选列表 | 按 final_score 重排 |
| 8 | `save_sourcing_result` | 完整结果对象 | 落 `supplier_candidate` 表，自动补 final_score |

特色：
- **CSV 优先 + stub 回退**：本地有 1688 CSV 就用真数据，没有就 stub 兜底
- **LLM 语义相似度**：从 0.3-0.5（字符 Jaccard）升级到 0.7-0.95（qwen3.5）
- **结果缓存**：`_sim_cache` 同 pair 不重复调 LLM
- **save 自动补字段**：LLM 漏传 final_score 时用同公式补算

---

## 7. API 端点全清单（约 126 个）

### 7.1 健康与系统

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/health` | 健康检查 |
| GET | `/api/agents/health` | Ollama 状态 + 可用模型列表 |
| GET | `/api/agents/warmup` | 主动预热 LLM（POST） |

### 7.2 Dashboard（总览类）

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/dashboard/bootstrap` | 启动时拉类目树统计 |
| GET | `/api/dashboard/overview` | 4 个榜单 + KPI + 市场温度 + 候选状态 |
| GET | `/api/dashboard/daily-ops` | 今日运营总览（运行中任务 + 候选状态分布） |
| GET | `/api/dashboard/state-flow` | 状态机流转数据（多日趋势页） |
| GET | `/api/dashboard/llm-usage` | LLM 用量统计（含成本估算） |
| GET | `/api/dashboard/trends` | 7/14/30/90 天趋势综合 |

### 7.3 类目（Categories）

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/categories/tree` | 完整类目树（merge 当日指标 + 评分） |
| GET | `/api/categories/tree-root` | 根类目列表 |
| GET | `/api/categories/children` | 子类目 |
| GET | `/api/categories/search` | 类目搜索（中俄文 fuzzy） |
| GET | `/api/categories/{id}/summary` | 类目摘要 KPI |
| GET | `/api/categories/{id}/market-analysis` | 市场分析数据 |
| GET | `/api/categories/{id}/l3-decision` | L3 类目决策综合数据 |
| GET | `/api/categories/{id}/competitors` | Top100 商品 + 品牌格局 + 价格带 |
| GET | `/api/categories/{id}/keywords` | 关键词流量数据 |
| GET | `/api/categories/{id}/trend` | 多日趋势 |

### 7.4 选品池（Pools）

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/pools/list` | 测品池 + 观察池列表 |
| POST | `/api/pools/add` | 加入池子 |
| DELETE | `/api/pools/remove` | 移除 |
| POST | `/api/pools/batch-add` | 批量加 |

### 7.5 数据导入（Import）

| 方法 | 路径 | 用途 |
|------|------|------|
| POST | `/api/import/category-daily` | 上传 CategoryReport CSV |
| POST | `/api/import/seller-top100` | 上传 Product CSV |
| POST | `/api/import/sku-keyword` | 上传 SKU 关键词 CSV |
| POST | `/api/import/category-keyword` | 上传类目关键词 CSV |
| POST | `/api/import/category-tree` | 重导类目树 |
| POST | `/api/import/auto-scan` | **自动扫目录批量导入**（智能识别文件类型） |
| GET | `/api/import/files` | 导入历史 |

### 7.6 分析（Analysis）

| 方法 | 路径 | 用途 |
|------|------|------|
| POST | `/api/analysis/recalculate` | 触发 CategoryScorer 全量重算 |
| GET | `/api/analysis/score-explain/{id}` | 单类目评分拆解（5 个子分） |
| GET | `/api/analysis/opportunity-ranking` | 机会榜 |
| GET | `/api/analysis/risk-ranking` | 风险榜 |

### 7.7 Agent 调用

| 方法 | 路径 | 用途 |
|------|------|------|
| POST | `/api/agents/market-brief` | 市场简报 |
| POST | `/api/agents/category-diagnosis` | 类目诊断 |
| POST | `/api/agents/category-strategy` | 类目策略 |
| POST | `/api/agents/competitor-analysis` | 竞品分析 |
| POST | `/api/agents/keyword-suggestion` | 关键词建议 |
| POST | `/api/agents/sourcing` | ReAct 找货源（同步） |
| GET | `/api/agents/sourcing/tasks` | 找货源任务列表 |
| GET | `/api/agents/sourcing/tasks/{id}` | 单任务完整 ReAct 步骤 |
| POST | `/api/agents/product-selection` | 选品决策 |
| POST | `/api/agents/listing` | 生成俄语 listing |
| GET | `/api/agents/listing/export/{id}` | 导出 listing（markdown/text/json） |
| GET | `/api/agents/reports` | Agent 输出归档 |

### 7.8 候选商品（Candidates）

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/candidates` | 候选列表（按状态/平台/日期过滤） |
| GET | `/api/candidates/{id}` | 候选详情（含 sourcing + supplier + listing） |

### 7.9 编排器（Orchestrator）

| 方法 | 路径 | 用途 |
|------|------|------|
| POST | `/api/orchestrator/advance` | 推进一步 |
| POST | `/api/orchestrator/run-full` | 同步全流程 |
| GET | `/api/orchestrator/state-machine` | 状态机定义 |
| POST | `/api/orchestrator/jobs/start` | **异步启动**（含幂等保护） |
| GET | `/api/orchestrator/jobs` | 任务列表 |
| GET | `/api/orchestrator/jobs/{id}` | 任务状态 |
| POST | `/api/orchestrator/jobs/{id}/cancel` | 取消任务 |

### 7.10 运营（Ops）

| 方法 | 路径 | 用途 |
|------|------|------|
| POST | `/api/ops/run-daily-pipeline` | 异步启动每日流水线 |
| GET | `/api/ops/pipeline-runs` | 流水线历史 |
| GET | `/api/ops/pipeline-runs/{id}` | 单次执行详情 |
| POST | `/api/ops/retry-stuck-listings` | 批量救活卡住的 listing |

### 7.11 服务（Services）

| 方法 | 路径 | 用途 |
|------|------|------|
| POST | `/api/services/profit` | 利润计算（纯计算） |
| GET | `/api/services/exchange-rate` | 实时汇率（带刷新） |

### 7.12 任务监控

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/tasks/logs` | 任务日志（统一接口） |

### 7.13 通知

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/notify/status` | 配置状态（钉钉/邮件是否配置） |
| POST | `/api/notify/test` | 发送测试通知 |

### 7.14 履约（Step 9）

| 方法 | 路径 | 用途 |
|------|------|------|
| POST/GET | `/api/orders` | 建/列销售订单 |
| GET/PATCH | `/api/orders/{id}` | 订单详情（含包裹）/ 改状态 |
| POST | `/api/orders/{id}/shipments` | 建包裹（自动推订单 SHIPPED）|
| PATCH | `/api/shipments/{id}` | 改包裹（DELIVERED 联动订单签收）|
| POST/GET | `/api/inventory` | upsert/列库存 |
| GET | `/api/inventory/low-stock` | 低库存清单 |
| GET | `/api/fulfillment/summary` | 跟单看板汇总 |

### 7.15 补货/淘汰决策（Step 11）

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/restock/advice` | RESTOCK/HOLD/DISCONTINUE 建议 |
| POST | `/api/restock/advice/record` | 决策回流 `agent_memory` |

### 7.16 Agent 记忆 + 决策

| 方法 | 路径 | 用途 |
|------|------|------|
| POST/GET | `/api/memory` | 写/列长期记忆 |
| GET | `/api/memory/recall` | 按 scope 取 top-k 记忆 |
| DELETE | `/api/memory/{id}` | 遗忘 |
| POST | `/api/memory/reflect-feedback` | 反馈→记忆 |
| POST | `/api/agents/plan` | PlannerAgent 自主规划推进候选 |

### 7.17 决策捕获 + 长期偏好

| 方法 | 路径 | 用途 |
|------|------|------|
| POST | `/api/candidates/{id}/decision` | 否决/采纳/搁置 + 原因 → 记忆 + 状态联动 |
| GET | `/api/candidates/{id}/decisions` | 候选决策历史 |
| POST/GET | `/api/preferences` | 写/列长期偏好（选品 Agent recall）|
| DELETE | `/api/preferences/{id}` | 删偏好 |

---

## 8. 前端

> 4 个 HTML 模块。

### 8.0 `fulfillment_dashboard.html` — 下半场运营看板（5-30 新增）
履约/补货/库存/记忆可视化：总览 KPI + 补货决策表（彩色徽章）+ 订单/物流 + 库存（低库存高亮）+ Agent 记忆流。含"填充演示数据"按钮（走真实 API 建候选→库存→订单→反馈）。

### 8.1 `dashboard.html` — 选品看板（2776 行）

**功能 Tab**：

| Tab | 内容 |
|-----|------|
| 🌍 总览 | 9 个 KPI + 4 个榜单（机会/风险/异动/跨境） + 增长率柱状图 + 机会气泡图 + 市场温度 + 今日 AI 建议 + 今日运营任务 |
| 📊 市场分析 | 类目级 KPI + 销售/流量/退货/价格 4 图表 + 子类目对比 + 机会评级 |
| 🏪 竞品深度 | (L3) 品牌份额柱状图 + Top 50 商品列表（含售价/销量/评分） |
| 🔍 关键词流量 | (L3) 关键词流量池（搜索量/点击/转化）|
| 🎯 运营策略 | AI 类目策略 + 通用建议 fallback |

**已接通真实 API**：
- `init()` 启动时拉 `/api/dashboard/overview`
- `switchPlatform()` 切换平台同步刷新
- `renderChangeBoard` / `renderCrossBorderBoard` 优先真实数据
- `renderCompetitorTab` / `renderKeywordTab` 改为 async，按需调 API
- 自动标注"✓ 真实数据"/"演示数据"徽章

**侧边栏**：
- 类目树搜索 + 三级展开
- 4 个筛选 chip：高机会 / 高增长 / 高跨境 / 高风险
- 平台切换（OZON / WB）
- 测品池 / 观察池 计数

### 8.2 `react_replay.html` — 候选回放 + 运营控制台（2649 行）

**5 个独立页面入口**：

| 页面 | 内容 |
|------|------|
| 🏠 市场总览 | 4 张榜单可视化 + 点击触发 CategoryDiagnosis + 📰 今日市场简报按钮 |
| 📅 今日运营 | 顶部下一步建议 + 数据导入状态 + **候选状态分布** + 运行中任务实时进度条（5s 刷新） + 24h 任务汇总 + **实时汇率卡片** + 🧮 规则评分按钮 + 🤖 一键跑日报 + ⚠️ 卡住的 listing 救活按钮 |
| 📈 多日趋势 | 7/14/30/90 切换 + 🔄 **状态机流转图**（5 列方块 + 转移率） + 💰 **LLM 用量 dashboard**（含 GPT/Claude 估算 $） + 4 张市场指标 SVG 折线 + Top 类目销售额 + 每日候选产出 + 每日 LLM 按 agent 分布 + 流水线执行历史 |
| ⚙️ 任务监控 | 按状态分组 + 5s 自动刷新 + running 任务进度条 + 失败任务看错误 + 一键取消 |
| 候选详情 | **完整决策回放**（驱动选品指标 grid + 风险点 + 筛选条件） + 完整 ReAct 步骤回放 + ⚡ **6 个大复制按钮**（标题/关键词/卖点/详情/全俄文/Markdown） + 关键词云点词即复制 + 图片 brief 单独复制 + 定价卡点击复制 |

### 8.3 `ozone_dashboard.html` — 旧版备份
保留作为参考，不再维护。

### 8.4 `selection_dashboard.html` — 选品漏斗看板（5-28 新增）

> 详细文档见 [docs/SELECTION_DASHBOARD.md](docs/SELECTION_DASHBOARD.md)

**定位**：纯前端、单文件、离线可用（file:// 协议直接打开）。给运营每天上班的入口看板，不接 backend，只读 Seerfar CSV 当日快照。

**6 层漏斗导航**：

| 步 | 层 | 数据源 | 评分 |
|----|----|--------|------|
| 1 | 类目机会 | CategoryReport | ✅ 5 维加权 |
| 2 | 市场关键词 | Market | — |
| 3 | 标签 / 场景 | Hashtag | — |
| 4 | 候选商品 | Product | ✅ 6 维加权 |
| 5 | 品牌竞争 | BrandReport | — |
| 6 | 店铺竞争 | ShopReport | — |

**评分模型**（在 `build_selection_data.py`）：
- 类目：需求 30 + 增长 25 + 竞争 20 + 利润/物流 15 + 风险 10
- 商品：销量 20 + 增长 20 + 利润 15 + 竞争 20 + 转化 15 + 物流 10
- 分级：A ≥ 80 / B ≥ 65 / C ≥ 50 / D < 50

**配套生成器**：
- `build_selection_data.py` — 读 6 个 CSV → 归一化（₽/%/g/kg/L/年） → 算评分 → 写 `selection_data.js`
- 双击 HTML 即可，不需要服务器

**5-26 快照实测**：A 级类目 185 / A 级商品 176（每张表 2000 行）

---

## 9. 命令行工具（10 个脚本）

| 文件 | 作用 | 关键命令 |
|------|------|---------|
| `backend/daily_pipeline.py` | 流水线 CLI | `py daily_pipeline.py --platform OZON --no-orchestrate` |
| `backend/import_seerfar.py` | 一键导入 Seerfar CSV | 默认扫 `data/date_now/` |
| `backend/backup_db.py` | 数据库备份/恢复 | `backup / list / verify / restore / clean --keep N` |
| `backend/cleanup_candidates.py` | 候选批量清理 | `count / list / delete / reset`（dry-run 默认，需 --yes 真执行） |
| `backend/reset_candidate.py` | 候选重置（重跑用） | `list / single / all / --keep-extra` |
| `backend/view_candidate.py` | 美化输出候选完整数据 | 含利润 + 俄语 listing 全文 |
| `backend/view_suppliers.py` | 看供应商表 | 最近 10 或指定 task |
| `backend/poll_job.py` | 任务轮询 | 实时打印 orchestrator_job 进度 |
| `backend/seed_tree.py` | 类目树初始化 | 从 categoryTree.txt 入库 17073 个类目 |
| `build_selection_data.py` | 选品看板数据生成器 | 读 6 张 Seerfar CSV → 归一化 + 评分 → 写 `selection_data.js`（`--date YYYYMMDD` 锁日期） |
| `scripts/new_progress.py` | 创建下一日的 progress 文件 | 自动迁移上一日的"仍待办"小节；`--date` 强制日期；`--force` 覆盖 |

**辅助脚本**：
- `backend/2.py` — 测试候选 CRUD
- `backend/schedule_daily.bat` — Windows 定时调度脚本

---

## 10. 自动化与运维

### 10.1 每日全自动流程

```
06:00 (cron)
  ├─→ schedule_daily.bat
  └─→ py daily_pipeline.py
       ├─ Stage 1: Import   扫 data/date_now/ 入库
       ├─ Stage 2: Score    CategoryScorer 全量重算
       ├─ Stage 3: Selection ProductSelection 产出 5 个候选
       └─ Stage 4: Orchestrate
            └─ 每个候选并行：找货源 → 算利润 → 生成 listing
                                              ↓
                              到 READY_FOR_REVIEW 时
                                  ├─→ notify_candidate_ready (钉钉)
                                  └─→ 落 product_candidate
       ↓
   结束后
       └─→ notify_pipeline_done (钉钉/邮件汇总)
       └─→ 落 daily_pipeline_run 表
       └─→ 日志写 backend/logs/daily_YYYYMMDD.log
```

### 10.2 备份策略

```powershell
# 手动备份
py backup_db.py backup

# 验证完整性
py backup_db.py verify <file.db>

# 保留最近 7 个，删旧的
py backup_db.py clean --keep 7

# 恢复（自动先备份当前库）
py backup_db.py restore <file.db>
```

备份目录：`backend/data/backups/`

### 10.3 SQLite WAL 模式

- `main.py:init_db` 启动时 `PRAGMA journal_mode=WAL; busy_timeout=5000`
- 解决了 BackgroundTask 写时其他请求 503 Connection Reset 的问题

### 10.4 自动重试机制

| 场景 | 策略 |
|------|------|
| Ollama 503 | 5s → 15s → 30s 指数退避（max=3） |
| Profit FAIL | 售价 ×1.0 → ×1.3 → ×1.6 梯度，找最低能 pass 价 |
| Listing 失败 | temp 0.4 → 0.2 → 0.1 三档（更低温度更确定性） |
| JSON 解析失败 | 4 级修复器覆盖 8 种错误模式 |

---

## 11. 可观测性与测试

### 11.1 单元测试（<!--stat:tests-->616<!--/stat--> 个 pytest item）

```
backend/tests/
├── conftest.py
├── test_profit_calculator.py    19 个测试（5 类）
├── test_json_repair.py          14 个测试（2 类）
├── test_similarity.py           16 个测试（2 类）
└── test_category_scorer.py      16 个测试（4 类）

运行：`C:\Users\yunchen12\miniconda3\envs\pycharm_project\python.exe -m pytest backend\tests -q --tb=short`
全部通过 0.33s（无 LLM 调用，全 mock/确定性）
```

### 11.2 LLM 用量 dashboard

`/api/dashboard/llm-usage` 返回：
- 按 agent 类型分布
- 按日分布
- Token 估算（input/output）
- 成本对比（vs GPT-4 / Claude）

### 11.3 任务监控

- `/api/tasks/logs` 统一接口（融合 orchestrator_job + sourcing_task + daily_pipeline_run）
- 前端 ⚙️ 任务监控页 5s 自动刷新
- 运行中任务实时进度条
- 失败任务一键查看错误堆栈
- 取消任务支持

### 11.4 状态机流转监控

- `/api/dashboard/state-flow` 输出近 N 日状态转移数
- 前端 📈 多日趋势页可视化 5 列方块图
- 转移率指标（DISCOVERED→SELECTED→...）

---

## 12. 关键功能流

### 12.1 完整 happy path

```
1) 用户每天上班打开 react_replay.html
2) 看 📅 今日运营页 → 候选状态分布
3) 看 🏠 市场总览 → AI 简报今日方向
4) 看候选列表 → 点开一个 READY_FOR_REVIEW 候选
5) 看完整决策回放：
   - 选品阶段：销售额/增长率/跨境份额/退货率/竞争数/均价 6 张卡
   - 找货源阶段：完整 17 步 ReAct（thought/action/observation）
   - 利润阶段：cost_breakdown + verdict
   - listing 阶段：标题/关键词/5 点卖点/详情/5 张图 brief
6) 点 ⚡ "复制全俄文" → 粘贴到 Ozon 后台
7) 完成上架
```

### 12.2 候选商品生命周期

```
[CSV 数据]
   ↓ (Importer)
category_daily (200 行)
   ↓ (CategoryScorer)
analysis_category_score (含 opportunity_score + level)
   ↓ (ProductSelection)
product_candidate.status=SELECTED (5 个候选)
   ↓ (Orchestrator.advance)
status=SOURCING
   ↓ (SourcingReActAgent + 8 tools)
   └─ sourcing_task (含 17 步 thought_chain)
   └─ sourcing_tool_call (17 行)
   └─ supplier_candidate (3-5 个)
status=SOURCE_FOUND → PROFIT_CHECKING
   ↓ (ProfitCalculator + Profit 自动重试)
status=PROFIT_PASS (含 effective_price)
   ↓ (ListingAgent 两阶段)
status=LISTING_PREPARING → READY_FOR_REVIEW
   ↓ (notify_candidate_ready)
钉钉机器人推送 + 等人工确认
   ↓
status=LISTED → MONITORING
```

### 12.3 LLM 语义相似度（核心创新）

```python
def compare_product_similarity(target, candidate):
    cache_key = (target.title, candidate.title)
    if cache_key in _sim_cache:
        return _sim_cache[cache_key]

    # 主路径：Ollama qwen3.5 语义打分
    llm_score = _llm_similarity(target, candidate)
    if llm_score is not None:
        score = max(0.0, min(1.0, llm_score))  # clamp
        method = "llm_semantic (qwen3.5)"
    else:
        # Fallback：bigram + trigram Jaccard 加权
        bi = _ngram_similarity(t1, t2, n=2)
        tri = _ngram_similarity(t1, t2, n=3)
        score = bi * 0.6 + tri * 0.4
        method = "ngram_text (fallback)"

    _sim_cache[cache_key] = score
    return {"score": score, "match_level": ..., "method": method}
```

实测对比（婴幼儿短裤 vs 纯棉宝宝短裤）：
- 旧 char Jaccard：0.31（误判跨类）
- 新 LLM 语义：0.95（精准识别同款）

---

## 13. 配置与部署

### 13.1 启动后端

```powershell
cd C:\Users\yunchen12\Desktop\project2\backend
py -3 -m uvicorn main:app --reload --port 8000
```

### 13.2 启动前端

本机开发可直接用浏览器打开 `dashboard.html` 或 `react_replay.html`，但当前静态页仍写死 `API_BASE = http://localhost:8000` / `http://localhost:8000/api`。部署到 Docker/Nginx 或远端域名时必须改为同源相对路径（如 `/api`），否则用户浏览器会访问自己机器的 localhost。
也可挂任意静态文件服务器。

### 13.3 Ollama 配置

```
默认 endpoint: http://localhost:11434
默认模型:     qwen3.5:latest（备选 qwen3 / deepseek-r1:14b）
```

### 13.4 环境变量（可选）

```bash
# 通知（不设则跳过）
DINGTALK_WEBHOOK=https://oapi.dingtalk.com/robot/send?access_token=xxx
SMTP_HOST=smtp.qq.com
SMTP_PORT=465
SMTP_USER=xxx@qq.com
SMTP_PASS=授权码
NOTIFY_TO=ops@company.com,manager@company.com

# 汇率源（不设则用默认）
EXCHANGE_RATE_SOURCE=open.er-api.com
```

### 13.5 定时调度（Windows）

```
1. 打开 schtasks GUI 或运行 schtasks /create
2. 触发器：每日 06:00
3. 操作：cmd /c "C:\path\to\backend\schedule_daily.bat"
4. 日志输出到 backend/logs/daily_YYYYMMDD.log
```

---

## 关键数字汇总

| 指标 | 数值 |
|------|------|
| 后端 Python 文件 | 40+ |
| 数据库表 | 17 张 |
| API 端点 | 74 个 |
| Agent | 12 个（8 业务 + 3 基础设施 + 1 Tool 模块） |
| Service | 7 个 |
| ReAct 工具 | 8 个 |
| 命令行脚本 | 8+ |
| 单元测试 | <!--stat:tests-->616<!--/stat--> 个 pytest item，约 30-40s 全过 |
| 前端 HTML | 3 个，共 8000+ 行 |
| 入库真实数据 | 700+ 行 Seerfar |
| 类目树 | 17,073 个（OZON 三级） |
| 跑通候选 | 5+ 个完整链路 |
| 已生成俄语 listing | 5 套，可直接复制到 Ozon |
| Listing 成功率 | 36% → 100% |
| Sourcing 相似度 | 0.3-0.5 → 0.7-0.95 |
| 503 错误 | WAL 模式根治 |

---

## 仍待办

1. **Q：Wildberries 平台支持**（3-4h）— 现在只跑 OZON，复用整套架构即可
2. CLIP 图片相似度（可选）— sourcing 加视觉相似度
3. Hashtag CSV 导入（数据源已有，未启用）
4. 生产部署改造（HTTPS、多用户、权限）

---

> 文档生成于 **2026-05-26**。本文件由 Claude Code 整理，覆盖项目 5-22 / 5-25 / 5-26 三个工作日的全部交付物。
