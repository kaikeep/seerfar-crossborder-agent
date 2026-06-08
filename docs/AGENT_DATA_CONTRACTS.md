# Agent 数据契约规格

> 版本：2026-06-08
> 定位：定义跨境电商 Agent OS 中关键数据对象、字段责任、事件记录、外部结果回写和审计要求。  
> 原则：数据契约是 Agent 应用的骨架。没有数据契约，Agent 会变成不可追踪的黑箱。
> 当前状态：业务数据契约已覆盖候选、任务、供应商、记忆、履约、发布和决策事件；生产化前还需统一运行时数据库来源，避免 K8s/Postgres/Alembic 与 raw SQLite 读写形成双库。新增偏好模型/OPE 代码后，`decision_event` 的人工采纳/拒绝样本和 propensity 将成为学习闭环的关键契约。

---

## 1. 数据设计原则

### 1.1 单一事实来源

业务事实最终必须落数据库。

```text
LLM 输出不是事实
OpenClaw 页面不是事实
Coze/Dify 对话不是事实
MCP 工具返回不是事实
DeepSeek 的解释不是运行时最终裁判
写入 DB 后，才成为系统事实
```

### 1.2 状态与内容分离

状态字段不要塞进大 JSON。

推荐：

```text
status / current_stage = 可查询、可筛选的主状态
extra_json = 扩展内容、模型输出、上下文
```

### 1.3 原始数据与归一化数据并存

例如 OpenClaw 抓到供应商：

```text
supplier_name / price / moq = 归一化字段
raw_json = 原始抓取结果
```

这样既能查询，又能回放。

### 1.4 所有外部调用都要可审计

Ozon 发布 payload、OpenClaw callback、LLM 输出都必须能追溯。

---

## 2. 核心数据对象

## 2.1 product_candidate

定义：商品候选主对象。

责任：

- 保存一个商品机会的生命周期。
- 承载状态机。
- 聚合 listing、利润、OpenClaw、Ozon 等扩展结果。

关键字段：

| 字段 | 责任 |
|---|---|
| candidate_id | 业务唯一 ID |
| platform | Ozon/WB 等平台 |
| category_id | 内部类目 |
| name_cn | 中文商品名 |
| name_ru | 俄语商品名/标题 |
| status | 主状态 |
| current_stage | 当前阶段 |
| sourcing_mode | 履约/采购模式 |
| reason | 当前状态原因 |
| extra_json | 扩展 JSON |

### extra_json 建议结构

```json
{
  "listing": {},
  "profit_result": {},
  "openclaw": {},
  "openclaw_import": {},
  "weight_g": 300,
  "selection": {},
  "publish_prepare": {},
  "last_preview": {}
}
```

### 写入规则

| 写入者 | 可写内容 |
|---|---|
| ProductSelectionAgent | 基础候选、selection 元数据 |
| OpenClaw Gateway/Importer | openclaw、openclaw_import、weight_g |
| ProfitCalculator | profit_result |
| ListingAgent | listing |
| OzonPublisher | publish_prepare、last_preview、status |
| 人工审核 | reason、decision_event |

---

## 2.2 sourcing_task

定义：一次找货源任务。

可以来自：

- ReAct SourcingAgent。
- OpenClaw worker。
- OpenClaw 输出目录导入。

关键字段：

| 字段 | 责任 |
|---|---|
| task_id | 找货源任务 ID |
| candidate_id | 所属候选 |
| product_name_cn | 搜索商品名 |
| target_price_rub | 目标价格 |
| status | queued/running/success/failed |
| current_step | 当前进度 |
| final_decision | 总结 |
| final_output_json | 输出 |
| model_name | react/openclaw/openclaw-import |

### 状态

```text
queued
running
success
failed
cancelled
max_steps_exceeded
```

### 成功条件

```text
status == success
supplier_candidate >= 1
```

---

## 2.3 supplier_candidate

定义：候选供应商。

关键字段：

