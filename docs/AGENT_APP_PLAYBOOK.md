# Agent 应用开发垫脚石：项目自洽架构与长期路线

> 版本：2026-06-08
> 定位：这不是当前代码的逐行说明，而是一份面向未来的 Agent 应用开发架构文档。它贴着当前项目的感觉，但目标是帮助你建立一套长期自洽、可复用、可对外讲清楚的 Agent 应用方法论。
> 复核边界：本文是长期路线和方法论。当前代码已通过 616 个 pytest item，但生产上线仍需收敛 Web 生成资产、同源 API_BASE、写接口鉴权覆盖、SQLite/Postgres 运行时统一、图片托管依赖与 Ozon 真实凭证/类目属性。
> 最新架构口径：先把工作流、状态机和决策关口做清楚，再把 LLM 放进需要文本/语义/生成的节点。

---

## 配套文档

这份文档是总纲。若需要“最终极全面”的开发指导，请按下面这套规格继续读：

| 文档 | 作用 |
|---|---|
| `AGENT_APP_ULTIMATE_INDEX.md` | 终极文档索引与阅读路径 |
| `AGENT_WORKFLOW_SPEC.md` | 端到端工作流、状态机、任务编排 |
| `AGENT_UI_SPEC.md` | Web 操作台交互与页面设计 |
| `AGENT_DATA_CONTRACTS.md` | 数据对象、字段责任、事件与审计 |
| `OPENCLAW_EXECUTOR_SPEC.md` | OpenClaw 执行器、1688 抓取、回调与失败恢复 |
| `OZON_PUBLISHING_SPEC.md` | Ozon 上架 prepare/preview/confirm 与风控 |
| `AGENT_PORTFOLIO_NARRATIVE.md` | 对外作品集、简历、面试与演示叙事 |

---

## 0. 一句话结论

这个项目最适合被定义为：

**面向跨境电商运营的 Agentic Operating System。**

它不是简单的爬虫，不是一个聊天机器人，也不是一个自动上架脚本。它的核心价值是把“数据、状态、执行器、Agent、人工决策、反馈学习”串成一个可追踪的业务系统。

长期最自洽的方向是：

```text
FastAPI/数据库 = 主系统和状态中心
OpenClaw = 浏览器执行器，负责 1688 等网页任务
LLM Agent = 决策与生成层，负责分析、推理、文案、策略
自研 Web UI = 主交互界面
Ozon API = 平台发布执行器
Coze/Dify = 可选对话入口，不做主系统
MCP = 可选工具适配层，不做业务主干
```

如果你未来要从事 Agent 应用开发，这个项目的价值不只是“能不能帮你选品上架”，而是它能训练你掌握下面这些核心能力：

- 如何把 Agent 接进真实业务，而不是停留在 demo。
- 如何设计状态机，让 AI 动作可控、可回放、可恢复。
- 如何处理浏览器自动化、API、数据库、人审之间的边界。
- 如何让 LLM 负责它擅长的事，而不是让它拥有系统控制权。
- 如何把一次性自动化，升级为长期可运营的 Agent 应用。

---

## 1. 项目为什么要自洽

一个 Agent 项目最怕的问题不是“不够智能”，而是“不知道谁负责什么”。

如果系统边界不清楚，就会变成：

```text
OpenClaw 也想做主流程
Dify/Coze 也想做主流程
FastAPI 也在做主流程
LLM 也在临时判断状态
网页只是到处补按钮
```

这样短期能跑，长期会乱。

自洽的标准是：

1. **状态只有一个权威来源。**
   业务状态、任务结果、候选商品、上架结果都必须最终回到数据库。

2. **执行器只执行，不拥有业务判断。**
   OpenClaw 可以抓 1688，可以截图，可以回传供应商，但不应该决定商品是否进入上架。

3. **Agent 负责推理和生成，不直接成为系统大脑数据库。**
   LLM 可以判断“这个供应商更好”，但判断要被记录、可解释、可回放。

4. **用户界面服务业务流，而不是展示炫技。**
   主界面应该让你清楚看到候选商品处于哪个状态，为什么卡住，下一步能做什么。

