# OpenClaw 执行器规范

> 版本：2026-06-08
> 定位：定义 OpenClaw 在跨境电商 Agent OS 中的角色、通信方式、抓取策略、失败恢复和部署建议。  
> 核心判断：OpenClaw 是浏览器执行器，不是主系统。
> 当前边界：FastAPI/DB 仍是唯一业务状态源；OpenClaw 接入前应先收紧 API 鉴权、worker token、回调幂等和数据库运行时配置。OpenClaw 只负责执行/回传观察，不负责替代 DecisionGate 做发布、重试、拒绝等业务判断。

---

## 1. OpenClaw 的最终角色

OpenClaw 的职责：

```text
打开 1688
保持登录态
搜索关键词
进入商品详情页
抓供应商/价格/MOQ/图片/规格
生成截图/HTML 快照
回传结构化结果
```

OpenClaw 不负责：

```text
是否接受候选商品
是否利润过线
是否生成 listing
是否上架 Ozon
是否更新长期记忆
是否给代理人分配任务
```

原因：

OpenClaw 擅长网页执行，不擅长业务状态治理。主状态必须归 FastAPI/DB。

---

## 2. 两种接入模式

## 2.1 Worker 轮询回调模式

适合：长期自动化。

流程：

```mermaid
sequenceDiagram
    participant OC as OpenClaw Worker
    participant API as FastAPI
    participant DB as DB
    participant Site as 1688

    API->>DB: 创建 queued sourcing_task
    OC->>API: GET /api/openclaw/tasks/pending
    API->>DB: 标记 running
    OC->>Site: 搜索/详情/图片
    OC->>API: POST /api/openclaw/callback
    API->>DB: 写 supplier_candidate
```

推荐接口：

```text
POST /api/openclaw/tasks
GET  /api/openclaw/tasks/pending?worker_id=xxx
POST /api/openclaw/tasks/{task_id}/heartbeat
POST /api/openclaw/callback
GET  /api/openclaw/tasks/{task_id}
```

优点：

- OpenClaw 不需要暴露端口。
- 本地机器可以当 worker。
- 国内云机器也可以当 worker。
- 长任务不阻塞 FastAPI。
- 失败容易记录。

缺点：

- 需要 worker 循环逻辑。

结论：推荐作为中长期主接入。

---

## 2.2 输出目录导入模式

适合：当前 OpenClaw skill 工作流、人工调试。

流程：

```text
OpenClaw skill 运行
生成 output_dir
FastAPI 导入目录
创建/更新 candidate
写 sourcing_task
写 supplier_candidate
写 listing/image_assets
候选进入 READY_FOR_REVIEW
```

推荐输出：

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

优点：

- 不要求 OpenClaw 改成服务。
- 人工调试最直观。
- 能保留完整产物。
- 适合早期验证。

缺点：

- 自动化程度低。
- 需要文件路径管理。

结论：近期优先支持，长期保留。

---

## 3. 为什么不建议 FastAPI 直接同步调用 OpenClaw

同步调用模式：

```text
FastAPI -> OpenClaw /run -> 等待结果
```

问题：

- 1688 抓取可能 1-10 分钟。
- 浏览器可能卡验证码。
- HTTP 请求可能超时。
- OpenClaw 本地部署时要暴露端口。
- 失败恢复弱。

适合：

- 本地开发。
- 很短的工具调用。

不适合：

- 每日自动任务。
- 多候选批量找货源。
- 生产系统。

---

## 4. 1688 抓取策略

### 4.1 搜索关键词策略

关键词来源：

- 商品中文名。
- 类目名。
- LLM 生成同义词。
- 竞品标题抽词。
- 人工补充。

推荐关键词数量：

```text
主关键词 1 个
备选关键词 2-3 个
```

不要一次大规模搜索，容易触发风控。

### 4.2 搜索结果筛选

筛选标准：

- 标题相似。
- 价格在合理区间。
- MOQ 可接受。
- 有主图。
- 有供应商信息。
- 不明显品牌侵权。

### 4.3 详情页抓取

必须抓：

- 商品标题。
- 商品 URL。
- 价格/阶梯价。
- MOQ。
- 供应商名。
- 发货地。
- 主图。
- 详情图。

建议抓：

- 重量。
- 尺寸。
- 规格。
- 材质。
- 供应商年限。
- 回购率。
- 是否工厂。
- 交易量。

### 4.4 图片策略

必须区分：

| 图片类型 | 用途 |
|---|---|
| main | Ozon 主图候选 |
| sku | 规格图 |
| detail | 详情页图 |
| size | 尺寸图 |
| package | 包装图 |
| scene | 场景图 |

Ozon 真实上架最好使用：

```text
main + detail + size/scene
```

需要避免：

- webp。
- 带水印。
- 带中文促销字。
- 带 1688 店铺信息。
- 侵权品牌 logo。

---

## 5. 登录态与风控

### 5.1 登录态

OpenClaw 应使用持久化浏览器 profile。

保存：

- cookie。
- localStorage。
- session。
- 用户代理。

不要每次任务都重新登录。

### 5.2 验证码处理

遇到验证码：

```text
暂停任务
截图
状态标记 manual_required
通知人工
人工处理后继续
```

不要无限重试。

### 5.3 频率控制

建议：

```text
搜索页间隔 3-8 秒
详情页间隔 5-12 秒
每个候选最多查看 5-10 个商品
每小时任务数可配置
```

### 5.4 IP 与部署

推荐顺序：

```text
本地真实网络
国内云机器
海外云机器
```

