# 跨境电商运营 Agent 系统：产品全景蓝图

> 日期：2026-06-08
> 视角：顶级产品经理 / 业务架构 / 端到端流程梳理  
> 项目定位：面向 Ozon / Wildberries 跨境电商运营的“选品到上架到反馈学习”工作流系统；LLM 是节点能力，不是所有状态推进的全局裁判。

---

## 1. 一句话定义

这是一个把 **Seerfar 市场数据、Ozon/WB 类目体系、1688 货源、利润测算、俄语 Listing、Ozon 发布、订单履约、反馈记忆** 串起来的跨境电商运营 Agent 系统。

它不是普通 BI 看板，也不是单纯 ChatGPT 包装。它的核心价值是：

1. 用真实市场数据判断“什么类目值得做”。
2. 用 Agent 从类目机会里生成候选品。
3. 给候选品找 1688 货源。
4. 算跨境/本土履约利润。
5. 用规则型决策关口判断是否继续、重试、等待人工、只预览或允许发布。
5. 自动生成俄语商品卡和图片 brief。
6. 让运营审核后发布到 Ozon。
7. 把真实销售、退货、人工决策反馈回系统，逐步形成长期记忆和选品偏好。

---

## 2. 当前项目到底做到了什么

### 2.1 已经做成的部分

当前项目已经不是空壳，已经形成了一个“内部可联调、链路跑通过、数据有沉淀”的系统雏形。

按当前 SQLite 数据库看，已经有：

| 模块 | 当前数据量 | 说明 |
|---|---:|---|
| 类目树 `category_tree` | 17,073 | OZON/WB 类目体系，中俄英名称、层级、跨境可售标识 |
| 类目日指标 `category_daily` | 2,175 | Seerfar 类目市场指标，最新快照为 2026-05-26 |
| Top100 商品 `seller_top100_daily` | 2,200 | 类目竞品、价格、销量、评分等 |
| 类目关键词 `category_keyword_daily` | 2,609 | 市场关键词/Hashtag 数据 |
| 类目评分 `analysis_category_score` | 2,175 | 已对类目完成规则评分 |
| 候选品 `product_candidate` | 114 | 已有选品候选 |
| 找货任务 `sourcing_task` | 60 | 已跑过一批货源搜索任务 |
| 供应商候选 `supplier_candidate` | 173 | 已沉淀 1688 供应商候选 |
| Agent 报告 `agent_report` | 127 | LLM 分析与生成结果有归档 |
| Ozon 发布任务 `ozon_publish_task` | 13 | 已有发布准备/模拟发布记录 |
| 每日流水线 `daily_pipeline_run` | 21 | 已跑过 21 次流水线，其中 19 次成功 |
| 订单 `sales_order` | 14 | 履约层已有订单数据 |
| 库存 `inventory_item` | 21 | 本土库存数据已建表并有记录 |
| 长期记忆 `agent_memory` | 7 | 已有少量反馈/偏好记忆 |

候选品当前状态：

| 状态 | 数量 | 业务含义 |
|---|---:|---|
| `SELECTED` | 95 | 已被选品 Agent 选中，等待找货/推进 |
| `READY_FOR_REVIEW` | 17 | 已走到可人工审核 Listing 的阶段 |
| `PUBLISHED` | 1 | 已有 1 个候选走到发布成功状态 |
| `REJECTED` | 1 | 已有淘汰样本 |

### 2.2 一句话判断成熟度

当前项目更准确的判断是：

> **功能面很宽，主链路已经打通，数据底座真实存在；但还不是生产级系统，主要卡在数据库一致性、鉴权覆盖、导入幂等、后台任务一致性、真实 Ozon/订单反馈闭环这些关键收口点。**

---

## 3. 产品北极星

### 3.1 目标用户

| 用户 | 核心诉求 | 系统要帮他省掉什么 |
|---|---|---|
| 跨境运营负责人 | 每天知道哪些品值得做、哪些不要碰 | 人工翻 Seerfar、Excel 汇总、主观拍脑袋 |
| 选品运营 | 快速筛出高潜类目和候选品 | 类目逐个分析、关键词/竞品手工比对 |
| 供应链运营 | 快速找到相似 1688 货源 | 人工搜索、比价、看供应商资质 |
| Listing 运营 | 快速生成俄语商品卡 | 手写标题、关键词、卖点、详情页文案 |
| 管理者 | 看选品漏斗、成功率、失败原因 | 靠聊天记录和 Excel 复盘 |
| 系统管理员 | 保证权限、审计、任务稳定 | 无日志、无追踪、无法定位失败点 |

