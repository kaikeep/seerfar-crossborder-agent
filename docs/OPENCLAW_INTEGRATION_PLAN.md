# OpenClaw 集成方案

> 目标：在不硬塞 Coze/Dify 的前提下，把当前 FastAPI 项目和 OpenClaw 对齐成一套可运行、可扩展、可维护的运营系统。
> 2026-06-08 复核：本文是集成方案，不等于当前生产状态。现有系统已具备 FastAPI 状态中心、候选/任务/供应商/发布记录等基础，但上线前仍需统一 SQLite/Postgres 运行时、补齐写接口鉴权、处理 Web 生成资产与同源 API_BASE。OpenClaw 应作为执行器和交互入口接入，不应成为业务状态源或 LLM 决策中枢。

## 1. 结论

当前最适合的方案是：

```text
FastAPI 项目 = 状态中心 + 数据库 + 工作流 + 决策关口 + 选品/利润/listing/反馈学习
自有网页工作台 = 代理人/运营的主交互界面
OpenClaw = 浏览器执行器 + 1688 找货 + 定时任务 + 消息提醒
Coze/Dify = 暂不接入，仅作为未来可选的聊天入口
```

也就是说，现阶段不需要把 Coze/Dify 放进核心链路。它们不是必需组件，后续如果确实需要聊天式入口，再通过统一 Gateway API 轻量接入。

## 2. 系统边界

| 模块 | 职责 | 不负责 |
|---|---|---|
| FastAPI 后端 | 选品评分、候选状态、数据库、找货任务记录、利润测算、listing、Ozon 发布、反馈、记忆 | 浏览器自动化、消息送达 UI |
| 自有网页工作台 | 今日任务、候选详情、供应商结果、人工决策、反馈录入 | 自己做业务判断、自己维护状态 |
| OpenClaw | 1688 浏览器找货、截图、登录态/验证码处理、定时触发、消息提醒 | 选品逻辑、候选状态、长期记忆、直接写数据库 |
| Coze/Dify | 未来可选：聊天式入口、简单命令、工作流按钮 | 核心业务系统、大脑、账本 |

核心原则：

```text
FastAPI 是唯一业务状态源。
OpenClaw 不直接写数据库，只通过 API 回调。
网页是主操作台。
OpenClaw 只推提醒和链接，不承载完整业务详情页。
```

## 3. 最小运行服务

最小可行版本只需要启动两个核心服务。

### 3.1 FastAPI 后端

```powershell
cd backend
uvicorn main:app --reload --port 8000
```

职责：

- 提供 `/api/*` 业务接口
- 跑每日流水线
- 维护 `product_candidate` 状态机
- 保存 OpenClaw 找货结果
- 生成候选卡、listing、反馈记录
- 托管自有网页工作台

### 3.2 OpenClaw Runner

OpenClaw 负责：

- 每天定时触发任务
- 执行 1688 浏览器找货
- 回调 FastAPI
- 推送消息提醒
- 处理登录、验证码、页面异常等浏览器问题

OpenClaw 的端口和启动方式根据实际配置决定，例如：

```text
http://localhost:7000
```

### 3.3 可选服务

| 服务 | 什么时候需要 |
|---|---|
| 自有网页工作台 | 推荐由 FastAPI 直接托管，不单独启动 |
| Coze/Dify 云端 | 需要聊天式入口时再接 |
| Cloudflare Tunnel / ngrok / frp | 云端 Coze/Dify 需要访问本地 FastAPI 时才需要 |
| Dify 自部署 | 暂不建议当前阶段引入 |

## 4. 总体交互

```mermaid
flowchart TD
    A["OpenClaw 定时触发"] --> B["FastAPI 跑 daily_pipeline"]
    B --> C["生成候选 product_candidate"]
    C --> D["网页工作台显示今日任务"]
    D --> E["代理人查看候选详情"]
    E --> F["点击找货 / 接受 / 拒绝 / 生成 listing / 发布"]
    F --> B
    B --> G["调用 OpenClaw 执行 1688 找货"]
    G --> H["OpenClaw 访问 1688"]
    H --> I["OpenClaw 回调 FastAPI"]
    I --> B
    B --> J["OpenClaw 推送提醒"]
    J --> K["代理人打开网页详情页"]
```

## 5. 推荐网页交互

现阶段最推荐做一个统一的“运营工作台”，替代分散页面的日常入口。

### 5.1 今日任务页

回答三个问题：

```text
今天数据新不新？
今天有哪些候选要处理？
哪些任务卡住了？
```

应展示：

- Seerfar 数据是否已导入
- 今日 pipeline 是否运行
- 新增候选数
- 等待找货候选
- 找货失败候选
- 等待人工确认候选
- 等待反馈候选
- 下一步建议动作

### 5.2 候选详情页

围绕一个 `candidate_id` 展示完整判断链：

- 为什么推荐
- 类目机会分
- 1688 供应商列表
- 供应商截图/证据
- 利润测算
- 俄语 listing
- Ozon 发布状态
- 决策历史
- 反馈录入

