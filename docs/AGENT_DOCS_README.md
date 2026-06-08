# Agent 文档套件 README

这组文档是当前项目的长期架构资产，用来支撑你未来从事 Agent 应用开发。

> 2026-06-08 复核：这组 Agent 文档偏架构/方法论，当前实现状态请先看 `OVERVIEW.md`、`PROJECT_STRUCTURE.md`、`PROJECT.md` 和 `TESTING.md`。当前全量 616 个 pytest item 已通过，但生产上线前仍需收敛 Web 生成资产、API_BASE、写接口鉴权、SQLite/Postgres 统一、图片托管依赖和 Ozon 真实凭证。最新口径是：业务工作流和规则关口优先，LLM 只作为节点工具。

建议先读：

1. `AGENT_APP_ULTIMATE_INDEX.md`
2. `AGENT_APP_PLAYBOOK.md`
3. `AGENT_WORKFLOW_SPEC.md`

如果要继续开发：

```text
AGENT_WORKFLOW_SPEC.md
AGENT_DATA_CONTRACTS.md
OPENCLAW_EXECUTOR_SPEC.md
OZON_PUBLISHING_SPEC.md
AGENT_UI_SPEC.md
```

如果要准备作品集：

```text
AGENT_PORTFOLIO_NARRATIVE.md
AGENT_APP_PLAYBOOK.md
AGENT_UI_SPEC.md
```

核心观点：

```text
FastAPI 是状态中心。
OpenClaw 是浏览器执行器。
LLM Agent 是推理和生成层。
Web UI 是主操作台。
Ozon API 是发布执行器。
Coze/Dify 是可选对话入口。
MCP 是后期工具适配层。
```

这套文档的目标不是证明系统“很 AI”，而是证明系统能把 AI 放进真实业务流程里，并且可控、可追踪、可恢复、可人工确认。