5. **每个自动化步骤都允许人工介入。**
   特别是上架、价格、类目、图片、品牌、属性这些高风险步骤。

---

## 2. 目标产品形态

这个项目可以被包装成一个很清晰的产品：

**跨境电商 Agent 运营台。**

它每天做几件事：

1. 从 Seerfar / Ozon / 运营数据里发现机会品类。
2. 生成候选商品。
3. 用 OpenClaw 到 1688 找货源。
4. 对供应商做相似度、利润、MOQ、风险评估。
5. 生成俄语 listing、图片 brief、价格建议。
6. 人工审核。
7. 补齐 Ozon 类目、属性、图片、价格等必填项。
8. 提交 Ozon。
9. 回收结果，形成决策记忆。

它的“Agent 应用感”不来自一个万能聊天框，而来自完整的业务闭环。

```mermaid
flowchart TD
    A["市场/类目数据"] --> B["候选商品池"]
    B --> C["OpenClaw 找 1688 货源"]
    C --> D["供应商候选"]
    D --> E["利润与风险判断"]
    E --> F["生成 Listing / 图片 / 价格建议"]
    F --> G["人工审核"]
    G --> H["Ozon 上架准备"]
    H --> I["提交 Ozon"]
    I --> J["状态回写 / 结果追踪"]
    J --> K["记忆 / 反馈 / 经验沉淀"]
    K --> B
```

---

## 3. 当前项目在长期架构中的角色

当前项目已经有几个正确的骨架：

| 模块 | 长期角色 | 是否合理 |
|---|---|---|
| FastAPI | 主系统、状态中心、业务 API | 合理，应继续强化 |
| SQLite / 生产数据库 | 候选、任务、供应商、发布、记忆 | MVP 可用；生产前必须让运行时代码真正吃 `DATABASE_URL`，避免 SQLite/Postgres 双库 |
| Sourcing Agent | 找货源推理层 | 合理，但真实抓取应交给 OpenClaw |
| Listing Agent | 俄语文案和视觉生成 | 合理 |
| Ozon Publisher | 上架执行层 | 有基础，但需要 prepare/preview/confirm |
| OpenClaw Gateway | 外部执行器接口 | 方向正确 |
| Web Dashboard | 主交互入口 | 正确，应继续做成核心操作台 |
| Coze/Dify | 可选对话入口 | 不应硬塞 |
| MCP | Agent 工具适配层 | 后期可加，不做主链路 |

所以长期不是推倒重来，而是把它从“多个能跑的点”收束成“一个可运营的系统”。

---

## 4. 核心架构

推荐长期架构：

```mermaid
flowchart LR
    UI["自研 Web 操作台"] --> API["FastAPI 主系统"]
    API --> DB["Postgres/SQLite 状态库"]
    API --> Queue["任务队列 Redis/Celery"]
    Queue --> Worker["业务 Worker"]

    Worker --> Agent["LLM Agents"]
    Worker --> Ozon["Ozon Seller API"]

    OC["OpenClaw 执行器"] --> API
    OC --> Site1688["1688 网页"]

    Agent --> API

    Coze["Coze/Dify 可选"] --> API
    MCP["MCP Server 可选"] --> API

    API --> Notify["钉钉/邮件/代理人推送"]
```

核心原则：

```text
所有结果必须回写 FastAPI。
所有状态必须落数据库。
所有外部执行器都只是工具。
所有自动化都要可审计、可重试、可人工接管。
```

---

## 5. 关键角色边界

### 5.1 FastAPI：主系统

FastAPI 是系统大脑，但不是“AI 大脑”，而是业务大脑。

它负责：

- 候选商品状态。
- 找货源任务。
- 上架任务。
- 人工审核。
- 权限。
- 日志。
- 回调。
- 任务调度入口。
- 与外部系统对接。

不应该让 OpenClaw、Coze、Dify 或某个 Agent 绕过 FastAPI 直接改业务状态。

### 5.2 OpenClaw：浏览器执行器

OpenClaw 负责浏览器层面的动作：

- 登录 1688。
- 搜索关键词。
- 打开商品详情页。
- 抓价格、MOQ、供应商、图片、规格。
- 保存截图或 HTML 摘要。
- 回传结构化结果。