操作按钮：

```text
触发找货
重跑找货
生成 listing
接受候选
拒绝候选
发布 Ozon
录入反馈
```

### 5.3 OpenClaw 任务页

专门看执行层状态：

- 任务队列
- 当前运行任务
- 找货成功/失败
- 登录过期
- 验证码卡住
- 截图和日志
- 手动继续/重试/取消

### 5.4 反馈学习页

用于把真实运营结果喂回系统：

- 实际销量
- 实际利润
- 实际退货
- 采购价偏差
- 物流异常
- 人工偏好
- 记忆和反思结果

## 6. FastAPI 与 OpenClaw 的 API 衔接

两者通过 API 双向通信。

```mermaid
sequenceDiagram
    participant OC as OpenClaw
    participant BE as FastAPI
    participant DB as Database
    participant A1688 as 1688

    OC->>BE: POST /api/gateway/command run_daily_pipeline
    BE->>DB: 导入 / 评分 / 选品
    BE-->>OC: 返回 run_id

    BE->>OC: 创建 1688_sourcing 任务
    OC->>A1688: 浏览器搜索 / 筛选 / 抓取 / 截图
    OC->>BE: POST /api/openclaw/callback
    BE->>DB: 写 sourcing_task / supplier_candidate
    BE->>DB: 推进候选状态
    BE-->>OC: 返回处理结果
```

## 7. Gateway API 设计

建议在 FastAPI 里新增一层 Gateway，外部系统只调用这层，不直接调用内部几十个接口。

推荐新增：

```text
POST /api/gateway/command
GET  /api/gateway/today
GET  /api/gateway/candidates/{candidate_id}/card
POST /api/openclaw/tasks
GET  /api/openclaw/tasks/pending
POST /api/openclaw/tasks/{task_id}/heartbeat
POST /api/openclaw/callback
GET  /api/openclaw/tasks/{task_id}
```

### 7.1 统一命令接口

```http
POST /api/gateway/command
```

请求示例：

```json
{
  "actor": "openclaw",
  "command": "run_daily_pipeline",
  "candidate_id": null,
  "params": {
    "platform": "OZON",
    "do_orchestrate": false
  }
}
```

建议先支持这些命令：

```text
run_daily_pipeline
get_today_report
start_sourcing
retry_sourcing
generate_listing
accept_candidate
reject_candidate
publish_to_ozon
record_feedback
```

### 7.2 今日报告接口

```http
GET /api/gateway/today
```

返回示例：

```json
{
  "summary": "今天新增 5 个候选，2 个已完成找货，1 个需要人工确认。",
  "data_fresh": true,
  "candidates": {
    "new": 5,
    "waiting_sourcing": 3,
    "waiting_review": 1,
    "failed": 1
  },
  "next_actions": [
    {
      "type": "review_candidate",
      "candidate_id": "cand_123",
      "title": "候选已生成 listing，等待确认"
    }
  ]
}
```

### 7.3 候选卡片接口

```http
GET /api/gateway/candidates/{candidate_id}/card
```

返回示例：

```json
{
  "candidate_id": "cand_123",
  "title": "厨房置物架",
  "status": "READY_FOR_REVIEW",
  "opportunity_score": 82.5,
  "profit_rate": 0.28,
  "suppliers_count": 6,
  "recommendation": "建议跨境测品",
  "detail_url": "http://localhost:8000/workbench/candidates/cand_123",
  "actions": [
    "accept_candidate",
    "reject_candidate",
    "retry_sourcing",
    "publish_to_ozon"
  ]
}
```

### 7.4 OpenClaw 回调接口

```http
POST /api/openclaw/callback
```

成功回调示例：

```json
{
  "task_id": "src_123",
  "candidate_id": "cand_123",
  "task_type": "1688_sourcing",
  "status": "success",
  "suppliers": [
    {
      "title": "1688 商品标题",
      "url": "https://detail.1688.com/...",
      "shop_name": "供应商名称",
      "price_cny": 12.8,
      "min_order_qty": 2,
      "sales_30d": 530,
      "rating": 4.7,
      "image_url": "https://...",
      "screenshot_url": "https://..."
    }
  ]
}
```

失败回调示例：

```json
{
  "task_id": "src_123",
  "candidate_id": "cand_123",
  "task_type": "1688_sourcing",
  "status": "blocked_captcha",
  "error": "1688 验证码需要人工处理",
  "screenshot_url": "http://openclaw/screenshots/src_123.png"
}
```

## 8. 1688 找货任务协议

FastAPI 发给 OpenClaw：

```json
{
  "task_type": "1688_sourcing",
  "task_id": "src_123",
  "candidate_id": "cand_123",
  "objective": "为 Ozon 候选寻找 1688 货源",
  "keywords": ["厨房置物架", "收纳架"],
  "constraints": {
    "max_price_cny": 25,
    "min_sales_30d": 50,
    "min_rating": 4.5,
    "need_screenshot": true
  },
  "callback_url": "http://localhost:8000/api/openclaw/callback"
}
```

OpenClaw 只负责执行和回传证据。