海外云抓 1688 不推荐。

---

## 6. Worker 设计

### 6.1 Worker 主循环

伪代码：

```python
while True:
    tasks = api.claim_pending(worker_id, limit=1)
    if not tasks:
        sleep(10)
        continue
    for task in tasks:
        try:
            api.heartbeat(task_id, "starting")
            result = run_1688_sourcing(task)
            api.callback(task_id, status="success", suppliers=result)
        except CaptchaRequired:
            api.callback(task_id, status="failed", error_message="captcha_required")
        except Exception as e:
            api.callback(task_id, status="failed", error_message=str(e))
```

### 6.2 Worker ID

建议格式：

```text
oc-local-windows-001
oc-cn-cloud-001
oc-laptop-manual
```

### 6.3 心跳

心跳内容：

```json
{
  "worker_id": "oc-local-1",
  "current_step": 3,
  "message": "正在抓取第 2 个商品详情"
}
```

心跳用途：

- UI 展示。
- 判断任务是否卡死。
- 自动重试。

---

## 7. Callback 数据契约

### 7.1 成功回调

```json
{
  "task_id": "oc_20260605_xxx",
  "status": "success",
  "decision": "找到 3 个候选供应商，rank1 适合小批量测品",
  "suppliers": [
    {
      "rank": 1,
      "supplier_name": "义乌某工厂",
      "product_title": "太阳帽",
      "product_url": "https://detail.1688.com/offer/xxx.html",
      "product_image": "https://...",
      "purchase_price_cny": 8.6,
      "moq": 2,
      "location": "浙江义乌",
      "supplier_years": 5,
      "is_factory": true,
      "similarity_score": 0.88,
      "supplier_score": 86,
      "profit_rate": 0.42,
      "risk_points": ["需确认包装尺寸"],
      "images": [],
      "weight_g": 300
    }
  ],
  "raw_result": {}
}
```

### 7.2 失败回调

```json
{
  "task_id": "oc_20260605_xxx",
  "status": "failed",
  "error_message": "captcha_required",
  "raw_result": {
    "screenshot": "https://...",
    "url": "https://s.1688.com/..."
  }
}
```

---

## 8. 失败分类与处理

| 错误 | 类型 | 自动重试 | 人工介入 |
|---|---|---|---|
| no_result | 搜索无结果 | 换关键词 | 可 |
| captcha_required | 验证码 | 否 | 必须 |
| login_expired | 登录过期 | 否 | 必须 |
| page_timeout | 页面超时 | 可 | 可 |
| parser_error | 页面结构变化 | 否 | 开发处理 |
| price_missing | 价格缺失 | 可换商品 | 可 |
| image_missing | 图片缺失 | 可 | 可 |
| risk_brand | 侵权风险 | 否 | 必须 |

---

## 9. OpenClaw 与 LLM 的边界

### 9.1 OpenClaw 不需要 LLM 的地方

- 打开页面。
- 获取 DOM。
- 提取明确字段。
- 下载图片。
- 截图。

### 9.2 可以用 LLM 的地方

- 从复杂详情文案里归纳材质。
- 判断标题相似度。
- 识别风险。
- 生成采购建议。

### 9.3 推荐

```text
先结构化解析
解析不了再 LLM
LLM 结果必须保留原文依据
```

---

## 10. 部署建议

### 10.1 本地开发

```text
FastAPI: localhost:8000
OpenClaw: 本地浏览器
DB: SQLite
```

### 10.2 混合部署

```text
云端：FastAPI / DB / Redis / Web
本地或国内机器：OpenClaw worker
```

推荐。

### 10.3 全云部署

只有在以下条件满足后考虑：

- 1688 登录态稳定。
- 验证码处理方案成熟。
- 国内云 IP 稳定。
- worker 可自动恢复。
- 失败率可接受。

---

## 11. 安全

OpenClaw worker 调 API 必须使用 token。

推荐：

```text
AUTH_ENABLED=true
worker token role: operator
权限：run:sourcing
```

不要：

- 暴露 OpenClaw 本地端口。
- 把 1688 cookie 放进前端。
- 把 worker token 写进公开仓库。

---

## 12. 观测指标

建议记录：

| 指标 | 作用 |
|---|---|
| 任务成功率 | 判断 OpenClaw 稳定性 |
| 验证码率 | 判断风控 |
| 平均抓取时间 | 评估效率 |
| 每任务供应商数 | 判断质量 |
| 图片可用率 | 影响上架 |
| price_missing_rate | 判断解析质量 |
| callback_failure_rate | 判断接口稳定 |

---

## 13. 成熟路线

### 阶段 1：手动输出目录导入

目标：OpenClaw 产物能进主系统。

### 阶段 2：worker 轮询

目标：FastAPI 能派任务，OpenClaw 自动领取。

### 阶段 3：多 worker

目标：本地/云多执行器并行。

### 阶段 4：自动失败恢复

目标：超时、无结果、关键词失败自动重试。

### 阶段 5：执行器监控台

目标：能看到每台 OpenClaw worker 的状态、登录态、失败原因。

---

## 14. 最终判断标准

OpenClaw 接入是否成熟，看这几个问题：

```text
是否不需要暴露 OpenClaw 端口？
是否能保留登录态？
是否能结构化回传供应商？
是否能回传失败原因？
是否能保存截图/HTML？
是否能被 FastAPI 状态机接住？
是否能人工接管验证码？
是否能避免伪装成功？
```

全部满足，才算真正接稳。