OpenClaw 不负责：

- 最终是否接受商品。
- 是否上架。
- 是否赚钱。
- 是否通知代理人。
- 是否更新长期记忆。

### 5.3 LLM Agent：推理与生成层

LLM 适合做：

- 类目分析。
- 供应商比较。
- listing 文案。
- 俄语标题。
- 图片 brief。
- 风险解释。
- 决策建议。

LLM 不适合做：

- 保存唯一业务状态。
- 直接决定付款/发布。
- 直接拥有任务调度。
- 直接信任未验证的抓取结果。

### 5.4 Web UI：主交互

主界面应该围绕业务状态设计：

```text
今天发现了什么？
哪些候选在找货源？
哪些找到了供应商？
哪些利润合格？
哪些 listing 已生成？
哪些准备上架？
哪些缺 Ozon 必填项？
哪些已经发布？
哪些失败需要人工处理？
```

这比一个聊天框更符合真实运营。

### 5.5 Coze/Dify：可选入口

Coze/Dify 的合理角色：

- 给非技术用户一个聊天入口。
- 做 FAQ。
- 查询候选状态。
- 触发简单动作。
- 收集代理人反馈。

不推荐它们成为主流程编排器。

### 5.6 MCP：可选工具层

MCP 的合理角色：

- 让外部 Agent 能调用你的系统工具。
- 把 FastAPI API 封装成工具。
- 给未来的多 Agent 框架提供标准接口。

不推荐一开始让 MCP 承担业务主链路。

---

## 6. 多方案比较与选择理由

### 6.1 主系统放在哪里

#### 方案 A：FastAPI 做主系统

优点：

- 状态、接口、权限、任务、网页都可控。
- 容易测试。
- 容易接 OpenClaw、Ozon、Coze、Dify、MCP。
- 适合长期产品化。

缺点：

- 需要自己设计流程。
- 前期开发量比纯 Dify/Coze 大。

结论：**推荐。**

原因：你的目标是 Agent 应用开发，不是搭一个聊天机器人。FastAPI 主系统最能训练你的工程能力。

#### 方案 B：OpenClaw 做主系统

优点：

- 浏览器自动化更直接。
- 短期找货源效率高。

缺点：

- 状态管理弱。
- 业务审计弱。
- 难承载长期记忆、权限、发布、复盘。

结论：**不推荐作为主系统，只做执行器。**

#### 方案 C：Dify/Coze 做主系统

优点：

- 快速搭聊天入口。
- Prompt、知识库、简单工具调用方便。

缺点：

- 复杂状态机弱。
- 业务数据库控制弱。
- 长期成本和可迁移性不确定。
- 容易为了平台能力牺牲业务结构。

结论：**只作为可选交互层。**

---

### 6.2 OpenClaw 与 FastAPI 如何通信

#### 方案 A：FastAPI 调 OpenClaw HTTP 服务

```text
FastAPI -> POST OpenClaw /run
OpenClaw -> 返回结果
```

优点：

- 调用直观。
- FastAPI 主动控制。

缺点：

- OpenClaw 必须暴露服务。
- 本地 OpenClaw 需要公网穿透或同网段。
- 长任务容易超时。

适合：本地开发、短任务。

#### 方案 B：OpenClaw 主动轮询 FastAPI

```text
OpenClaw -> GET /api/openclaw/tasks/pending
OpenClaw -> 抓取
OpenClaw -> POST /api/openclaw/callback
```

优点：

- OpenClaw 不需要暴露端口。
- 本地、国内云、Windows 机器都能当 worker。
- 适合长任务。
- 更安全。

缺点：

- 需要任务表和 worker 逻辑。

结论：**推荐。**

原因：1688 浏览器环境不稳定，OpenClaw 更适合做“可移动执行器”。

#### 方案 C：通过 MCP 调 OpenClaw

优点：

- 对 Agent 友好。
- 工具语义清晰。

缺点：

- 不适合作为稳定业务任务队列。
- 调试和持久化不如 HTTP + DB 直观。

结论：**后期可以加，不作为主链路。**

---

### 6.3 部署方式

#### 方案 A：全部本地

