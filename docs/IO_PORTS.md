# 系统 I/O 口清单

> 截至 **2026-06-08** · 基于实际代码统计（端点数来自 `main.py` + `routers/*.py`，文件来自仓库实况）。
> 状态标记：🟢 在用 · 🟡 需配置/半自动 · 🔴 卡外部凭证 · ⚪ 已建未接

本文回答一个问题：**数据和信号从哪些口进系统、结果从哪些口出系统。**

> 2026-06-08 复核补充：I/O 口存在不等于生产入口已经收口。当前静态看板仍有本机 `localhost:8000` 配置，Web 镜像依赖生成资产，部分 POST 写入口未挂 `require(...)` 权限校验，运行时代码仍以 SQLite/raw `sqlite3` 为主；上线前需先收敛这些工程边界。新增 `/api/ml/preference/*`、`/api/ml/ope/report`、Ozon 内容评分/boost 接口后，学习和发布质量的 I/O 口已存在，但真实价值仍取决于决策样本与 Ozon 回流。

---

## 一图总览

```
 输入口                          处理中枢                      输出口
─────────────────────────   ──────────────────────   ─────────────────────────
 6 Seerfar CSV ┐                                       ┌─ 4 个看板(HTML)
 6 1688 CSV    ├─ 文件输入                              ├─ 60 个读 API (GET JSON)
 类目树/curl   ┘                ┌──────────────┐       ├─ selection_data.js / 映射JSON / 快照
 44 个写 API ──── 命令/数据 ───→│ SQLite 27 表 │──────→├─ listing 导出(md/text/json)
 LLM/汇率/Seerfar/Ozon ─ 外部拉取│  (记录中枢)   │       ├─ Ozon 上架推送 / 钉钉 / 邮件
 运营决策 ──── 人在回路 ────────→└──────────────┘       └─ /metrics · /health · JSON 日志
 .env ──── 配置
```

---

## 一、输入口（数据 / 信号进入）

### ① 文件输入（批量数据）
| 来源 | 数量 | 路径 | 说明 |
|---|---|---|---|
| Seerfar 报表 CSV | 6 导出 / **仅 3.5 消化** | `data/date_now/*.csv` | 类目→category_daily · 商品(SKU榜)→seller_top100_daily · 市场→category_keyword_daily · 标签→混入关键词表；**品牌/店铺未导入**。详见 [DATA_SOURCES.md](DATA_SOURCES.md) |
| 1688 商品 CSV | 6 | `backend/data/raw/1688_search/*.csv` | 找货源数据 |
| Ozon 类目树 | 1 | `categoryTree.txt` | 1.7 万类目，导入源 |
| Seerfar curl 模板 | 3 | `backend/data/seerfar_config/*.txt` | 抓取配置 |
| 登录 token | 4 | `.secrets/` · `login/.secrets/` | Playwright 登录态（gitignore） |

### ② API 写入口（命令 / 数据，约 44 个：POST 39 + PATCH 2 + DELETE 3）
| 域 | 代表端点 |
|---|---|
| CSV 上传导入 | `POST /api/import/{category-daily,seller-top100,sku-keyword,category-keyword}`、`/api/import/auto-scan` |
| 候选与决策 | `POST /api/candidates`、`/candidates/{id}/feedback`、`/candidates/{id}/decision`、`/api/preferences` |
| 履约（手工录单） | `POST /api/orders`、`PATCH /api/orders/{id}`、`POST .../shipments`、`PATCH /api/shipments/{id}`、`POST /api/inventory` |
| 记忆 / ML | `POST /api/memory`、`/api/memory/reflect-feedback`、`/api/selection/slate`（ε-greedy 探索） |
| 上架 | `POST /api/candidates/{id}/publish`（Ozon） |
| Agent 触发（启动信号） | `POST /api/agents/{market-brief,category-diagnosis,category-strategy,competitor-analysis,keyword-suggestion,sourcing,product-selection,listing,plan}` |
| 编排 / 运维 | `POST /api/orchestrator/{advance,run-full}`、`/api/ops/run-daily-pipeline`、`/api/ops/retry-stuck-listings` |
| 删除 | `DELETE /api/memory/{id}`、`/api/preferences/{id}` |

> 安全边界：`AUTH_ENABLED=true` 只是启用鉴权框架，不代表所有写入口都已受保护。2026-06-08 复核仍需关注导入、批量加池、重算、评分校准、每日流水线、编排器、Agent 触发等写端点是否显式挂 `Depends(require(...))`。

### ③ 外部系统拉取（系统主动去取）
| 外部 | 端点/地址 | 用途 | 状态 |
|---|---|---|---|
| Ollama（本地 LLM） | `127.0.0.1:11434` | 推理（deepseek-r1:14b） | 🟢 |
| DeepSeek | `api.deepseek.com` | LLM 云端兜底 | 🟡 需 key |
| 汇率（双源） | `exchangerate.host` · `open.er-api.com` | CNY↔RUB | 🟢 |
| Seerfar 后台 | Playwright 登录抓数 | 市场数据 | 🟡 半自动 |
| Ozon Seller API | `api-seller.ozon.ru` | 拉单/成交回流（L2） | 🔴 卡凭证 |

### ④ 人工 / 配置输入
- **运营决策**：看板上的「接受 / 拒绝 + 结构化理由」 → **本系统最高价值的学习信号**（喂 `decision_event`）
- **`.env` 配置**：LLM provider、Ozon 凭证、CORS 白名单、`AUTH_ENABLED`、限流参数…

---

## 二、输出口（结果 / 数据离开）

