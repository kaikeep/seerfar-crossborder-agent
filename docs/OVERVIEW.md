# 项目全景文档 · OVERVIEW

> 截至 **2026-06-08** · 一份"脊柱文档"——围绕项目的核心定义,把全部代码、现状、限制、路线串成一条线。
> 想快速了解项目从这份看;架构细节看 [PROJECT.md](../PROJECT.md),文件地图看 [PROJECT_STRUCTURE.md](PROJECT_STRUCTURE.md)。
> 凡涉及"做完了多少"一律**诚实标注**:🟢已建可用 / 🟡地基已铺未坐实 / 🔴卡外部依赖。

---

## 0. 一句话定义(北极星)

> **面向长周期稀疏反馈的跨境运营工作流系统 —— 用规则型决策关口保证流程可控,用运营采纳行为建模选品隐蔽性偏好,并以反事实评估缓解决策反馈偏差。**

这句话是整个项目的脊柱。下面所有内容都是它的展开或支撑。

---

## 1. 这是什么 / 解决什么真实问题

**业务层面**:一个俄罗斯 Ozon 跨境电商的"选品到运营"自动化系统——从海量类目里挑出值得做的商品 → 找 1688 货源 → 算利润 → 生成俄语商品卡 → 上架 → 履约补货 → 用真实结果反过来修正选品。

**研究层面**(定义里的难点):跨境选品的反馈**又慢又少又偏**——
- **长周期**:选品→上架→试销→出结果,以周/月计;
- **稀疏**:真正拿到市场反馈的候选极少;
- **有偏**:运营往往只上架/只回流"看好的"(A 级),失败的、没选的从不记录 → **幸存者偏差**。

在这种数据条件下做"学会运营的选品偏好"是真问题,也是本项目的学术价值所在。

---

## 2. 核心命题拆解(定义 → 组件)

定义是三个主张,每个都有对应实现或地基:

| 定义中的主张 | 学术含义 | 项目里的落地 | 状态 |
|---|---|---|---|
| **长周期稀疏反馈** | 周期长、样本少、credit assignment 难 | `candidate_feedback` 反馈表 + `selection_coverage` 偏差体检 | 🟡 |
| **用运营采纳行为建模隐蔽性偏好** | 从 accept/reject 揭示性偏好反推隐性判据 | `decision_event`(采纳+特征快照) → `decision_insights`(接受/拒绝对比) → `reflection`(采纳→经验) | 🟡 |
| **反事实评估缓解反馈偏差** | propensity + IPS/DR 估计反事实、纠偏 | `exploration`(ε-greedy 记 propensity/slate) + DISCOVERED 观测池(造 overlap) | 🟡 |

**内部逻辑(命题为何自洽)**:采纳行为**既是信号源又是偏差源**;反事实评估去纠它;能不能纠,命门在**探索 overlap**——没被 surface 过的候选 propensity=0,数学上纠不了。

```
采纳行为(建模偏好) ── 制造偏差 ──▶ 只采纳被surface的、偏A级
                                          │
探索池(造overlap)  ◀── 命门(linchpin) ──┤
                                          ▼
反事实评估(OPE)    ── 纠正偏差 ──▶ 还原"没被采纳"的反事实价值
```

---

## 3. 系统架构

### 3.1 三层心智模型(理解全项目的钥匙)

| 层 | 职责 | 代码位置 | 用 LLM? |
|---|---|---|---|
| **固定代码层** | 能不能做:导入/评分/利润/汇率/履约 | `services/` `tools/` `db/` | ❌ 确定性 |
| **工作流决策层** | 能否继续、是否重试、是否等人、是否发布 | `candidate_status` / `orchestrator` / 未来 `DecisionGate` | ❌ 规则优先 |
| **LLM 节点层** | 文本、语义、开放式分析:选品解释/找货源/listing | `agents/`(~10 业务 Agent) | ✅ 节点使用 |
| **记忆+学习层** | 做完复盘:反馈/记忆/反思/校准/归因 | `memory_service` `decision_service` `feedback_service` `reflection` `exploration` `selection_coverage` | 🟡 规则为主 |