优点：

- 最容易开发。
- 登录 1688 稳定。
- 成本最低。

缺点：

- 不能长期在线。
- 多人协作弱。
- 定时任务不稳定。

适合：当前开发阶段。

#### 方案 B：全部上云

优点：

- 系统长期在线。
- 易部署 API、网页、数据库、队列。

缺点：

- OpenClaw 抓 1688 可能受云 IP、验证码、登录态影响。
- 浏览器自动化维护成本高。
- 海外云访问 1688 风险更高。

适合：流程稳定后。

#### 方案 C：混合部署

```text
云端：FastAPI / Web / DB / Redis / Celery
本地或国内机器：OpenClaw
```

优点：

- 核心系统稳定在线。
- OpenClaw 可以放在最适合访问 1688 的环境。
- 不需要暴露 OpenClaw 端口。
- 可逐步迁移。

缺点：

- 多一个 worker 管理。

结论：**推荐。**

原因：这是稳定性、安全性、开发成本之间最平衡的方案。

---

### 6.4 主交互界面选择

#### 方案 A：自研 Web 操作台

优点：

- 最贴合业务。
- 可以展示状态机、候选池、供应商、发布前缺项。
- 适合长期产品化。

缺点：

- 需要前端维护。

结论：**推荐作为主交互。**

#### 方案 B：OpenClaw 自带界面

优点：

- 浏览器任务直观。

缺点：

- 不适合承载完整运营流程。
- 难做候选池、利润、发布、记忆。

结论：**只适合执行器监控，不做主界面。**

#### 方案 C：Coze/Dify 聊天界面

优点：

- 对话自然。
- 适合代理人问答和轻操作。

缺点：

- 不适合复杂表格、审核、状态追踪。

结论：**作为辅助入口。**

---

### 6.5 任务调度方式

#### 方案 A：Windows 定时任务 / cron

优点：

- 简单。
- 适合早期。

缺点：

- 状态弱。
- 失败恢复弱。

#### 方案 B：FastAPI BackgroundTasks

优点：

- 接口触发方便。
- 不需要额外服务。

缺点：

- 进程重启任务丢失。
- 不适合长任务。

#### 方案 C：Celery + Redis + Beat

优点：

- 专业任务队列。
- 支持重试、定时、worker 分离。
- 长期可扩展。

缺点：

- 部署复杂一点。

结论：**MVP 用 BackgroundTasks，稳定后迁 Celery + Beat。**

---

### 6.6 数据库选择

#### 方案 A：SQLite

优点：

- 简单。
- 本地开发舒服。
- 当前项目够用。

缺点：

- 并发写入有限。
- 云部署、多 worker、多人操作不够稳。

#### 方案 B：Postgres

优点：

- 生产稳定。
- 支持并发。
- 适合任务、审计、分析。

缺点：

- 部署复杂度更高。

结论：**本地可以 SQLite，生产数据库必须统一到同一个 `DATABASE_URL` 数据访问层。** 不能只让 K8s/Alembic 指向 Postgres，而业务代码继续 raw SQLite。

---

### 6.7 Agent 设计方式

#### 方案 A：一个超级 Agent 管全部

优点：

- Demo 快。
- 表面智能。

缺点：

- 不稳定。
- 难测试。
- 难追责。
- 一失败就不知道是哪一步坏了。

#### 方案 B：多阶段 Agent

```text
选品 Agent
找货源 Agent
利润判断
Listing Agent
发布前检查
```

优点：

- 每一步可测。
- 状态清楚。
- 失败可重试。
- 更接近真实业务。

缺点：

- 编排复杂一点。

结论：**推荐。**

原因：真实 Agent 应用开发，拼的是流程可靠性，不是一次对话的炫技。

#### 方案 C：Planner Agent 动态规划

优点：

- 灵活。
- 适合复杂任务。

缺点：

- 如果没有状态机约束，容易乱跑。

结论：**可以保留，但必须受状态机约束。**

---

## 7. 推荐主工作流

### 7.1 每日自动选品