### 3.2 核心业务问题

跨境选品最难的地方不是“生成一个品名”，而是：

1. 市场机会分散在很多数据表里。
2. 从选品到试销反馈周期很长。
3. 成功/失败样本很少。
4. 运营只记录自己看中的品，容易产生幸存者偏差。
5. 选品判断大多是隐性经验，很难沉淀成规则。

本项目的产品野心是：  
把运营动作、系统推荐、真实销售结果都结构化记录下来，让 Agent 越跑越懂你的选品偏好。

---

## 4. 端到端业务全景图

```mermaid
flowchart LR
    A["Seerfar 数据导入"] --> B["类目评分"]
    B --> C["AI 选品"]
    C --> D["候选品池"]
    D --> E["1688 找货源"]
    E --> F["供应商候选"]
    F --> G["利润测算"]
    G --> H{"利润是否过线"}
    H -- "是" --> I["生成俄语 Listing"]
    H -- "否" --> J["淘汰/调价重算"]
    I --> K["人工审核"]
    K --> L["Ozon 发布"]
    L --> M["订单/库存/履约"]
    M --> N["销售/退货/利润反馈"]
    N --> O["长期记忆 + 评分校准"]
    O --> C
```

这条链路里，当前做得最扎实的是：  
**数据导入、类目评分、候选生成、找货源、利润测算、Listing 生成、任务记录。**

当前最薄的是：  
**真实 Ozon 发布后订单回流、持续反馈数据、生产级权限与部署一致性。**

---

## 5. 系统架构图

```mermaid
flowchart TB
    subgraph UI["前端操作层"]
        U1["dashboard.html\n类目/市场看板"]
        U2["selection_dashboard.html\n选品漏斗"]
        U3["react_replay.html\nReAct 回放/候选推进"]
        U4["fulfillment_dashboard.html\n履约/库存"]
    end

    subgraph API["FastAPI 接口层"]
        A1["main.py\nDashboard/Import/Candidate/Ops"]
        A2["routers/agents.py"]
        A3["routers/openclaw.py"]
        A4["routers/ozon.py"]
        A5["routers/fulfillment.py"]
        A6["routers/memory.py"]
    end

    subgraph Agent["Agent 决策层"]
        G1["MarketBrief"]
        G2["CategoryDiagnosis"]
        G3["ProductSelection"]
        G4["SourcingReAct"]
        G5["ListingAgent"]
        G6["PlannerAgent"]
        G7["EcommerceOperatingAgent\n状态机编排"]
    end

    subgraph Service["确定性服务层"]
        S1["SeerfarImporter"]
        S2["CategoryScorer"]
        S3["ProfitCalculator"]
        S4["ExchangeRate"]
        S5["OzonPublisher"]
        S6["FulfillmentService"]
        S7["Memory/Feedback/Reflection"]
        S8["DailyPipeline"]
    end

    subgraph Data["数据层"]
        D1["SQLite seerfar.db"]
        D2["Alembic/Postgres 部署雏形"]
        D3["CSV/Raw 文件"]
    end

    subgraph External["外部依赖"]
        X1["Seerfar"]
        X2["1688/OpenClaw"]
        X3["Ozon Seller API"]
        X4["DeepSeek/Ollama/OpenAI"]
        X5["钉钉/SMTP"]
    end

    UI --> API
    API --> Agent
    API --> Service
    Agent --> Service
    Service --> Data
    Agent --> Data
    X1 --> D3 --> S1
    G4 --> X2
    S5 --> X3
    Agent --> X4
    Service --> X5
```

---

## 6. 核心数据对象

```mermaid
erDiagram
    category_tree ||--o{ category_daily : "category_id"
    category_tree ||--o{ seller_top100_daily : "category_id"
    category_tree ||--o{ category_keyword_daily : "category_id"
    category_daily ||--o{ analysis_category_score : "platform/date/category"
    analysis_category_score ||--o{ product_candidate : "selection source"
    product_candidate ||--o{ sourcing_task : "candidate_id"
    sourcing_task ||--o{ sourcing_tool_call : "task_id"
    sourcing_task ||--o{ supplier_candidate : "task_id"
    product_candidate ||--o{ supplier_candidate : "candidate_id"
    product_candidate ||--o{ ozon_publish_task : "candidate_id"
    product_candidate ||--o{ candidate_feedback : "candidate_id"
    product_candidate ||--o{ decision_event : "candidate_id"
    product_candidate ||--o{ sales_order : "candidate_id"
    sales_order ||--o{ shipment : "order_id"
    product_candidate ||--o{ inventory_item : "candidate_id"
    agent_memory }o--o{ product_candidate : "scope"
```