| 字段 | 责任 |
|---|---|
| task_id | 来源任务 |
| candidate_id | 所属候选 |
| supplier_name | 供应商名 |
| product_title | 1688 商品标题 |
| product_url | 商品链接 |
| product_image | 主图 |
| purchase_price_cny | 采购价 |
| moq | MOQ |
| location | 发货地 |
| similarity_score | 相似度 |
| supplier_score | 供应商分 |
| profit_score | 利润分 |
| final_score | 综合分 |
| estimated_profit_rate | 预估毛利 |
| rank_no | 排名 |
| risk_points | 风险 |
| raw_json | 原始数据 |

### raw_json 建议

```json
{
  "source": "openclaw",
  "1688_product_id": "...",
  "images": [],
  "price_tiers": [],
  "weight_g": 300,
  "supplier": {},
  "html_snapshot": "...",
  "screenshot_url": "..."
}
```

### 风险

risk_points 应为 JSON array。

示例：

```json
[
  "MOQ 高于 100",
  "图片疑似带品牌",
  "未确认重量"
]
```

---

## 2.4 sourcing_tool_call

定义：Agent 或执行器每一步记录。

用途：

- 回放。
- 调试。
- 审计。
- 判断 Agent 是否胡乱调用工具。

字段：

| 字段 | 责任 |
|---|---|
| task_id | 所属任务 |
| step_index | 步骤 |
| thought | 推理摘要或执行说明 |
| action_name | 工具名 |
| action_input | 输入 |
| observation | 输出 |
| status | success/failed |
| duration_ms | 耗时 |
| error_message | 错误 |

OpenClaw 也可以写入：

```text
openclaw_search
openclaw_detail
openclaw_image_collect
openclaw_callback
```

---

## 2.5 agent_report

定义：LLM Agent 报告。

保存：

- prompt 上下文。
- 输出。
- usage。
- model。
- 状态。

用途：

- 成本分析。
- 质量回放。
- Agent 结果追踪。

---

## 2.6 ozon_publish_task

定义：Ozon 发布任务。

关键字段：

| 字段 | 责任 |
|---|---|
| candidate_id | 候选 |
| offer_id | 卖家侧 SKU |
| task_id | Ozon import task id |
| status | IMPORTING/PUBLISHED/FAILED |
| ozon_product_id | Ozon 商品 ID |
| mode | mock/real |
| error | 错误 |
| payload_json | 提交内容 |
| result_json | 返回内容 |

### 强规则

真实发布必须保存 payload_json。

原因：

- 发布不可逆。
- 失败需要复盘。
- 成功也要知道提交了什么。

---

## 2.7 decision_event

定义：人工/系统决策事件。

用途：

- 记录人为什么接受/拒绝。
- 为未来学习提供样本。
- 避免事后用当前数据反推当时决策。

关键字段：

| 字段 | 责任 |
|---|---|
| candidate_id | 候选 |
| action | accept/reject/defer/confirm_publish |
| reason_raw | 原始理由 |
| reason_category | 分类 |
| features_json | 决策时特征快照 |
| outcome_json | 后续结果 |
| decided_by | 操作者 |
| slate_id | 展示批次 |
| propensity | 展示概率 |
| policy_version | 策略版本 |

### 原则

features_json 必须记录“决策当时”的值。

不能事后用最新数据补。

---

## 2.8 agent_memory

定义：长期记忆。

类型：

- preference。
- decision。
- experience。
- warning。
- category_insight。

示例：

```json
{
  "scope": "category:123",
  "mem_type": "experience",
  "content": "儿童玩具类目中，带品牌图案的供应商容易造成 Ozon 审核失败。",
  "importance": 0.8
}
```

---

## 3. 外部输入契约

## 3.1 OpenClaw callback

推荐结构：

