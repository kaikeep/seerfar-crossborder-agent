# Agent 工作流规格

> 版本：2026-06-08
> 定位：定义跨境电商 Agent OS 的端到端业务流程、状态机、任务编排、失败恢复和人工介入点。  
> 原则：工作流必须先清楚，再谈智能。
> 当前状态：主链路和多数数据表/API 已建，616 个 pytest item 已通过；但真实 Ozon 发布、订单自动回流、生产级鉴权覆盖、SQLite/Postgres 统一和 Web 部署资产仍未完全收口。当前系统优先是规则型业务工作流，LLM 是节点能力，不是全局决策裁判。

## 0. 决策口径

本项目里的“决策”不等于自然语言推理。运行时决策主要包括：

```text
continue       继续下一步
retry          按规则重试
wait_human     暂停等人工
skip           跳过非关键节点
reject         拒绝候选
switch_strategy 换策略
publish_preview 只生成发布预览
publish_confirm 允许真实发布
```

这些优先由规则、状态、阈值、API 返回和审计记录驱动。DeepSeek/Ollama 只适合文本生成、语义解析、开放式分析，不负责替代利润阈值、Ozon 必填项、重试次数、人工确认这些硬关口。

---

## 1. 工作流总览

系统主流程：

```text
数据输入
  -> 市场分析
  -> 候选生成
  -> 找货源
  -> 供应商评估
  -> 利润判断
  -> Listing 生成
  -> 上架准备
  -> 人工确认
  -> Ozon 发布
  -> 结果回写
  -> 反馈学习
```

```mermaid
flowchart TD
    A["数据输入"] --> B["市场/类目分析"]
    B --> C["候选商品生成"]
    C --> D["OpenClaw 找货源"]
    D --> E["供应商评估"]
    E --> F["利润判断"]
    F --> G["Listing 生成"]
    G --> H["发布前准备"]
    H --> I["人工确认"]
    I --> J["Ozon 发布"]
    J --> K["发布状态回写"]
    K --> L["反馈/记忆/复盘"]
    L --> C
```

---

## 2. 角色与责任

| 角色 | 责任 | 不负责 |
|---|---|---|
| FastAPI | 状态、API、任务、权限、审计 | 浏览器抓取细节 |
| DB | 事实来源、历史记录、状态机 | 临时推理 |
| ProductSelectionAgent | 候选生成、解释 | 真实供应商验证 |
| OpenClaw | 1688 抓取、截图、详情页解析 | 最终是否上架 |
| ProfitCalculator | 确定性利润计算 | 编造价格 |
| ListingAgent | 俄语文案、图片 brief、卖点 | Ozon 必填属性最终确认 |
| OzonPublisher | 构造 item、提交、轮询 | 人工商业决策 |
| Web UI | 审核、对比、操作 | 保存绕过 API 的状态 |
| 人 | 最终审核、价格/类目/品牌确认 | 重复机械抓取 |

---

## 3. 状态机

推荐最终状态：