```mermaid
sequenceDiagram
    participant S as Scheduler
    participant API as FastAPI
    participant DB as DB
    participant Agent as ProductSelectionAgent
    participant UI as Web UI

    S->>API: POST /api/ops/run-daily-pipeline
    API->>DB: 记录 pipeline run
    API->>Agent: 选品/评分/探索
    Agent->>DB: 写入 product_candidate
    API->>UI: 看板展示候选
```

目标状态：

```text
DISCOVERED / SELECTED
```

### 7.2 OpenClaw 找货源

```mermaid
sequenceDiagram
    participant API as FastAPI
    participant DB as DB
    participant OC as OpenClaw
    participant Site as 1688

    API->>DB: 创建 queued sourcing_task
    OC->>API: GET /api/openclaw/tasks/pending
    API->>DB: 标记 running
    OC->>Site: 搜索/详情/图片/供应商
    OC->>API: POST /api/openclaw/callback
    API->>DB: 写 supplier_candidate
    API->>DB: candidate -> SOURCE_FOUND
```

推荐状态变化：

```text
SELECTED -> SOURCING -> SOURCE_FOUND
```

### 7.3 利润判断

输入：

- 采购价。
- 重量。
- 目标售价。
- 平台佣金。
- 物流费用。
- 退货风险。

输出：

```text
PROFIT_PASS / PROFIT_FAIL
```

利润判断不应该完全交给 LLM。LLM 可以解释，但计算必须由确定性函数完成。

### 7.4 Listing 生成

Listing Agent 应负责：

- 俄语标题。
- 关键词。
- 卖点。
- 描述。
- 图片 brief。
- 定价建议。
- Ozon 属性 hint。

但它不应该负责：

- 确认 Ozon 最终类目 ID。
- 确认所有字典属性合法值。
- 直接发布商品。

目标状态：

```text
LISTING_PREPARING -> READY_FOR_REVIEW
```

### 7.5 Ozon 发布前准备

真实上架应该拆成三步：

```text
prepare -> preview -> publish
```

#### prepare

做：

- 查 Ozon 类目。
- 查必填属性。
- 映射 listing 属性。
- 计算价格。
- 检查图片。
- 检查重量和尺寸。

#### preview

展示即将提交的 item：

- offer_id。
- 标题。
- 价格。
- 货币。
- 图片数量。
- 类目 ID。
- type ID。
- 属性数量。
- 缺失字段。

#### publish

只有 preview ready 后才允许提交。

### 7.6 人工审核

必须人工确认的内容：

- 商品是否侵权。
- 类目是否正确。
- 品牌是否正确。
- 价格是否正确。
- 图片是否可用。
- 颜色/尺码/规格是否准确。
- 是否允许提交 Ozon。

自动化应该把人从重复劳动中解放出来，而不是绕过最后责任。

---

## 8. 状态机设计

推荐状态：

```text
DISCOVERED
SELECTED
SOURCING
SOURCE_FOUND
PROFIT_CHECKING
PROFIT_PASS
PROFIT_FAIL
LISTING_PREPARING
READY_FOR_REVIEW
PUBLISH_PREPARING
PUBLISH_READY
PUBLISHING
PUBLISHED
PUBLISH_FAILED
REJECTED
MONITORING
```

当前项目已有大部分状态，但建议补强发布前状态：

```text
READY_FOR_REVIEW -> PUBLISH_PREPARING -> PUBLISH_READY -> PUBLISHING -> PUBLISHED
```

原因：

- `READY_FOR_REVIEW` 只表示 listing 准备好了。
- 它不等于 Ozon 上架必填项准备好了。
- `PUBLISH_READY` 才表示可以真提交。

---

## 9. 关键数据表思路

### product_candidate

候选商品主表。

保存：

- 商品名称。
- 平台。
- 类目。
- 当前状态。
- 分数。
- 当前阶段。
- extra_json。

### sourcing_task

找货源任务。

既可以记录 ReAct 找货源，也可以记录 OpenClaw 找货源。

### supplier_candidate

供应商候选。

保存：

- 供应商名称。
- 商品标题。
- 商品 URL。
- 采购价。
- MOQ。
- 图片。
- 相似度。
- 利润估计。
- 风险点。

### ozon_publish_task

Ozon 发布任务。

保存：