### 6.1 数据分层

| 层 | 表 | 产品含义 |
|---|---|---|
| 市场原始层 | `category_tree`, `category_daily`, `seller_top100_daily`, `sku_keyword_daily`, `category_keyword_daily` | 从 Seerfar/类目树导入的市场事实 |
| 分析结果层 | `analysis_category_score`, `category_pool` | 对类目做机会评分、加入测品/观察/避坑池 |
| 候选生命周期层 | `product_candidate`, `sourcing_task`, `supplier_candidate`, `sourcing_tool_call` | 一个候选品从被发现到找货源的全过程 |
| 上架发布层 | `ozon_publish_task` | Ozon 发布 payload、task、结果回写 |
| 履约层 | `sales_order`, `shipment`, `inventory_item` | 订单、物流、库存、补货 |
| 学习层 | `candidate_feedback`, `decision_event`, `agent_memory` | 真实结果、人工判断、长期记忆 |
| 系统治理层 | `app_user`, `app_role`, `audit_log`, `daily_pipeline_run`, `agent_report`, `orchestrator_job` | 权限、审计、流水线、Agent 归档、异步任务 |

---

## 7. 每日运营流水线

```mermaid
flowchart TD
    A["触发 daily_pipeline\nAPI / CLI / 定时任务"] --> B{"do_import?"}
    B -- "是" --> C["扫描 CSV 目录\nSeerfarImporter"]
    B -- "否" --> D["跳过导入"]
    C --> E["写 raw_import_file\n写市场数据表"]
    D --> F
    E --> F{"do_score?"}
    F -- "是" --> G["CategoryScorer\n重算机会分"]
    F -- "否" --> H["跳过评分"]
    G --> I{"do_selection?"}
    H --> I
    I -- "是" --> J["ProductSelectionAgent\n生成 SELECTED 候选"]
    I -- "否" --> K["从数据库捞 SELECTED"]
    J --> L{"do_explore?"}
    K --> L
    L -- "是" --> M["epsilon-greedy\n写 slate/propensity"]
    L -- "否" --> N["跳过探索"]
    M --> O{"do_orchestrate?"}
    N --> O
    O -- "是" --> P["Orchestrator\n找货源/算利润/生成 Listing"]
    O -- "否" --> Q["保留候选等待人工/异步推进"]
    P --> R{"do_reflect?"}
    Q --> R
    R -- "是" --> S["反馈/决策反思\n写 agent_memory"]
    R -- "否" --> T["结束"]
    S --> U["写 daily_pipeline_run\n发送通知"]
    T --> U
```

产品解释：

1. 早期最稳的模式是每天跑到 `SELECTED`。
2. 中期目标是自动跑到 `READY_FOR_REVIEW`。
3. 后期才考虑低风险 SKU 自动跑到 `PUBLISH_READY`，但仍建议保留人工发布确认。

---

## 8. 候选品状态机

```mermaid
stateDiagram-v2
    [*] --> DISCOVERED
    DISCOVERED --> SELECTED: 选品通过
    SELECTED --> SOURCING: 开始找货源
    SOURCING --> SOURCE_FOUND: 找到供应商
    SOURCING --> REJECTED: 找货失败
    SOURCE_FOUND --> PROFIT_CHECKING: 开始算利润
    PROFIT_CHECKING --> PROFIT_PASS: 利润过线
    PROFIT_CHECKING --> PROFIT_FAIL: 利润不过线
    PROFIT_FAIL --> PROFIT_CHECKING: 调价重算
    PROFIT_FAIL --> REJECTED: 放弃
    PROFIT_PASS --> LISTING_PREPARING: 生成商品卡
    LISTING_PREPARING --> READY_FOR_REVIEW: Listing 生成成功
    LISTING_PREPARING --> LISTING_PREPARING: 失败后保留重试
    READY_FOR_REVIEW --> PUBLISHING: 提交 Ozon
    PUBLISHING --> PUBLISHED: 发布成功
    PUBLISHING --> PUBLISH_FAILED: 发布失败
    PUBLISH_FAILED --> READY_FOR_REVIEW: 修复后重提
    PUBLISHED --> MONITORING: 进入销售监控
    MONITORING --> [*]
    REJECTED --> [*]
```