> **一句话分权**:规则/状态机管"能不能继续",LLM 管"文本和开放式判断",记忆/反馈管"下次怎么更准",(未来 OpenClaw)管"你怎么指挥"。

### 3.2 七层架构(对应设计中的 I/O 分层,见 IO_PORTS.md)

| 层 | 当前状态 |
|---|---|
| 交互入口(OpenClaw 操作台) | 🅿️ 延后,现用看板+REST 代替 |
| 调度执行(定时+重试) | 🟢 |
| 感知(市场/供应链/历史) | 🟢 市场供应链 · 🔴 真实回流 |
| 决策关口(规则/状态机) | 🟡 已有状态机 · 待统一 DecisionGate |
| LLM 节点(DeepSeek/Ollama/Planner) | 🟢 可用 · 不是全局裁判 |
| 执行(Sourcing/利润/Listing) | 🟢 上半场 · 🟡 上架 |
| 记忆(情景+经验+衰减) | 🟢 |
| 反思(归因,样本足转定量) | 🟡 描述统计已通,定量模型待数据 |

---

## 3.5 AI / 模型分工(DeepSeek / OpenAI)

> 单一真源:每个 AI 调用点用哪个模型、什么类型、贵不贵。**一句话:DeepSeek/Ollama 管文本和语义节点,OpenAI 只生图;算账、状态推进、缺项校验、重试、发布确认一律优先走规则。**

**命名陷阱**:代码里 `agents/openai_client.py` 的 `OpenAICompatClient` 是"OpenAI **协议**"客户端,**服务的是 DeepSeek**(DeepSeek 用 OpenAI 协议),不是 OpenAI 模型;真·OpenAI 只在 `services/image_gen.py`。

### DeepSeek / Ollama —— 文本节点(高频、便宜、可切换)
`LLM_PROVIDER=deepseek` 时所有 LLM 文本调用走它:

| 调用点 | 类型 | 干什么 |
|---|---|---|
| market_brief / category_diagnosis / category_strategy / competitor_analysis / keyword_suggestion | 一次性报告 | 数据→分析/简报 |
| ProductSelectionAgent | 一次判断 | 从候选挑 + 理由 |
| SourcingReActAgent | ReAct 循环 | 自主选工具找 1688 货源 |
| ListingAgent | 两阶段生成 | 俄语商品卡(标题/关键词/卖点/详情/图 brief) |
| PlannerAgent | ReAct 调度 | 固定工具集内做开放式规划；不替代发布/重试/暂停规则 |
| compare_product_similarity | 一次打分 | 商品同款相似度 0–1 |
| categorize_reason(可选) | 一次分类 | 拒绝理由归类(默认走规则) |

> 模型:默认 `deepseek-chat`;`deepseek-reasoner` 会输出 `<think>` 块,两个 ReAct(sourcing/planner)解析需注意,建议暂用 chat。

### OpenAI —— 只做图像(低频、贵)
`IMAGE_PROVIDER=openai` 时 `image_gen.py` 调 `gpt-image-1`:

| 调用点 | 干什么 | 现状 |
|---|---|---|
| image_gen.generate_for_briefs | 把 listing 的文字图 brief → 真实图片 | 🟢 生图 + `image_host`(R2)托管拿公网 URL + **自动填进 Ozon item**;缺真 key 时回退 mock |

> 流程:ListingAgent(写图 brief)→ image_gen(OpenAI 画图)→ **image_host(传 R2 拿公网 URL)→ 自动接进 Ozon `images[]`**。默认 mock,设了 openai 才真调。**AI 账单大头在这。** 真实产品图建议用 1688 实拍图(也走 image_host re-host),AI 图留给场景图。