### ① 可视化看板（4 个静态 HTML，本机开发仍有 `API_BASE=localhost:8000`）
| 看板 | 内容 |
|---|---|
| `dashboard.html` | 主看板：机会榜 / 风险榜 / 类目钻取 |
| `selection_dashboard.html` | 6 层选品漏斗（A/B/C/D 分级） |
| `react_replay.html` | 候选回放 + 实时流水线监控 + 运营反馈 |
| `fulfillment_dashboard.html` | 下半场：履约 / 补货决策 / 库存 / 记忆 |

### ② API 读出口（60 个 GET，返回统一信封 JSON）
仪表盘 / 类目树 / 候选详情 / 订单 / 库存 / 记忆 / 补货建议 / 决策洞察 / Ozon 上架状态 / 任务监控 …

### ③ 文件产出
| 产物 | 路径 | 说明 |
|---|---|---|
| 看板数据 | `selection_data.js` | 生成器写出 |
| 评分回灌 | `data/mapping/category_scores.json` 等 4 个 JSON | 喂 dashboard 机会榜 |
| 每日快照 | `data/snapshots/*.json` + `diff_latest.json` | 评分归档 + 日 diff |
| **listing 导出** | `GET /api/agents/listing/export/{id}?format=` | markdown / text / json，供人工贴 Ozon |

> 文件资产边界：`selection_data.js` 与 `data/mapping/*.json` 是生成产物/数据产物，当前并非全部由 Git 管理；Docker/CI 构建 Web 镜像前必须先生成、提交、挂载或改为运行时下载。

### ④ 外部推送
| 出口 | 实现 | 状态 |
|---|---|---|
| Ozon 上架 | `ozon_client` → `/v3/product/import`（mock/real） | 🟡 接入层已建，真推需凭证+类目+图片 |
| 钉钉 | `notifier` dingtalk webhook | 🟢 |
| 邮件 | `notifier` SMTP | 🟢 |

### ⑤ 可观测输出
- `GET /metrics`（Prometheus：请求量/时延/各业务指标）
- `GET /health`（存活探针）
- 结构化 JSON 日志（含 `request_id`，`LOG_FORMAT=json`）

### ⑥ 数据持久层（系统记录中枢，既存既出）
**SQLite 27 张表**。关键数据产物：
- `agent_report`（Agent 报告）· `agent_memory`（长期记忆，recall 回喂）
- `decision_event`（⭐ ML 训练样本：特征快照 + 决策 + propensity）
- `candidate_feedback`（预测 vs 实际对账）· `ozon_publish_task`（上架跟踪）

---

## 三、数据/控制/学习 三个平面

| 平面 | 入 → 出 |
|---|---|
| **数据平面** | CSV / 类目树 进 → 评分 / 候选 / 记忆 → 看板 / JSON / 导出 出 |
| **控制平面** | API 写入触发 Agent → orchestrator/planner 编排执行 → 状态机推进 |
| **学习回路** | 运营决策(入) → `decision_event`(存) → 偏好洞察 / 未来模型(出) → 回喂选品 |

---

## 四、对照整体架构方向（七层）

把上面的 I/O 口归到设计中的七层，看每层"对外的口"在哪：

| 层 | 对应 I/O 口 | 当前状态 |
|---|---|---|
| **交互入口**（OpenClaw 多渠道 + 轻量触发） | 输入③人工决策、②Agent 触发；输出①看板、④钉钉/邮件 | 🅿️ OpenClaw 延后立项（PROJECT.md §16 阶段十一）；现以看板 + REST 代替 |
| **调度执行**（后端自带定时 + 重试） | `POST /api/ops/run-daily-pipeline`、Celery/BackgroundTasks、重试端点 | 🟢 |
| **感知**（市场 + 供应链 + 历史库） | 输入①CSV/类目树、③Seerfar/汇率、`agent_memory` recall | 🟢（市场/供应链）· L2 回流 🔴 |
| **决策关口**（是否继续/重试/等人/发布） | 状态机、规则、阈值、API 缺项检查；未来统一 DecisionGate | 🟡 已分散存在 |
| **LLM 节点**（文本/语义/开放式分析） | 外部拉取 LLM（Ollama 本地 + DeepSeek 兜底）；Planner/ProductSelection/Listing | 🟢 本地 · 🟡 强模型云端需 key |
| **执行**（Sourcing/利润/Listing 封装 skill） | Agent 触发端点 → 工具执行 → listing 导出 / Ozon 推送 | 🟢 上半场 · 🟡 上架 |
| **记忆**（情景 + 经验，含时间衰减） | `agent_memory`（importance×recency）、`decision_event` | 🟢 |
| **反思**（LLM 归因，样本足转定量） | `reflect`、`decision-insights`、`feedback-reconcile`（偏差归因分解）、`selection-coverage`（幸存者偏差体检 + ML 就绪度门闸）、（未来）偏好模型/OPE | 🟡 归因分解 + 描述统计已通，定量模型待数据（卡幸存者偏差 / 样本量） |

> **一句话**：现在"交互入口"层用看板 + REST 顶着（OpenClaw 延后），其余六层的 I/O 口大多已就位；业务硬缺口是 **L2 真实回流** 和 **Ozon 真实上架**（卡 Ozon 卖家凭证/类目属性/图片公网托管），工程硬缺口是 **Web 生成资产、同源 API_BASE、写入口鉴权、SQLite/Postgres 统一**。

---

## 附：统计口径

- 端点数：`grep @app./@router. main.py routers/*.py` → GET 60 / POST 39 / PATCH 2 / DELETE 3（不含 `/docs` 等框架路由）
- 表数：`db/models.py` `ALL_TABLES` = 27（与 `init_schema.sql` 由 `test_db_schema.py` 守护一致）
- 外部地址：`grep https?:// services/ agents/`