代码里当前明确支持的主线是：

```text
DISCOVERED / SELECTED
-> SOURCING
-> SOURCE_FOUND
-> PROFIT_CHECKING
-> PROFIT_PASS / PROFIT_FAIL
-> LISTING_PREPARING
-> READY_FOR_REVIEW
```

发布与履约层已建出来，但与主状态机的自动闭环还没有完全收紧。

---

## 9. Seerfar 数据导入流程

```mermaid
flowchart LR
    A["运营导出 CSV\nCategory/Product/Market/Hashtag"] --> B["上传接口或 auto-scan"]
    B --> C["保存上传文件"]
    C --> D["自动识别文件类型"]
    D --> E["解析金额/百分比/重量/体积/日期"]
    E --> F["用类目名反查 category_id"]
    F --> G["写业务数据表"]
    G --> H["写 raw_import_file"]
    H --> I["Dashboard 可见\n评分可重算"]
```

关键细节：

| 文件类型 | 目标表 | 当前状态 |
|---|---|---|
| CategoryReport | `category_daily` | 已接入 |
| Product / Top100 | `seller_top100_daily` | 已接入 |
| Market / Hashtag | `category_keyword_daily` | 已接入 |
| SKU keyword / Backsearch | `sku_keyword_daily` | 表已建，但导入识别链路不完整 |
| Category tree | `category_tree` | 已接入 |

产品风险：

1. 导入幂等性还不够稳，部分表可能重复积累。
2. 上传文件名未充分清洗，存在安全风险。
3. `sku_keyword` 接口描述与 importer 实际能力不一致。
4. 一些接口成功/失败判断和 importer 返回结构不一致。

---

## 10. 类目评分流程

```mermaid
flowchart TD
    A["category_daily 最新快照"] --> B["取市场规模\nrevenue/sales"]
    A --> C["取增长\nrevenue_growth/sales_growth"]
    A --> D["取竞争\nrival/product/brand"]
    A --> E["取利润代理\navg_price/fee/cross_border"]
    A --> F["取物流风险\nweight/volume"]
    A --> G["取退货和评分风险\nreturn_rate/rating"]
    B --> H["growth_score"]
    C --> H
    D --> I["competition_score"]
    E --> J["profit_score"]
    F --> K["logistics_score"]
    G --> L["risk_score"]
    H --> M["opportunity_score"]
    I --> M
    J --> M
    K --> M
    L --> M
    M --> N["A+/A/B/C/D"]
    N --> O["analysis_category_score"]
```

产品解释：

| 子分 | 含义 |
|---|---|
| 增长分 | 类目是否在变热 |
| 竞争分 | 是否不是红海 |
| 利润分 | 价格带、平台费、跨境空间是否合适 |
| 物流分 | 重量/体积是否适合跨境 |
| 风险分 | 退货率、评分、评论等是否危险 |

这层是确定性规则，不依赖 LLM，适合做业务基线。

---

## 11. AI 选品流程

```mermaid
flowchart TD
    A["输入筛选条件\n平台/层级/增长/退货/跨境"] --> B["查 category_tree"]
    B --> C["关联 category_daily"]
    C --> D["关联 analysis_category_score"]
    D --> E["按规则分筛出候选类目"]
    E --> F["召回长期记忆\nglobal + category"]
    F --> G["LLM 二次判断\n选出 picks"]
    G --> H["写 product_candidate"]
    H --> I{"是否启用 pool_size"}
    I -- "是" --> J["未入选但可观察\n写 DISCOVERED 池"]
    I -- "否" --> K["只保存 SELECTED"]
```

输出不是“一个答案”，而是结构化候选：

| 字段 | 作用 |
|---|---|
| `candidate_id` | 后续找货、算利润、上架的主键 |
| `category_id` | 回到类目数据、关键词、竞品 |
| `name_cn/name_ru` | 候选商品名称 |
| `opportunity_score` | 规则评分 |
| `status` | 初始多为 `SELECTED` |
| `extra_json.market_data` | 当时选品依据快照 |
| `extra_json.selection` | 选择原因、策略、探索信息 |