FastAPI 收到后负责：

```text
标准化字段
写入 sourcing_task
写入 sourcing_tool_call
写入 supplier_candidate
推进候选状态
触发利润测算
必要时生成 listing 或等待人工
```

## 9. 状态对齐

业务状态只认 FastAPI 的 `product_candidate.status`。

推荐状态链：

```text
DISCOVERED / SELECTED
-> SOURCING
-> SOURCE_FOUND
-> PROFIT_CHECKING
-> PROFIT_PASS / PROFIT_FAIL
-> LISTING_PREPARING
-> READY_FOR_REVIEW
-> LISTED / MONITORING
```

OpenClaw 任务状态只作为执行层状态：

| OpenClaw 状态 | FastAPI 处理 |
|---|---|
| queued | 保持 `SOURCING` |
| running | 保持 `SOURCING`，记录进度 |
| success | 写供应商，推进 `SOURCE_FOUND` |
| failed | 记录错误，允许重试 |
| timeout | 记录错误，进入重试队列 |
| blocked_login | 保持 `SOURCING`，推送人工登录提醒 |
| blocked_captcha | 保持 `SOURCING`，推送验证码提醒 |

如果要新增业务状态，最多新增一个：

```text
ACTION_REQUIRED
```

用于表示必须人工处理，例如登录、验证码、Ozon 属性缺失。

## 10. OpenClaw 消息提醒

OpenClaw 的推送只做提醒和跳转，不做完整业务界面。

推荐消息：

```text
今日生成 5 个候选，2 个已完成找货。
查看工作台：http://localhost:8000/workbench
```

```text
cand_123 找货完成，找到 6 个供应商。
查看详情：http://localhost:8000/workbench/candidates/cand_123
```

```text
1688 找货任务 src_123 卡住：需要人工处理验证码。
查看任务：http://localhost:8000/workbench/openclaw/tasks/src_123
```

## 11. Coze/Dify 的位置

当前阶段不接 Coze/Dify。

未来如果要接，只作为可替换的聊天入口：

```text
Coze/Dify -> FastAPI Gateway -> 当前项目逻辑 / OpenClaw
```

它们只调用：

```text
/api/gateway/today
/api/gateway/command
/api/gateway/candidates/{id}/card
```

它们不负责：

```text
选品评分
候选状态
找货执行
利润测算
长期记忆
数据库
每日流水线
```

## 12. 分阶段落地

### P0：先跑通 FastAPI 与 OpenClaw 找货闭环

目标：

```text
候选 cand_xxx
-> FastAPI 发 OpenClaw 找货任务
-> OpenClaw 找 1688
-> 回调 FastAPI
-> 写 supplier_candidate
-> 推进状态到 SOURCE_FOUND
```

要做：

- 新增 `OpenClawClient`
- 新增 OpenClaw callback API
- 修改 `sourcing_tools.py`，把真实找货接到 OpenClaw
- 在 `react_replay.html` 或新工作台展示 OpenClaw 结果

### P1：做统一网页工作台

目标：

```text
代理人每天主要看一个网页。
```

要做：

- 今日任务页
- 候选详情页
- OpenClaw 任务页
- 反馈学习页

### P2：接 OpenClaw 定时和推送

目标：

```text
OpenClaw 每天定时触发 pipeline，并在关键节点推送网页链接。
```

要做：

- OpenClaw 定时调用 `/api/gateway/command`
- pipeline 完成后推送今日报告
- 找货完成后推送候选详情
- 异常时推送人工处理链接

### P3：增强可靠性

目标：

```text
失败不丢、重复不乱、状态可恢复。
```

要做：

- API 鉴权
- 幂等 task_id
- 重试机制
- event outbox
- 任务超时处理
- 推送失败重试
- 操作审计

### P4：按需接 Coze/Dify

只有当你真的需要聊天式入口时再做：

- “今天有什么任务？”
- “接受 cand_123”
- “重跑找货”
- “发布这个候选”

接入方式仍然是 Gateway API，不改核心系统。

## 13. 推荐文件改造位置

建议新增：

```text
backend/integrations/
  openclaw_client.py
  gateway_service.py
  message_gateway.py
  schemas.py

backend/routers/gateway.py
```

建议改造：

```text
backend/tools/sourcing_tools.py
backend/agents/sourcing_react.py
backend/services/notifier.py
backend/main.py
```

建议新增网页：

```text
workbench.html
```

或者后续逐步把现有页面整合：

```text
dashboard.html
selection_dashboard.html
react_replay.html
fulfillment_dashboard.html
```

## 14. 最终判断

当前项目不需要推翻，也不需要硬塞 Coze/Dify。

最稳路线是：

```text
第一步：FastAPI + OpenClaw 找货闭环
第二步：自有网页工作台
第三步：OpenClaw 定时和推送
第四步：可靠性补强
第五步：如果需要，再接 Coze/Dify 作为聊天入口
```

一句话：

```text
OpenClaw 做执行和提醒，网页做主交互，FastAPI 做核心大脑和账本。
```