### 两者都不碰的(确定性,无 AI)
利润计算 / 评分 / 汇率 / 排序 / 供应商评分 / 学习闭环(记忆/对账/归因/调权)/ 补货决策 —— 全是公式+SQL+启发式,**该花钱算账的地方没让 AI 插手**。

---

## 4. 业务主线 + 数据流

```
①选品 → ②找货源 → ③算利润 → ④俄语listing → ⑤上架Ozon → ⑥履约 → ⑦补货 → ⑧反馈学习
Seerfar   1688      利润公式    LLM生成      (卡凭证)   订单/库存   补货决策   喂回①
```

**每日一条龙**(`daily_pipeline`):`导入 → 评分 → 选品 → 探索 → 反思`

**数据流(文件视角)**:
```
Seerfar 后台 ─(Playwright登录)→ 6 张当日 CSV
   └→ build_selection_data → 选品看板 + 评分
   └→ seerfar_importer → SQLite 主库(27 表)
        └→ agents 编排(orchestrator/planner)
             选品→货源→利润→listing → READY_FOR_REVIEW
        └→ 履约层 → restock_advisor
        └→ 学习回路:decision/feedback → agent_memory → 回喂选品
```

---

## 5. 代码地图

```
backend/
├─ agents/      ~10 业务 Agent(选品/找货源/listing/编排/planner)+ LLM 客户端抽象
│              ├─ ollama_client / openai_client / fallback_client / llm_config
│              │   → provider 可切:ollama(本地) | deepseek | openai。切换纯 env。
│              └─ product_selection / sourcing_react / listing_agent / orchestrator / planner
├─ services/    <!--stat:services-->35<!--/stat--> 个服务:
│              ├─ 固定:seerfar_importer / category_scorer / profit_calculator / exchange_rate / mode_advisor
│              ├─ 学习:memory_service / decision_service / feedback_service / reflection /
│              │        exploration / decision_insights / scorer_calibrator / selection_coverage
│              └─ 外部:ozon_client / ozon_publisher / image_gen / image_host(R2托管) / notifier / keyword_enrichment
├─ tools/       sourcing_tools(8 个 1688 找货源工具)+ tool_registry
├─ db/          27 表(SQLAlchemy models = schema 真源)
├─ routers/     <!--stat:endpoints-->126<!--/stat--> 端点(agents / fulfillment / memory / ozon / ops)
├─ daily_pipeline.py   把上面串成每天一条龙
└─ tests/       <!--stat:test_files-->55<!--/stat--> 文件 / <!--stat:tests-->616<!--/stat--> 测试(本机约 30-40s 全过,conda env pycharm_project)

前端:  4 个 HTML 看板(选品漏斗 / 机会榜 / 候选回放 / 履约)
数据:  6 张 Seerfar CSV → SQLite 主库 + 1.7 万类目树
基建:  Docker / K8s / Prometheus / Celery / Alembic / CI(配置齐全,未上线)
```

---

## 6. 学习闭环现状(项目的心脏)

定义的本体就在这里。盘点 5 个环节(2026-06 全量):

| # | 环节 | 状态 | 说明 |
|---|---|---|---|
| 4 | **scope 修复** | 🟢 已修 | 选品 recall 现在同时拉 global + 候选类目经验(`recall_multi`),类目"前车之鉴"能影响批量选品 |
| 2 | **反馈接 pipeline** | 🟢 已接 | `reflect_from_feedback` 进 `daily_pipeline` → 反馈自动转 candidate/category 记忆,喂回选品 |
| 3 | **归因分解** | 🟢 已建 | reconcile 区分"模型错 / 采购涨价 / 退货升高 / 平台改价",只有残差占比高才调权(防修错地方) |
| - | **幸存者偏差体检** | 🟢 已建 | `selection_coverage`:量化覆盖率/等级偏斜/成败偏斜/探索overlap + ML 就绪度四条腿门闸 |
| - | **未入选观测池** | 🟢 已建 | 选品存 DISCOVERED 池(opt-in)→ 给 ε-greedy 制造 overlap、低分品也能拿反馈 |
| 1 | **ε-greedy 探索** | 🟡 已接 pipeline | 记 propensity/slate;但真实数据不流动时仍是空转 |
| - | **反馈录入** | 🔴 仍人工 | 靠人工 POST,且实践只录 A 级 → 幸存者偏差**根源未除** |