当前合理性问题：

1. 不传 `snapshot_date` 时会把所有历史快照混在一起，不是只取最新一天。
2. 真实学习闭环依赖 `decision_event` 和 `candidate_feedback`，但当前 `decision_event` 还是 0 条，说明“人工偏好建模”还没有喂起来。

---

## 12. 找货源 ReAct 流程

```mermaid
sequenceDiagram
    participant User as 运营/编排器
    participant Agent as SourcingReActAgent
    participant Tools as 1688 工具箱
    participant DB as SQLite

    User->>Agent: candidate_id + 商品名 + 目标售价
    Agent->>DB: 创建 sourcing_task
    Agent->>Tools: generate_1688_keywords
    Tools-->>Agent: 搜索词
    Agent->>Tools: search_1688_products
    Tools-->>Agent: 候选商品列表
    Agent->>Tools: parse_1688_product_detail
    Tools-->>Agent: 价格/MOQ/重量/供应商
    Agent->>Tools: compare_product_similarity
    Tools-->>Agent: 相似度
    Agent->>Tools: evaluate_supplier
    Tools-->>Agent: 供应商评分
    Agent->>Tools: calculate_profit
    Tools-->>Agent: 初步利润
    Agent->>Tools: rank_sourcing_candidates
    Tools-->>Agent: 排名
    Agent->>Tools: save_sourcing_result
    Tools->>DB: 写 supplier_candidate
    Agent->>DB: sourcing_task success
```

工具箱能力：

| 工具 | 作用 |
|---|---|
| `generate_1688_keywords` | 生成中文搜索词 |
| `search_1688_products` | 从 1688 CSV/stub 查商品 |
| `parse_1688_product_detail` | 获取重量、MOQ、供应商详情 |
| `compare_product_similarity` | 判断是不是同款/近似款 |
| `evaluate_supplier` | 评估供应商资质 |
| `calculate_profit` | 初步利润测算 |
| `rank_sourcing_candidates` | 供应商综合排序 |
| `save_sourcing_result` | 写入供应商候选 |

当前产品边界：

1. 已经能记录 ReAct 每一步，适合回放和调试。
2. 真实 1688 抓取依赖 OpenClaw/本地 CSV/stub，未完全生产化。
3. 工厂沟通、报价谈判、样品记录还没有完整模块。

---

## 13. 利润测算与履约模式判断

```mermaid
flowchart TD
    A["SOURCE_FOUND 候选"] --> B["取排名第一供应商"]
    B --> C["查重量\nraw_json -> tool_call -> 默认 300g"]
    C --> D["ModeAdvisor\n跨境/本土模式建议"]
    D --> E["ProfitCalculator"]
    E --> F["按目标售价计算利润"]
    F --> G{"利润率 >= 15%?"}
    G -- "是" --> H["PROFIT_PASS"]
    G -- "否" --> I["售价 x1.3 重算"]
    I --> J{"是否过线?"}
    J -- "是" --> H
    J -- "否" --> K["售价 x1.6 重算"]
    K --> L{"是否过线?"}
    L -- "是" --> H
    L -- "否" --> M["PROFIT_FAIL"]
```

利润层是确定性计算，不交给 LLM。  
它会考虑：

1. 采购价 CNY。
2. 售价 RUB。
3. CNY/RUB 汇率。
4. 平台佣金。
5. 跨境/本土物流费用。
6. 重量体积。
7. 广告、税费、退货等配置项。

产品价值：  
这一步把“看起来不错的品”变成“财务上可做/不可做”的判断。

---

## 14. Listing 生成流程

```mermaid
sequenceDiagram
    participant Orchestrator as 编排器
    participant Listing as ListingAgent
    participant DB as SQLite
    participant LLM as DeepSeek/Ollama
    participant IMG as ImageGen/Host

    Orchestrator->>Listing: candidate_id + 价格区间
    Listing->>DB: 读取候选/类目/竞品/关键词/利润
    Listing->>LLM: Stage 1 生成标题/关键词/卖点/定价
    LLM-->>Listing: 结构化 JSON
    Listing->>LLM: Stage 2 生成详情描述/5 张图 brief
    LLM-->>Listing: 结构化 JSON
    Listing->>IMG: 可选生成图片并托管
    IMG-->>Listing: 图片 URL 或 mock
    Listing->>DB: 写回 product_candidate.extra_json.listing
    Listing-->>Orchestrator: READY_FOR_REVIEW
```