```json
{
  "task_id": "oc_20260605_xxx",
  "status": "success",
  "decision": "找到 3 个候选供应商",
  "suppliers": [
    {
      "supplier_name": "义乌测试工厂",
      "product_title": "太阳帽",
      "product_url": "https://detail.1688.com/offer/...",
      "purchase_price_cny": 8.6,
      "moq": 2,
      "location": "浙江义乌",
      "supplier_years": 5,
      "is_factory": true,
      "similarity_score": 0.88,
      "supplier_score": 86,
      "profit_rate": 0.42,
      "rank": 1,
      "risk_points": []
    }
  ],
  "raw_result": {}
}
```

必填：

```text
task_id
status
suppliers 或 error_message
```

成功要求：

```text
status=success 且 suppliers 非空
```

---

## 3.2 OpenClaw 输出目录契约

推荐文件：

```text
staging.json
products.json
sourcing.json
listing.json
image-assets.json
```

### products.json

```json
{
  "products": [
    {
      "rank": 1,
      "title": "...",
      "url": "...",
      "shopName": "...",
      "price": {},
      "moq": "2件起批",
      "weight": "300g"
    }
  ]
}
```

### listing.json

```json
{
  "listings": [
    {
      "rank": 1,
      "ozonTitle": "...",
      "ozonBulletPoints": [],
      "ozonDescription": "...",
      "ozonCategory": "...",
      "ozonAttributes": {}
    }
  ]
}
```

### image-assets.json

```json
{
  "imageAssets": [
    {
      "rank": 1,
      "images": [
        {
          "classification": "main",
          "url": "https://...",
          "description": "主图"
        }
      ]
    }
  ]
}
```

---

## 4. API 响应契约

统一响应：

```json
{
  "success": true,
  "data": {},
  "message": "success",
  "error": null
}
```

失败：

```json
{
  "success": false,
  "data": null,
  "message": "上架失败",
  "error": "missing images"
}
```

原则：

- UI 只看 success 判断。
- data 保留结构化信息。
- error 保留机器可读/人类可读错误。

---

## 5. 事件与审计

建议所有关键动作写审计：

| 动作 | 审计事件 |
|---|---|
| 创建候选 | candidate.create |
| 选择候选 | candidate.select |
| 创建找货源任务 | sourcing.create |
| OpenClaw 回调 | sourcing.callback |
| 生成 listing | listing.generate |
| 上架 preview | publish.preview |
| 确认发布 | publish.confirm |
| 提交 Ozon | publish.submit |
| 发布失败 | publish.failed |
| 人工拒绝 | candidate.reject |

审计字段：

```json
{
  "event": "publish.confirm",
  "user_id": "me",
  "candidate_id": "cand_x",
  "before": {},
  "after": {},
  "created_at": "..."
}
```

---

## 6. 数据质量标准

### 6.1 候选商品可进入找货源

必须：

```text
candidate_id
name_cn
platform
status in SELECTED/DISCOVERED
```

### 6.2 可进入利润计算

必须：

```text
supplier_candidate >= 1
purchase_price_cny
```

建议：

```text
weight_g
moq
product_url
```

### 6.3 可进入 listing

必须：

```text
candidate_id
name_cn
supplier_candidate >= 1
```

建议：

```text
category_id
competitor_titles
keywords
profit_result
```

### 6.4 可进入 publish preview

必须：

```text
extra_json.listing.title_ru
price
```

### 6.5 可进入 real publish

必须：

```text
description_category_id
type_id
images >= 1
price
currency_code
preview.ready == true
human_confirmed == true
```

---

## 7. 数据契约成熟路线

### 阶段 1：能存

数据能写入表。

### 阶段 2：能查

字段可筛选、可聚合。

### 阶段 3：能回放

每次外部调用有输入输出。

### 阶段 4：能审计

每次人工和系统动作有事件。

### 阶段 5：能学习

决策和结果能变成经验。

---

## 8. 最终判断标准

一个数据对象设计完成后，问：

```text
谁创建它？
谁更新它？
谁消费它？
什么时候算成功？
什么时候算失败？
原始数据在哪里？
状态在哪里？
能不能回放？
能不能审计？
能不能用于学习？
```

回答不清楚，就说明契约还不够成熟。
