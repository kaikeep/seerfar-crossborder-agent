# Seerfar × 1688 × Ozon 跨境运营系统

> 用 **Seerfar** 判断俄罗斯市场 → 用 **1688** 找中国货源 → 按产品成熟度选「跨境 / 本土」模式跑 **Ozon**。

> **一句话现状**：选品看板主线**可跑**；找货源 / 上架 / 履约 / 学习闭环是已搭好的进阶能力，**部分 mock、部分待接线**。

> **2026-06-08 文档同步**：全量 pytest 当前为 `616` 个 item / `55` 个测试文件，使用 `C:\Users\yunchen12\miniconda3\envs\pycharm_project\python.exe` 可跑通；代码规模约 `35` 个 service / `126` 个 API 端点。生产化仍有几个明确前置：Web 镜像需要处理 `selection_data.js` / `data/` 生成资产，静态页 `API_BASE=localhost` 只适合本机开发，写接口鉴权覆盖需补齐，K8s/Postgres 配置还没有和运行时代码完全统一，图片托管真实上传需要 `IMAGE_HOST_*` + `boto3`。
>
> **架构口径校准**：当前项目优先是“规则型业务工作流 + 决策关口 + 少量 LLM 节点工具”，不是让 DeepSeek 统一决策一切。利润、发布缺项、重试、暂停、人工确认、模型就绪度这些都应走确定性规则；LLM 主要负责文本生成、语义理解和开放式分析。

---

## ⚡ MVP：先把「选品看板」跑起来（不依赖 LLM）

最小可用主线 = **Seerfar CSV → 导入 → 规则评分 → 看板机会榜**。
每天导出 CSV，系统告诉你「今天哪些类目值得做」。这条线零 LLM 依赖、现在就能跑。

```powershell
# 1. 确认当天 6 张 CSV 在 data/date_now/（Category/Product/Market/Hashtag/Brand/Shop）
# 2. 导入 + 评分（--no-selection 跳过 LLM 选品，零外部依赖）
python backend/daily_pipeline.py --no-selection
# 3. 起后端
cd backend; uvicorn main:app --reload --port 8000
# 4. 浏览器打开 dashboard.html，看真实机会榜 / 风险榜
```

**跑到看板显示你 CSV 算出的榜单 = MVP 达成。**

> 想再进一步：去掉 `--no-selection` 会跑 LLM 选品（需配好 LLM —— 默认 DeepSeek，`.env` 设 `DEEPSEEK_API_KEY`；或本地 Ollama）。

---

## 📍 当前真实状态（诚实版）

**主线（选品看板）— ✅ 可跑**
导入 [`seerfar_importer`](backend/services/seerfar_importer.py) → 评分 [`category_scorer`](backend/services/category_scorer.py)（5 维加权）→ 看板。

**进阶能力 — 已建，但非 MVP 必需 / 部分 mock**

| 能力 | 状态 |
|---|---|
| 1688 找货源（ReAct + 8 工具） | ⚠️ 数据是 mock/CSV；openclaw 真实抓取已留钩子（[`sourcing_tools`](backend/tools/sourcing_tools.py)） |
| Ozon 上架（`ozon_client` mock/real） | ⚠️ mock 可端到端跑，真实上架待凭证 + 类目映射 + 图片 |
| 履约 / 补货（订单 / 物流 / 库存） | ⚠️ 表格级已建，数据靠手填 |
| 记忆 + 反思 + 偏好 + 反馈校准 | ✅ 引擎 + 燃料管道均已接线（探索 / 反思 / 归因 / scope / 体检）；定量模型待数据 |

**学习闭环接线进度（2026-06-02）**
- ✅ **scope 断点已修**：选品多 scope recall（`global` + 各 `category:xxx` 避坑经验）。
- ✅ **ε-greedy 探索已接**：`exploration` 进 `daily_pipeline` Stage3.5，记 `propensity`（填 OPE 地基）。
- ✅ **反馈→反思已接**：`reflect_from_feedback` 进 Stage5，反馈自动转 candidate/category 记忆。
- ✅ **归因分解已做**：利润偏差拆为采购/退货/售价漂移 vs 模型残差，校准据此门控调权（不修错地方）。
- ✅ **幸存者偏差**：已加体检 + ML 就绪度门闸（`GET /api/analysis/selection-coverage`）+ 执行面存未入选观测池；**剩余靠人工**把反馈录入扩到非 A 级。
- 🔴 **执行层对账**（上架提交 vs Ozon 实际生效内容回读）：待 Ozon 凭证（Step 8）。预估售价已落库，数据前置就位。

**⚠️ 注意事项**
- **项目当前已有 Git 仓库**，但存在生成/数据类未跟踪资产；提交或构建前先确认 `selection_data.js`、`categoryTree.txt`、`data/mapping/*` 等文件的来源和处理方式。
- **两套评分**：看板 4 级（`build_selection_data.py`）vs 后端 5 级（`category_scorer.py`），算法 / 阈值不同、勿混用；**MVP 走后端那套**。
- **LLM 模型**：代码默认 `provider=deepseek`（DeepSeek API，`.env` 设 `DEEPSEEK_API_KEY` 即用 `deepseek-chat`）。想用本地 Ollama：`LLM_PROVIDER=ollama` + `LLM_MODEL=deepseek-r1:14b`。切换是纯 env，不改 agent。

---

## 🎯 理想架构（roadmap）

把选品做成一个**会从真实结果学习的闭环**：

```
选品打分（规则 + 偏好模型）
      → ε-greedy 展示（探索，记 propensity）
      → 运营决策（accept/reject）
      → 上架执行 → 真实销量/利润/退货
      → 反馈校准（去偏）→ 把偏好模型「往更准的方向拉」
      ↺ 回到打分
```