- offer_id。
- task_id。
- 提交 payload。
- 返回结果。
- 状态。
- 错误。

### agent_memory / decision_event

长期学习闭环。

保存：

- 人工决策。
- 决策理由。
- 当时特征快照。
- 反馈结果。
- 偏好。

---

## 10. Coze / Dify 到底放哪里

不硬塞的原则：

```text
如果一个功能用网页更自然，就不要为了 AI 感强行塞进聊天。
如果一个功能需要状态表格、审核、对比，就用网页。
如果一个功能是问答、提醒、轻操作，可以用 Coze/Dify。
```

适合 Coze/Dify 的功能：

- “今天有什么候选？”
- “哪些商品卡在找货源？”
- “帮我解释这个商品为什么被拒绝。”
- “通知代理人看这 3 个供应商。”
- “根据候选状态生成日报。”

不适合 Coze/Dify 的功能：

- 批量审核。
- Ozon 属性补全。
- 图片检查。
- 多供应商表格比较。
- 真实上架确认。

推荐做法：

```text
Coze/Dify -> 调 FastAPI
FastAPI -> 查 DB / 触发任务 / 返回结果
```

Coze/Dify 不直接连 OpenClaw，不直接连 Ozon。

---

## 11. MCP 到底放哪里

MCP 的定位：

```text
把你的业务 API 包装成 Agent 可调用工具。
```

例如：

```text
list_candidates()
get_candidate_detail(candidate_id)
create_sourcing_task(candidate_id)
get_sourcing_result(task_id)
prepare_ozon_publish(candidate_id)
approve_candidate(candidate_id)
```

MCP 不应该绕过 FastAPI。

推荐架构：

```mermaid
flowchart LR
    AgentClient["外部 Agent / IDE / MCP Client"] --> MCP["MCP Server"]
    MCP --> API["FastAPI"]
    API --> DB["DB"]
    API --> OC["OpenClaw"]
    API --> Ozon["Ozon API"]
```

这样你既能拥抱 MCP，又不会让它破坏业务状态中心。

---

## 12. OpenClaw 的两种接法

### 12.1 Worker 回调模式

适合长期自动化。

```text
FastAPI 创建任务
OpenClaw 轮询任务
OpenClaw 执行
OpenClaw 回调结果
FastAPI 落库
```

优点：

- 可自动化。
- 可定时。
- 可扩多个 worker。

### 12.2 输出目录导入模式

适合你现在的实际使用方式。

```text
OpenClaw 运行 skill
生成 output directory
FastAPI 导入目录
生成 candidate + listing + image_assets + suppliers
```

优点：

- 不要求 OpenClaw 改成服务。
- 更贴近当前 OpenClaw skill 工作流。
- 可以手动验证。

推荐策略：

```text
近期：目录导入模式 + 人工确认
中期：worker 回调模式
长期：两者都保留
```

原因：

- 目录导入适合开发和调试。
- worker 回调适合自动化和规模化。

---

## 13. Ozon 上架必须补强的地方

当前上架链路已经有基础，但真实生产需要增加一个“发布前工作台”。

### 13.1 当前问题

`READY_FOR_REVIEW` 不等于可以上架。

一个商品可能已经有：

- title_ru。
- description_ru。
- image_brief。
- price suggestion。

但仍然缺：

- Ozon description_category_id。
- Ozon type_id。
- 必填属性。
- 字典属性合法值。
- 真实公网图片 URL。
- 重量。
- 尺寸。
- VAT。
- 合同货币价格。

### 13.2 推荐 API

```text
POST /api/candidates/{id}/publish-prepare
POST /api/candidates/{id}/publish-preview
POST /api/candidates/{id}/publish-confirm
```

### 13.3 推荐规则

```text
publish-confirm 必须检查 preview.ready == true
real 模式缺字段必须拒绝
mock 模式允许缺字段但要显示 warning
```

### 13.4 为什么这样设计

Ozon 上架是高风险动作。

它不像生成 listing，错了可以重来。真实发布可能造成：

- 错类目。
- 错价格。
- 错属性。
- 图片违规。
- 商品审核失败。
- 账号风险。

所以必须有 prepare/preview/confirm。