```text
DISCOVERED
SELECTED
SOURCING
SOURCE_FOUND
SOURCE_FAILED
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

### 3.1 状态含义

| 状态 | 含义 | 下一步 |
|---|---|---|
| DISCOVERED | 系统发现机会，但未选择 | 人工/策略选择 |
| SELECTED | 进入候选池 | 找货源 |
| SOURCING | 正在找 1688 货源 | 等 OpenClaw/ReAct |
| SOURCE_FOUND | 找到供应商 | 利润判断 |
| SOURCE_FAILED | 找货源失败 | 换关键词/人工处理 |
| PROFIT_CHECKING | 正在算利润 | 等计算 |
| PROFIT_PASS | 利润过线 | 生成 listing |
| PROFIT_FAIL | 利润不过线 | 调价/放弃 |
| LISTING_PREPARING | 正在生成上架资料 | 等 LLM |
| READY_FOR_REVIEW | listing 可审核 | 发布前准备 |
| PUBLISH_PREPARING | 正在补 Ozon 必填项 | preview |
| PUBLISH_READY | 已满足发布条件 | 人工确认发布 |
| PUBLISHING | 已提交 Ozon | 轮询结果 |
| PUBLISHED | 发布成功 | 监控 |
| PUBLISH_FAILED | 发布失败 | 修复后重提 |
| REJECTED | 被拒绝 | 归档/学习 |
| MONITORING | 已发布后监控表现 | 反馈学习 |

### 3.2 状态转移图

```mermaid
stateDiagram-v2
    [*] --> DISCOVERED
    DISCOVERED --> SELECTED
    SELECTED --> SOURCING
    SOURCING --> SOURCE_FOUND
    SOURCING --> SOURCE_FAILED
    SOURCE_FAILED --> SOURCING
    SOURCE_FAILED --> REJECTED
    SOURCE_FOUND --> PROFIT_CHECKING
    PROFIT_CHECKING --> PROFIT_PASS
    PROFIT_CHECKING --> PROFIT_FAIL
    PROFIT_FAIL --> REJECTED
    PROFIT_FAIL --> PROFIT_CHECKING
    PROFIT_PASS --> LISTING_PREPARING
    LISTING_PREPARING --> READY_FOR_REVIEW
    LISTING_PREPARING --> REJECTED
    READY_FOR_REVIEW --> PUBLISH_PREPARING
    PUBLISH_PREPARING --> PUBLISH_READY
    PUBLISH_PREPARING --> READY_FOR_REVIEW
    PUBLISH_READY --> PUBLISHING
    PUBLISHING --> PUBLISHED
    PUBLISHING --> PUBLISH_FAILED
    PUBLISH_FAILED --> PUBLISH_PREPARING
    PUBLISHED --> MONITORING
```

---

## 4. 每日自动任务工作流

### 4.1 目标

每天自动完成：

- 数据导入。
- 类目评分。
- 候选生成。
- 探索样本。
- 记忆反思。
- 可选找货源/编排。

### 4.2 推荐接口

```text
POST /api/ops/run-daily-pipeline
GET  /api/ops/pipeline-runs
GET  /api/ops/pipeline-runs/{run_id}
```

### 4.3 阶段

| 阶段 | 输入 | 输出 | 是否可跳过 |
|---|---|---|---|
| import | Seerfar CSV/API | category_daily 等表 | 可 |
| score | 类目数据 | analysis_category_score | 可 |
| selection | 类目评分/偏好 | product_candidate | 可 |
| explore | 候选池 | slate/propensity | 可 |
| orchestrate | 候选 | sourcing/listing | 默认不跑 |
| reflect | decision_event/feedback | agent_memory | 可 |

### 4.4 设计选择

#### 方案 A：每天全自动跑到上架

优点：看起来最自动。

缺点：风险极高，Ozon 类目/属性/价格/图片容易出错。

结论：不推荐。

#### 方案 B：每天自动到 READY_FOR_REVIEW

优点：效率高，同时保留人审。

缺点：需要人工处理发布前缺项。

结论：推荐中期目标。

#### 方案 C：每天只生成候选

优点：最安全。

缺点：自动化价值较弱。

结论：适合早期。

最终建议：

```text
早期：自动到 SELECTED
中期：自动到 READY_FOR_REVIEW
后期：少量低风险 SKU 可自动到 PUBLISH_READY，但不自动 publish
```

---

## 5. 找货源工作流

### 5.1 两种输入

#### 输入 A：候选商品

```json
{
  "candidate_id": "cand_x",
  "product_name_cn": "太阳帽",
  "target_price_rub": 1290
}
```

#### 输入 B：OpenClaw 输出目录

```text
staging.json
products.json
sourcing.json
listing.json
image-assets.json
rank-1/
rank-2/
rank-3/
```

### 5.2 推荐双模式

| 模式 | 适合场景 | 推荐度 |
|---|---|---|
| worker 轮询回调 | 自动化、定时任务 | 高 |
| 输出目录导入 | 手动验证、OpenClaw skill 现状 | 高 |
| FastAPI 直接调 OpenClaw | 本地短任务 | 中 |
| MCP 调 OpenClaw | 外部 Agent 工具化 | 后期 |

### 5.3 Worker 模式

```text
POST /api/openclaw/tasks
GET  /api/openclaw/tasks/pending
POST /api/openclaw/tasks/{task_id}/heartbeat
POST /api/openclaw/callback
```

### 5.4 成功标准

OpenClaw 成功不是“页面打开了”，而是：

```text
supplier_candidate >= 1
有 product_url
有 supplier_name
有 purchase_price_cny
有 moq
最好有 product_image / images
候选状态变为 SOURCE_FOUND
```

### 5.5 失败分类

| 失败 | 处理 |
|---|---|
| 登录失效 | worker 暂停，要求人工重新登录 |
| 验证码 | 标记 manual_required |
| 搜索无结果 | 换关键词重试 |
| 页面结构变化 | 保存 HTML/截图，标记 parser_error |
| 抓到但无价格 | 标记 incomplete |
| 图片无法访问 | 允许 sourcing 成功，但 publish preview 不 ready |

---

## 6. 供应商评估工作流

### 6.1 评估维度

| 维度 | 类型 | 是否可规则化 |
|---|---|---|
| 相似度 | LLM/embedding/规则 | 部分 |
| 采购价 | 结构化 | 是 |
| MOQ | 结构化 | 是 |
| 供应商年限 | 结构化 | 是 |
| 回购率 | 结构化 | 是 |
| 工厂标识 | 结构化 | 是 |
| 图片质量 | 规则/视觉 | 部分 |
| 侵权风险 | LLM/人工 | 部分 |
| 利润 | 规则 | 是 |

### 6.2 推荐评分

```text
final_score =
  similarity_score * 0.30
  + supplier_score * 0.25
  + profit_score * 0.30
  + logistics_score * 0.10
  + risk_score * 0.05