Listing 输出包括：

| 内容 | 用途 |
|---|---|
| 俄语标题 | Ozon 商品标题 |
| 关键词 | SEO 与搜索覆盖 |
| 5 点卖点 | 商品卡核心转化文案 |
| 详情描述 | 长描述 |
| 价格建议 | 与利润测算联动 |
| 5 张图 brief | 主图、场景、规格、对比、背书 |
| 可选图片 URL | 对接 Ozon images 字段 |

当前状态：  
Listing 生成已跑通，并且已有失败重试与导出接口。但图片生成/托管多数是 opt-in/mock，真实商品图仍建议优先使用 1688 实拍图重托管。

---

## 15. Ozon 发布流程

```mermaid
flowchart TD
    A["READY_FOR_REVIEW"] --> B["人工审核 Listing"]
    B --> C{"信息是否完整"}
    C -- "否" --> D["补属性/图片/类目/价格"]
    D --> B
    C -- "是" --> E["构造 Ozon item payload"]
    E --> F{"发布模式"}
    F -- "mock" --> G["模拟发布\n写 ozon_publish_task"]
    F -- "real" --> H["调用 Ozon product/import"]
    H --> I["记录 task_id"]
    I --> J["轮询 import/info"]
    J --> K{"Ozon 状态"}
    K -- "成功" --> L["product_candidate=PUBLISHED"]
    K -- "失败" --> M["product_candidate=PUBLISH_FAILED"]
    G --> L
```

当前状态：

1. `ozon_publish_task` 表已经有任务跟踪。
2. `OzonPublisher` 已能构造 payload、mock/real 分支、刷新发布状态。
3. 真实 Seller API 能力取决于凭证、类目属性、图片 URL、Ozon 必填字段。

产品风险：

1. `publish-status` 当前是 GET 但有副作用，会刷新并写数据库。
2. 发布前的“必填属性补齐/预检”还应产品化成明确审核页面。
3. 自动发布不应早期默认开启。

---

## 16. 履约与补货流程

```mermaid
stateDiagram-v2
    [*] --> NEW
    NEW --> PROCURING: 跨境采购/本土备货
    PROCURING --> SHIPPED: 创建物流
    SHIPPED --> DELIVERED: 签收
    SHIPPED --> RETURNED: 退货
    NEW --> CANCELLED: 取消
    DELIVERED --> [*]
    RETURNED --> [*]
    CANCELLED --> [*]
```

```mermaid
flowchart TD
    A["sales_order"] --> B["shipment"]
    A --> C["inventory_item"]
    C --> D{"库存 <= reorder_point"}
    D -- "是" --> E["restock_advisor"]
    D -- "否" --> F["继续监控"]
    E --> G{"建议"}
    G -- "RESTOCK" --> H["补货"]
    G -- "HOLD" --> I["观察"]
    G -- "DISCONTINUE" --> J["淘汰/清仓"]
    H --> K["写 agent_memory"]
    I --> K
    J --> K
```

当前履约层已经有：

1. 订单创建/查询/状态更新。
2. 物流包裹创建/状态更新。
3. 库存 upsert/list/低库存。
4. 补货建议。
5. 履约看板。

当前合理性问题：  
库存扣减触发点不完整，正常从 `NEW -> SHIPPED/DELIVERED` 的状态变化不一定扣库存，可能导致库存和补货建议失真。

---

## 17. 反馈学习闭环

```mermaid
flowchart TD
    A["运营看到候选"] --> B{"人工决策"}
    B -- "accept" --> C["decision_event: accept"]
    B -- "reject" --> D["decision_event: reject + reason"]
    B -- "defer" --> E["decision_event: defer"]
    C --> F["features_json\n记录当时特征快照"]
    D --> F
    E --> F
    F --> G["decision_insights\n接受/拒绝特征对比"]
    G --> H["reflection\n经验强化/推翻/剪枝"]
    H --> I["agent_memory"]
    I --> J["下次 ProductSelection recall"]

    K["真实销售/退货/利润"] --> L["candidate_feedback"]
    L --> M["feedback_service\n预测 vs 实际"]
    M --> N["scorer_calibrator\n评分权重建议"]
    N --> I
```

