# Agent 应用开发终极文档索引

> 版本：2026-06-08
> 目的：把当前项目沉淀为一套完整、可解释、可持续迭代的 Agent 应用开发资产。  
> 读者：未来的你、潜在合作方、面试官、项目维护者、以及任何想理解这套系统为什么这样设计的人。
> 阅读提示：本文是文档索引和方法论入口；当前实现状态请以 [OVERVIEW.md](OVERVIEW.md)、[PROJECT_STRUCTURE.md](PROJECT_STRUCTURE.md)、[PROJECT.md](../PROJECT.md) 为准。2026-06-08 复核显示 616 个 pytest item 已通过，但生产部署仍有 Web 资产、API_BASE、鉴权、数据库、图片托管和 Ozon 凭证边界。当前项目应按“规则工作流 + 决策关口 + LLM 节点工具”理解。

---

## 1. 这套文档解决什么问题

你当前需要的不是一份“功能说明”，而是一套能让项目长期自洽的知识结构。

这套文档回答这些问题：

1. 这个项目到底是什么？
2. 它为什么不是普通爬虫、普通自动化、普通聊天机器人？
3. FastAPI、OpenClaw、LLM、Ozon、Web、Coze/Dify、MCP 分别扮演什么角色？
4. 每个工作流怎么走？
5. 每个 Agent 的输入、输出、工具、失败方式是什么？
6. 每个数据对象的责任边界是什么？
7. UI 应该怎么设计，才能服务业务，而不是只展示功能？
8. OpenClaw 到底怎么接才稳定？
9. Ozon 真实上架为什么必须有 prepare/preview/confirm？
10. 这个项目如何成为你未来从事 Agent 应用开发的作品集和方法论？

---

## 2. 文档地图

| 文档 | 作用 | 什么时候读 |
|---|---|---|
| `AGENT_APP_PLAYBOOK.md` | 项目北极星、总纲、长期路线 | 先读，建立整体判断 |
| `AGENT_WORKFLOW_SPEC.md` | 端到端业务工作流、状态机、任务编排 | 开发流程和接口前读 |
| `AGENT_UI_SPEC.md` | Web 操作台交互、页面、信息架构 | 做前端/产品体验前读 |
| `AGENT_DATA_CONTRACTS.md` | 数据对象、字段责任、事件、审计 | 改数据库/API 前读 |
| `OPENCLAW_EXECUTOR_SPEC.md` | OpenClaw 执行器规范、抓取、回调、失败 | 接 OpenClaw 前读 |
| `OZON_PUBLISHING_SPEC.md` | Ozon 上架准备、预览、确认、风控 | 做真实上架前读 |
| `AGENT_PORTFOLIO_NARRATIVE.md` | 对外叙事、简历、案例、演示脚本 | 准备作品集/面试/合作前读 |

---

## 3. 三种阅读路径

### 3.1 如果你要继续开发项目

推荐顺序：

```text
AGENT_APP_PLAYBOOK.md
AGENT_WORKFLOW_SPEC.md
AGENT_DATA_CONTRACTS.md
OPENCLAW_EXECUTOR_SPEC.md
OZON_PUBLISHING_SPEC.md
AGENT_UI_SPEC.md
```

目的：先保证业务闭环和状态清楚，再做界面。

### 3.2 如果你要学习 Agent 应用开发

推荐顺序：

```text
AGENT_APP_PLAYBOOK.md
AGENT_WORKFLOW_SPEC.md
AGENT_DATA_CONTRACTS.md
AGENT_PORTFOLIO_NARRATIVE.md
```

目的：理解一个真实 Agent 应用为什么要有状态、数据契约和人审。

### 3.3 如果你要对外展示

推荐顺序：

```text
AGENT_PORTFOLIO_NARRATIVE.md
AGENT_APP_PLAYBOOK.md
AGENT_UI_SPEC.md
OZON_PUBLISHING_SPEC.md
```

目的：把项目讲成“真实业务 Agent 系统”，而不是工具堆叠。

---

## 4. 最终定义

这个项目的最终定义是：

**跨境电商运营 Agent OS。**

它的核心能力不是“自动点网页”，也不是“写俄语标题”，而是：

```text
把不稳定的 AI 能力、浏览器自动化能力、平台 API 能力，
嵌入一个可审计、可恢复、可人工确认的业务系统。
```

这就是它作为 Agent 应用开发垫脚石的价值。

---

## 5. 终极架构原则

### 5.1 状态中心原则

所有业务状态必须回到 FastAPI/DB。

```text
OpenClaw 不拥有最终状态
LLM 不拥有最终状态
Coze/Dify 不拥有最终状态
MCP 不拥有最终状态
```

### 5.2 执行器原则

执行器只做执行，不做最终业务裁决。

```text
OpenClaw = 1688 浏览器执行器
Ozon API = 上架执行器
LLM = 推理/生成执行器
通知系统 = 消息执行器
```

### 5.3 人审原则

真实上架、价格、类目、品牌、图片、侵权风险必须允许人工确认。

### 5.4 可回放原则

任何一次 Agent 行为都要能回答：

```text
输入是什么？
调用了什么工具？
看到了什么数据？
输出了什么？
谁确认了？
最终结果如何？
```

### 5.5 渐进自动化原则

不要一开始追求全自动。

推荐路径：

```text
可见 -> 可控 -> 可重试 -> 可半自动 -> 可全自动
```

---

## 6. 当前项目与终极架构的关系

当前项目已经具备：

- FastAPI 主系统雏形。
- 商品候选池。
- 找货源任务表。
- supplier_candidate。
- ListingAgent。
- Ozon publisher。
- OpenClaw gateway。
- 决策记忆。
- 部分 Web 操作台。
- mock/real 双模式测试。

还需要补强：

- 发布前工作台。
- OpenClaw 输出目录导入 API/页面。
- 上架 prepare/preview/confirm 路由。
- 更清晰的 UI 信息架构。
- Celery beat 定时任务。
- 生产安全配置。
- 状态机与页面强绑定。

---

## 7. 下一步开发优先级

### P0：让真实上架变安全

1. 暴露 `publish-prepare`。
2. 暴露 `publish-preview`。
3. real 模式强制 preview ready 后才能 publish。
4. 页面展示缺失字段。

### P1：让 OpenClaw 真正成为执行器

1. 支持输出目录导入。
2. 支持 worker 轮询。
3. 记录截图/HTML 摘要。
4. 失败原因结构化。

### P2：让 UI 变成运营台

1. 候选状态流。
2. 供应商对比。
3. 上架准备。
4. 发布历史。
5. 人工决策记录。

### P3：让项目成为作品集

1. 录制端到端演示。
2. 写项目故事。
3. 准备架构图。
4. 准备“为什么不用纯 Dify/Coze”的回答。

---

## 8. 维护方式

每次改系统时，同步问：

```text
是否改变了状态机？
是否改变了数据契约？
是否改变了 OpenClaw 输入输出？
是否改变了 Ozon 发布前置条件？
是否改变了 UI 交互？
是否影响作品集叙事？
```

如果答案是“是”，对应文档也要更新。

这套文档不是一次性材料，而是你未来 Agent 应用开发能力的沉淀。