---

## 14. 观测与可回放

一个成熟 Agent 应用必须能回答：

```text
它为什么这么做？
它调用了哪些工具？
它看到的数据是什么？
哪一步失败了？
失败能不能重试？
人工改了什么？
最后结果如何？
```

因此建议记录：

- 每次 Agent 输入。
- 每次工具调用。
- 每次 OpenClaw 结果。
- 每次 Ozon payload。
- 每次发布结果。
- 每次人工审核。
- 每次失败错误。

当前项目已有：

- sourcing_tool_call。
- agent_report。
- ozon_publish_task。
- decision_event。

这些是很好的基础。

---

## 15. 安全边界

上线前必须做：

1. `AUTH_ENABLED=true`，并补齐所有写接口的 `require(...)` 权限依赖。
2. 设置 `AUTH_TOKENS` 或 JWT。
3. 收紧 `ALLOWED_ORIGINS`。
4. OpenClaw worker 使用专用 token。
5. 发布接口只允许 admin/approver。
6. 真实上架必须人工确认。
7. Ozon API key 不进入前端。
8. OpenClaw 不暴露公网端口。

推荐权限：

| 动作 | 权限 |
|---|---|
| 查看候选 | read:* |
| 创建候选 | write:candidate |
| 跑找货源 | run:sourcing |
| 跑编排器 | run:orchestrator |
| 生成 listing | run:orchestrator 或 write:candidate |
| 发布预览 | publish:ozon |
| 真发布 | publish:ozon + 人工确认 |

---

## 16. 失败模式设计

### 16.1 OpenClaw 抓取失败

不要伪装成功。

记录：

- 失败页面。
- 截图。
- 关键词。
- URL。
- 失败原因。

状态：

```text
SOURCING -> REJECTED 或 SOURCING_FAILED
```

### 16.2 LLM 生成失败

不要卡死。

可以：

- 降温重试。
- 缩短 prompt。
- 使用 partial result。
- 标记 LISTING_PREPARING。

### 16.3 Ozon 发布失败

必须保留 payload。

状态：

```text
PUBLISHING -> PUBLISH_FAILED
```

要能重新 preview 和重新提交。

### 16.4 图片托管失败

不要让 listing 崩。

但 real publish 必须阻止。

```text
listing 可以成功
publish preview 不 ready
```

---

## 17. 成本策略

未来 Agent 应用开发中，成本控制不是只看模型单价，而是看哪些步骤真的需要模型。

建议：

| 步骤 | 是否需要 LLM |
|---|---|
| CSV 导入 | 不需要 |
| 类目评分 | 尽量规则 |
| 候选排序 | 规则 + 少量 LLM |
| 1688 抓取 | OpenClaw，不需要 LLM |
| 供应商结构化 | 优先规则/解析，必要时 LLM |
| 利润计算 | 不需要 LLM |
| listing 生成 | 需要 LLM |
| 图片生成 | 可选 |
| Ozon 属性校验 | API/规则，不需要 LLM |
| 日报总结 | 需要少量 LLM |

核心原则：

```text
能规则化就规则化。
能 API 校验就 API 校验。
LLM 用在语言、判断、归纳和解释上。
```

---

## 18. 路线图

### 阶段 1：本地闭环

目标：

- 候选商品可以创建。
- OpenClaw 能导入/回调货源。
- Listing 能生成。
- Ozon mock 可以发布。
- Web 能看到状态。

完成标准：

```text
一个商品从 SELECTED 走到 PUBLISHED(mock)
```

### 阶段 2：真实单品发布

目标：

- Ozon real health 稳定。
- 支持 publish prepare。
- 支持 preview。
- 支持人工确认。
- 支持真实图片托管。
- 单品真实发布成功。

完成标准：

```text
一个真实商品从 OpenClaw 找货源走到 Ozon real PUBLISHED
```

### 阶段 3：混合部署

目标：

- FastAPI 上云。
- DB 上云。
- Redis/Celery 上云。
- OpenClaw 本地/国内机器轮询任务。
- 定时任务每天跑。

完成标准：

```text
每天自动生成候选并推送待审核项
```

### 阶段 4：Agent 产品化