这部分是项目最有长期价值的地方。它试图解决：

1. 运营为什么接受/拒绝某个品。
2. 当时的数据特征是什么。
3. 后续真实结果是否证明当初判断正确。
4. 哪些规则应该被强化，哪些应该被修正。

当前真实状态：

1. 表和服务大多已经建好。
2. `candidate_feedback` 有 7 条，`agent_memory` 有 7 条。
3. `decision_event` 当前为 0，说明人工决策样本还没真正喂起来。
4. 因此“学习闭环”架子已搭好，但燃料不足。

---

## 18. API 产品地图

```mermaid
mindmap
  root((API))
    Dashboard
      overview
      bootstrap
      trends
      llm-usage
      daily-ops
      state-flow
    Categories
      tree
      children
      search
      summary
      competitors
      keywords
      trend
    Import
      category-daily
      seller-top100
      sku-keyword
      category-keyword
      auto-scan
      files
    Analysis
      recalculate
      score-explain
      opportunity-ranking
      risk-ranking
      feedback-reconcile
      scorer-calibration
      decision-insights
      selection-coverage
    Agents
      market-brief
      category-diagnosis
      product-selection
      sourcing
      listing
      planner
    Candidates
      list
      detail
      create
      feedback
      decision
      publish
    Orchestrator
      advance
      run-full
      jobs
      state-machine
    Fulfillment
      orders
      shipments
      inventory
      restock
      summary
    Memory
      write
      recall
      preferences
      reflect
    Ops
      daily-pipeline
      retry-listings
      logs
      notify
```

产品解读：

1. 接口面非常全，说明产品方向已经被拆成多个域。
2. 但接口数量已经较多，`backend/main.py` 集中承担太多业务，会放大权限、幂等、测试遗漏。
3. 下一阶段需要按产品域整理 API 权限、审计、错误码和接口契约。

---

## 19. 前端产品面

| 页面 | 当前用途 | 产品评价 |
|---|---|---|
| `dashboard.html` | 主类目/市场看板，类目树、KPI、趋势、池子操作、导入/流水线触发 | 功能强，但单页较重，适合内部运营看板 |
| `selection_dashboard.html` | 选品结果、手工创建候选、触发找货源、跑每日选品流水线 | 更接近选品工作台 |
| `react_replay.html` | ReAct 找货过程回放、候选推进控制台 | 很适合调试 Agent 和向业务解释“它为什么这么做” |
| `fulfillment_dashboard.html` | 订单、库存、补货、记忆偏好演示 | 履约层雏形 |

建议后续重构为 4 个稳定工作台：

1. 市场雷达：看机会、风险、趋势。
2. 选品台：候选生成、人工决策、加入测试。
3. 商品推进台：找货、算利润、Listing、发布审核。
4. 经营复盘台：订单、库存、补货、反馈、学习效果。

---

## 20. 当前合理性问题清单

### P0：会影响生产真实性的问题

1. **数据库双轨不一致**  
   运行时代码仍硬编码 SQLite，但部署/K8s/Alembic 已按 Postgres 设计。结果可能出现迁移跑在 PG、API 读 SQLite 的双库问题。

2. **鉴权默认关闭且覆盖不完整**  
   `AUTH_ENABLED` 默认关闭；即使开启，很多写接口没有强制权限控制。导入、选品、Listing、每日流水线、编排器等都属于高风险写操作。

3. **Celery/后台任务环境不一致**  
   Worker 不走 FastAPI startup 的 `.env` 加载和初始化逻辑，异步任务与同步接口可能用不同配置。

4. **选品候选查询混入历史快照**  
   `snapshot_date=None` 时可能把所有历史快照都作为候选，不是“最新一天”，会导致重复、过期、误选。

5. **导入接口与 importer 返回契约不一致**  
   `category-daily` 成功也可能被接口判失败；`sku-keyword` 声称支持 Backsearch，但 importer 实际识别链路不完整。

### P1：会影响业务质量的问题

6. **上传文件缺少文件名清洗、大小和类型限制**  
   `_save_upload` 直接使用原始文件名拼路径。

7. **导入幂等性不足**  
   部分 `NULL category_id` 或 unmatched 数据会因 SQLite UNIQUE 规则重复累积。

8. **库存扣减状态不完整**  
   正常发货/签收流程可能不扣库存，影响低库存和补货建议。