> **本质**:发动机(学习闭环各环)都装好了,但**没加油**——没有真实上架+反馈数据每天流动。

---

## 7. 诚实的状态评估(关键:别被定义骗了)

定义的两个动词**建模 / 评估**,目前都还是"插座装好、电器没装":

| 定义动词 | 现状 | 真实形态应是 |
|---|---|---|
| **建模隐蔽性偏好** | 描述统计(接受 vs 拒绝特征均值对比) | 逻辑回归 / 决策树 / LTR(样本足才训) |
| **反事实评估** | 数据管道(在记 propensity) | IPS / SNIPS / DR 估计器(尚未建) |

**评分校准**算半个"学习"——根据反馈自动调权重,但是**手写启发式**(固定步长±0.03、阈值触发、人工审核),不是端到端学。

**为什么现在不上真 ML(这是对的工程顺序)**:样本太少 + 有偏 → 任何模型都会过拟合且"自信地错"。代码里 `MIN_SAMPLES`/`min_evidence` 门闸就是在等数据。**先把无偏、有 overlap、可归因的数据地基铺实,再上模型。**

---

## 8. 关键限制与风险(学术诚实)

1. **OPE 的 common-support 天花板**:反事实评估只能评"系统曾 surface 过的范围"内的策略;从没被考虑的全新品类 propensity=0,**数学上无法评估**。方法论上限 = 探索覆盖范围 + 样本量。
2. **反馈延迟 + 偏好漂移**:长周期使 credit assignment 难;运营判据随时间漂移 → OPE 方差大。
3. **幸存者偏差根源未除**:只录 A 级是数据采集习惯问题,代码只能测量(体检)+ 榨干已有负信号(reject),**消不掉**——必须靠"录入非 A 级 + 探索持续跑"。
4. **基建超前于业务**:Docker/K8s/监控全套但单人自用未上线;广度压过深度,是"乱"的来源之一。
5. **工程配置和运行态存在漂移**:Web 镜像依赖未跟踪生成资产;静态页写死 localhost;K8s/Postgres 配置已写,但运行时代码仍大量 raw SQLite;`AUTH_ENABLED=true` 也未覆盖所有写接口。
6. **唯一业务硬阻塞**:**Ozon 卖家凭证 + 类目/属性 + 图片公网托管** → 没它就没真实稳定上架/订单/反馈,学习闭环空转。

---

## 9. 脊柱 vs 脚手架(用定义切开"乱")

**🦴 脊柱(定义本体,集中火力)**
```
decision_event(采纳) → decision_insights/reflection(建模偏好)
  → exploration+观测池(造overlap) → feedback+归因(结果)
  → selection_coverage(量偏差) → 回喂选品
```

**🪟 脚手架(为脊柱服务但可延后)**
- 企业基建(Docker/K8s/Prometheus/Celery)
- OpenClaw 操作台(项目自己的路线图也说延后:"方向盘不是发动机")
- 1688 真抓(openclaw 钩子,默认 mock)
- Ozon 上架(是"喂数据的管子",重要但属外部依赖)
- 生图(OpenAI image,接口已备,默认 mock)

---

## 10. 路线图(按优先级)