```

说明：

- 利润和相似度权重最高。
- 供应商可靠性其次。
- 风险不是简单加分，而应能触发人工注意。

### 6.3 选择理由

不推荐让 LLM 直接排名所有供应商而无结构化分数。

原因：

- 不可复现。
- 不好解释。
- 不能做数据分析。
- 后期无法训练偏好。

推荐做法：

```text
结构化打分 + LLM 解释
```

---

## 7. 利润判断工作流

### 7.1 输入

- purchase_price_cny。
- sell_price。
- currency。
- weight_g。
- platform。
- fulfillment mode。
- commission_rate。
- logistics_fee。
- return_rate。

### 7.2 输出

```json
{
  "profit_rate": 0.32,
  "profit_cny": 18.5,
  "feasible": true,
  "warnings": []
}
```

### 7.3 原则

利润计算必须是确定性代码，不交给 LLM。

LLM 可以：

- 解释为什么利润低。
- 建议调价。
- 说明风险。

LLM 不可以：

- 自己编物流费。
- 自己编汇率。
- 自己决定 profit pass。

---

## 8. Listing 生成工作流

### 8.1 输入

- 候选商品。
- Top 供应商。
- 类目路径。
- 竞品标题。
- 关键词。
- 平台规则。
- 目标买家。
- 履约模式。

### 8.2 输出

```json
{
  "title_ru": "...",
  "keywords_ru": [],
  "bullet_points_ru": [],
  "description_ru": "...",
  "image_brief": [],
  "pricing_advice": {},
  "ozon_attributes": {}
}
```

### 8.3 两阶段生成

推荐：

```text
Stage 1：标题/关键词/卖点/价格
Stage 2：详情/图片 brief
```

理由：

- 单次输出太长容易 JSON 崩。
- 分阶段更可控。
- 失败时可保留部分结果。

### 8.4 成功标准

```text
title_ru 存在
bullet_points_ru >= 3
description_ru 存在
image_brief >= 3
pricing_advice 存在
写回 product_candidate.extra_json.listing
状态进入 READY_FOR_REVIEW
```

---

## 9. 上架准备工作流

### 9.1 必须拆成三步

```text
prepare -> preview -> confirm/publish
```

### 9.2 prepare

负责：

- 查 Ozon 类目。
- 查 type。
- 查必填属性。
- 映射属性。
- 检查图片。
- 检查重量尺寸。
- 计算合同币种价格。

输出：

```json
{
  "ready": false,
  "missing": [],
  "overrides": {},
  "preview": {}
}
```

### 9.3 preview

负责展示即将提交的 item，不提交。

必须展示：

- offer_id。
- name。
- price。
- currency_code。
- images 数量。
- description_category_id。
- type_id。
- attributes 数量。
- missing。

### 9.4 confirm/publish

必须满足：

```text
real 模式：preview.ready == true
人工确认：true
权限：publish:ozon
```

---

## 10. 人工审核工作流

### 10.1 为什么必须有人审

因为真实上架涉及：

- 平台规则。
- 侵权。
- 品牌。
- 价格。
- 图片合规。
- 类目属性。
- 账号风险。

### 10.2 人审页面需要展示

| 区块 | 内容 |
|---|---|
| 商品概览 | 中文名、俄文标题、类目、状态 |
| 供应商 | Top 3 供应商、价格、MOQ、URL |
| 利润 | 毛利率、成本拆解、风险 |
| Listing | 标题、卖点、描述、关键词 |
| 图片 | 主图、详情图、托管状态 |
| Ozon 准备 | 类目/type/属性/missing |
| 操作 | 通过、退回、发布、拒绝 |

### 10.3 人审动作

```text
approve_listing
request_revision
reject_candidate
confirm_publish
```

每个动作都要写入 decision_event。

---

## 11. 发布后工作流

### 11.1 发布成功

```text
PUBLISHING -> PUBLISHED -> MONITORING
```

记录：

- ozon_product_id。
- task_id。
- offer_id。
- payload_json。
- result_json。

### 11.2 发布失败

```text
PUBLISHING -> PUBLISH_FAILED
```

必须保留：

- Ozon 错误。
- 原始 payload。
- 缺失字段。
- 修复建议。

### 11.3 监控

后续应采集：

- 曝光。
- 点击。
- 加购。
- 销量。
- 退货。
- 利润。
- 审核状态。

---

## 12. 反馈学习工作流

### 12.1 反馈来源

- 人工拒绝原因。
- 发布失败原因。
- 实际销售结果。
- 退货原因。
- 代理人反馈。
- 供应商履约表现。

### 12.2 写入对象

| 数据 | 表/对象 |
|---|---|
| 人工决策 | decision_event |
| 经验总结 | agent_memory |
| 运营偏好 | preference memory |
| 结果指标 | outcome_json |

### 12.3 学习原则

不要让系统“自动学习”模糊文本后直接改变规则。

推荐：

```text
记录反馈 -> 周期性反思 -> 生成人类可读经验 -> 人工确认规则变更
```

---

## 13. 工作流成熟度

| 级别 | 描述 | 当前目标 |
|---|---|---|
| L0 | 手动脚本 | 已超过 |
| L1 | API 可触发 | 当前已有 |
| L2 | 状态可追踪 | 当前已有雏形 |
| L3 | 失败可恢复 | 需要加强 |
| L4 | 人审工作台 | 需要建设 |
| L5 | 部分自动化闭环 | 中期目标 |
| L6 | 数据驱动优化 | 长期目标 |

---

## 14. 最终推荐

工作流设计最终应遵循：

```text
自动发现机会
自动找货源
自动生成资料
自动准备发布
人工确认发布
自动记录结果
半自动复盘学习
```

不要追求“无脑全自动”，而是追求“每一步都清楚、可控、可回放”。