9. **Agent 报告缓存忽略 max_age_hours**  
   不传日期时可能拿到很旧的报告。

10. **GET 接口存在写副作用**  
   `publish-status` 是 GET，但会刷新远端并更新本地状态。

11. **批量加入池子统计不准确**  
   `INSERT OR IGNORE` 后无论是否真实插入都计数。

12. **依赖文件不一致**  
   `python-dotenv` 在 `requirements.in`，但不在 `requirements.txt`，Docker 可能退回简易解析。

### P2：维护性问题

13. **`backend/main.py` 过大**  
   Dashboard、Import、Analysis、Candidate、Listing、Pipeline、Orchestrator、Notify、Platform 都混在一个 2500+ 行文件里。

14. **接口契约和文档有漂移**  
   文档写得很全，但部分“规划态”已经被描述得像“完成态”，需要标注真实状态。

15. **测试环境需要标准化**
   标准 conda 环境 `C:\Users\yunchen12\miniconda3\envs\pycharm_project\python.exe -m pytest backend\tests -q --tb=short` 已通过 616 个 pytest item；但系统 `py` 仍可能指向不含依赖的 Python，`ruff` 未安装时无法跑静态检查，沙箱临时目录也可能触发 pytest `PermissionError`。

---

## 21. 产品优先级路线图

### P0：把“能跑”变成“可信”

1. 统一数据库真源：明确本地 SQLite / 生产 Postgres 的边界，运行时代码必须吃 `DATABASE_URL`。
2. 收紧鉴权：所有写操作、外部发布、导入、流水线、编排器必须有角色权限。
3. 修复导入契约和幂等：尤其是 `category_daily`、`sku_keyword`、Top100 重导。
4. 固化测试环境：把已验证的 pytest 命令、dev 依赖安装和 ruff 命令写进一键脚本/CI。
5. 修复选品 snapshot 逻辑：默认只取最新快照。
6. 把 `decision_event` 真正接入前端人工决策动作。
7. 补一个统一 `DecisionGate`：把缺数据、低置信度、异常重试、发布确认、模型未就绪这些运行时判断收口成可审计规则。

### P1：把“链路”变成“工作台”

1. 建统一候选推进台：状态、下一步、失败原因、重试按钮、人工审核。
2. 建发布前预检页：Ozon 类目、属性、图片、价格、库存、风险项。
3. 建反馈录入页：成功/失败/退货/利润偏差，覆盖非 A 级和被拒绝样本。
4. 建数据质量面板：最新快照、导入成功率、重复率、缺失类目、空数据。
5. 把 ReAct 回放和工具调用日志做成可读审计。

### P2：把“自动化”变成“可学习”

1. OPE 离线评估：`ope.py` 已有 IPS/SNIPS v1，继续补 DR、置信区间和有效样本量报告。
2. 偏好模型：`preference_model.py` 已有 logistic v1，等 `decision_event` 样本量足够后训练 accept/reject 概率。
3. Scorer 权重自动校准，但必须保留人工审核。
4. OpenClaw 真抓取稳定化：登录、验证码、重试、HTML/截图留痕。
5. Ozon 订单回流：真实履约、库存、退货、利润闭环。

---

## 22. 产品经理视角的最终判断

这个项目最有价值的不是“它会调用几个 Agent”，而是它已经把跨境运营的关键事实对象建出来了：

1. 市场事实：类目、竞品、关键词。
2. 决策事实：候选、状态、人工判断。
3. 执行事实：找货、供应商、利润、Listing、发布。
4. 经营事实：订单、库存、补货、反馈。
5. 学习事实：记忆、反思、校准、探索概率。

所以它的正确产品定位应该是：

> **跨境电商选品与商品推进操作系统，而不是一个“AI 选品小工具”。**

但现在要警惕一件事：  
系统已经长出了很多“未来能力”的接口和文档，容易让人误以为已经生产闭环。真实情况是：**上半场选品到 Listing 已经比较完整；下半场真实发布、订单回流、反馈学习还处在地基阶段。**

下一步最应该做的不是继续加 Agent，而是把关键闭环收紧：

```text
真实数据源一致
-> 权限安全
-> 导入幂等
-> 候选推进状态准确
-> 人工决策记录
-> 真实发布/订单/反馈回流
```

做到这一步，这个项目就会从“功能很多的内部系统”变成“真正能持续学习的跨境运营平台”。