| 优先级 | 事项 | 为什么 | 卡点 |
|---|---|---|---|
| **P0** | 打通 Ozon 上架 → 真实订单/反馈回流 | 给学习闭环"加油",所有地基瞬间有意义 | Ozon 卖家凭证 |
| **P0** | 反馈录入破幸存者偏差:也录非 A 级 + 探索持续跑 | 偏差根源,不破则 OPE/建模都不可信 | 采集习惯 |
| **P0** | 收敛生产部署硬门槛:Web 生成资产、API_BASE、鉴权覆盖、SQLite/Postgres 统一、图片托管依赖 | 防止"本机可跑,上线即断" | 工程收敛 |
| **P1** | 统一 `DecisionGate`：缺数据/低置信度/异常/重试/等待人工/发布确认 | 这是工作流落地的核心，不依赖 LLM | 无 |
| **P1** | 离线 OPE 评估器：当前 `ope.py` 已有 IPS/SNIPS 脚手架，下一步补 DR/置信区间 | 把定义"反事实评估"四个字坐实成可调函数 | 需要 propensity + reward |
| **P1** | 偏好模型：当前 `preference_model.py` 已有 logistic v1，真实训练等 `decision_event` 样本 | 把定义"建模偏好"坐实 | 等样本量 |
| **P2** | 收敛重叠的学习子系统(reflection/insights/calibrator/coverage)成一条清晰链路 | 降复杂度,治"乱" | 无 |
| **P2** | seerfar_importer 字段解析器测试(数据总入口,零专项测试) | 解析错=下游全脏 | 无 |
| **P3** | OpenClaw 操作台(只读+触发版) | 自然语言运营 | 建议 P0 后 |

---

## 11. 运行 / 环境备忘(避坑)

- **Python 解释器**:`C:\Users\yunchen12\miniconda3\envs\pycharm_project\python.exe`(系统 `py` 是空的 3.14,跑后端/测试一律用这个)。
- **LLM 模型**:本地 Ollama 只 pull 了 `deepseek-r1:14b`,agent 默认 `qwen3.5:latest` → 本地跑需设 `LLM_MODEL=deepseek-r1:14b`;**切 DeepSeek API 只需** `LLM_PROVIDER=deepseek` + `DEEPSEEK_API_KEY`(纯 env,不动 agent)。
- **生图**:默认 mock;设 `IMAGE_PROVIDER=openai` + `OPENAI_API_KEY` → listing 自动生图。
- **⚠️ .env 加载**:后端**只在 startup 时读 .env**(`core.load_env_file`)→ **改完 `.env` 必须重启服务器**才生效。曾因此实际跑在本地 qwen3.5 而非 DeepSeek;验证办法:`SELECT model_name FROM agent_report ORDER BY id DESC LIMIT 1`。
- **测试**:`<conda python> -m pytest backend/tests -q`(<!--stat:tests-->616<!--/stat--> 测试,本机约 30-40s)。
- **git 代理**(Windows):报 `via 127.0.0.1` = 代理端口不对;`git config --global --get http.proxy` 对齐实际监听端口(本机实测活端口 15236)。

---

## 12. 术语表

| 术语 | 含义 |
|---|---|
| **隐蔽性偏好** | 运营没明说、但从 accept/reject 揭示出来的选品判据 |
| **采纳行为** | 运营对候选的 accept/reject/defer,存于 `decision_event` |
| **幸存者偏差** | 只有"被选中/成功/A级"的样本进反馈 → 学到的规律偏 |
| **propensity** | 某候选被当前策略 surface 的概率;OPE 纠偏的关键,事后无法重建 |
| **overlap / common support** | 目标策略会选的项,在日志策略里 propensity>0;OPE 成立的前提 |
| **OPE(off-policy evaluation)** | 用旧策略的日志,反事实估计"换新策略价值会如何" |
| **IPS / SNIPS / DR** | OPE 的几种估计器(逆倾向加权 / 自归一化 / 双稳健) |
| **slate** | 一次"展示给运营/上架"的候选集合,带 `slate_id` |
| **归因分解** | 把利润偏差拆成"模型错/采购涨价/退货/平台改价",决定该不该调模型 |

---

> **维护约定**:本文档是"脊柱级"概览,数字(端点/表/测试数)可能略滞后,权威以代码 + `PROJECT_STRUCTURE.md` 为准。每完成一个 P0/P1 里程碑,回来更新第 6、7、10 节。