- **三层反馈**：决策层 `decision_event` / 执行层（上架对账，待建）/ 结果层 `candidate_feedback`。
- **偏好模型**：L0 描述统计（已有）→ L1 可解释逻辑回归 → L2 pairwise 排序 → L3 OPE 策略评估。**与数据量挂钩，别跳级**。
- **反事实**：ε-greedy 探索 + propensity 去偏，防止模型固化成运营偏见（幸存者偏差）。
- **reward 双层**：短期模仿运营（样本快）+ 长期真实成败校准（慢、去偏）。

> 偏好模型 = 会自己长权重的加权器（负责把决策做准）；反事实 = 强制探索 + 真实结果当尺（防止在歪地图上收敛）。两者一个向心、一个离心，平衡出长期质量。

---

## 业务模型

### 两条业务线

| 模式 | 货在哪 | 适合 | 系统重点 |
|------|--------|------|---------|
| 🌐 **跨境** | 中国 / 集运仓 | 新品测试、轻小件、低风险试错 | 每单跟单 + 物流时效 |
| 🏠 **本土** | 俄罗斯本土仓 | 已验证爆品、稳定复购、放量 | 库存管理 + 补货周期 |

策略：**新品走跨境测水温 → 跑出来转本土备货放量**（`mode_advisor` + 双平台费率）。

### 11 步业务链
```
数据选品 → 1688 找货源 → 供应商沟通 → 商品卡制作 → 上架销售
                                              ↓
       补货/淘汰 ← 数据复盘 ← 履约跟单 ←───────┘
```
上半场（选品 → 找货源 → 模式分叉 → 写商品卡）已闭环；下半场（履约 / 补货）表格级已建，硬缺口是 Step 8 真实上架（Ozon 凭证）与真实成交回流。

---

## 评分模型（后端 5 维，MVP 用这套）

| 维度 | 权重 | 说明 |
|------|------|------|
| 增长 growth | 0.30 | 销售额 / 销量增长率 |
| 竞争 competition | 0.25 | 竞对数 / 品牌数 / 集中度 |
| 利润 profit | 0.20 | 均价 → 客单价黄金区间 |
| 物流 logistics | 0.15 | 重量 / 体积，越轻小越好 |
| 风险 risk | -0.10 | 退货率 / 季节性（减项） |

`opportunity_score` → 5 级 A+/A/B/C/D（阈值 80/65/50/35）。
**权重现在可校准**：反馈对账 → `scorer_calibrator` 提案 → `POST /api/analysis/scorer-calibration/apply` 落 `data/scorer_weights.json`（文件不存在则用上表默认）。

---

## 项目结构

```
project2/
├── README.md / PROJECT.md / FEATURES.md / DEV_GUIDE.md / TESTING.md
├── dashboard.html              # 主看板：机会榜 / 风险榜（MVP 出口）
├── selection_dashboard.html    # 漏斗看板（旁路文件通路，MVP 后可废弃）
├── react_replay.html           # 候选回放 + 流水线监控
├── fulfillment_dashboard.html  # 履约 / 补货 / 库存看板
├── build_selection_data.py     # CSV → 看板 JSON（旁路，与后端评分是两套）
├── login/                      # Seerfar 自动登录（Playwright）→ token
├── data/
│   ├── date_now/               # 6 张当日 CSV（导入入口）
│   ├── mapping/                # 类目树 + 评分回灌
│   └── snapshots/              # 每日评分归档 + diff
├── docs/                       # 专项文档（数据源 / IO / 部署 / 结构）
├── deploy/                     # Docker / K8s / Prometheus / Grafana
└── backend/                    # Agent 系统
    ├── agents/                 # 业务 Agent + 可选 Planner + LLM client 抽象
    ├── services/               # 评分 / 利润 / 反馈 / 校准 / 记忆 / 反思 / 探索 / 履约 …
    ├── tools/                  # ReAct 工具集（找货源，openclaw 钩子已留）
    ├── auth/ tasks/ db/ migrations/ tests/
    ├── main.py                 # FastAPI 入口 + 端点
    └── init_schema.sql         # SQLite 27 张表
```

---

## 文档地图

| 想了解 | 看 |
|--------|----|
| **全景脊柱(先看这个)** | [docs/OVERVIEW.md](docs/OVERVIEW.md) — 定义/命题/现状/限制/路线一页通 |
| 项目定位 / 架构 / 路线图 | [PROJECT.md](PROJECT.md) |
| 文件结构地图 | [docs/PROJECT_STRUCTURE.md](docs/PROJECT_STRUCTURE.md) |
| 系统 I/O 口清单 | [docs/IO_PORTS.md](docs/IO_PORTS.md) |
| Seerfar 数据源字典 | [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md) |
| 功能清单（DB / API / 前端） | [FEATURES.md](FEATURES.md) |
| 开发上手 / 测试 | [DEV_GUIDE.md](DEV_GUIDE.md) · [TESTING.md](TESTING.md) |

---

## 常见问题

**Q：看板 KPI 全是 0 / 机会榜空？**
确认 `data/date_now/` 有 6 张当日 CSV，且跑过 `python backend/daily_pipeline.py --no-selection`。

**Q：点了"生成日报 / 同步数据"没反应？**
后端没起。`cd backend; uvicorn main:app --reload --port 8000`。

**Q：Agent / 选品报 model not found？**
默认走 DeepSeek API（`.env` 设 `DEEPSEEK_API_KEY`）。若用本地 Ollama 报模型不符：`LLM_PROVIDER=ollama` + `LLM_MODEL=deepseek-r1:14b`。改 `.env` 后**重启服务器**才生效。

**Q：Seerfar token 过期？**
跑 `login/` 下的自动登录脚本，有滑块在弹出浏览器里手动处理。