目标：

- Web 操作台稳定。
- 权限完整。
- 日志完整。
- MCP 工具层。
- 可选 Coze/Dify 入口。
- 发布前工作台完善。

完成标准：

```text
别人也能用这套系统完成一个完整运营任务
```

### 阶段 5：学习闭环

目标：

- 决策结果回流。
- 销量/退货/利润回流。
- Agent 能从历史决策中学习偏好。
- 形成品类策略。

完成标准：

```text
系统能解释“为什么这类商品以后少做/多做”
```

---

## 19. 对外讲这个项目时怎么讲

如果你未来做 Agent 应用开发，这个项目可以这样讲：

> 我做的不是一个聊天机器人，而是一个跨境电商运营 Agent 系统。  
> 它把市场数据、1688 浏览器执行、供应商评估、利润计算、俄语 listing、Ozon 发布、人审和反馈记忆串成了一个可追踪的业务闭环。  
> LLM 不直接控制系统，而是作为推理和生成层嵌入到确定性的状态机里。  
> OpenClaw 是浏览器执行器，FastAPI 是状态中心，Web 是主操作台，MCP/Coze/Dify 只是可选入口。  
> 这个项目的重点是让 Agent 真正进入业务流程，而不是停留在 prompt demo。

这比“我做了一个自动选品机器人”更专业，也更符合 Agent 应用开发的方向。

---

## 20. 最终推荐方案

综合所有因素，推荐方案是：

```text
主系统：FastAPI
数据库：本地可 SQLite，生产统一 `DATABASE_URL`，避免 SQLite/Postgres 双库
任务：本地 BackgroundTasks，生产 Celery + Redis + Beat
执行器：OpenClaw，本地/国内机器优先
交互：自研 Web 操作台
LLM：多阶段 Agent
上架：prepare -> preview -> confirm -> publish
Coze/Dify：可选对话入口
MCP：后期工具适配层
部署：先本地，再混合部署，最后视情况全云
```

为什么这个方案最自洽：

1. 它尊重真实业务的复杂度。
2. 它不会把所有责任塞给 LLM。
3. 它保留人工审核边界。
4. 它让 OpenClaw 发挥浏览器自动化优势。
5. 它让 FastAPI 成为长期资产。
6. 它让你未来能自然扩展到 MCP、Coze、Dify。
7. 它能沉淀成你做 Agent 应用开发的方法论。

---

## 21. 下一步最值得做的 5 件事

1. **补 Ozon publish prepare/preview API。**
   把现有 `prepare_publish()` 暴露成路由，形成上架前工作台。

2. **完善 OpenClaw 输出目录导入入口。**
   如果你当前更常用 OpenClaw skill 输出目录，就优先把目录导入做成 API/页面按钮。

3. **做一个状态流操作台。**
   以候选商品状态为主线展示所有任务，而不是按技术模块展示。

4. **把真实发布设置为强确认。**
   real 模式下没有 preview ready，不允许 publish。

5. **准备混合部署。**
   FastAPI 上云，OpenClaw 先保留在适合抓 1688 的机器上。

---

## 22. 判断一个新功能是否该加的标准

以后每次想加功能，可以问：

```text
它是否让状态更清楚？
它是否减少人工重复劳动？
它是否保留人工关键决策？
它是否能被记录和回放？
它是否能接入现有状态机？
它是否让 Agent 更像业务系统，而不是玩具 demo？
```

如果答案多数是“是”，就值得加。

如果只是“看起来很 AI”，但不改善业务闭环，就先不要加。

---

## 23. 这套项目对你的意义

这个项目对你最重要的意义不是某个技术点，而是它能帮你形成一种能力：

**把不稳定的 AI 能力，嵌入稳定的业务系统。**

未来真正有价值的 Agent 应用开发，不是写一个很会说话的机器人，而是能处理：

- 真实数据。
- 真实网页。
- 真实 API。
- 真实失败。
- 真实人工审核。
- 真实成本。
- 真实上线。

这个项目正好覆盖这些东西。

只要你把它继续往“状态清楚、边界清楚、可审计、可恢复、可部署”方向推进，它就是一个非常好的垫脚石。
