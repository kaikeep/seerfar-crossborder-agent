# -*- coding: utf-8 -*-
"""PlannerAgent 决策大脑测试（记忆层第 3 层）。

策略：
  - 工具层（inspect/recall/write）确定性，直接测真实 DB
  - ReAct 循环用脚本化 fake client 驱动，脱离 Ollama，验证「决策→调工具→写记忆→收尾」闭环
"""
import sqlite3
from pathlib import Path

import pytest

from agents.planner import PlannerAgent, build_planner_registry

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "plan.db"
    conn = sqlite3.connect(p)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    conn.execute(
        "INSERT INTO product_candidate (candidate_id,platform,name_cn,category_id,status) "
        "VALUES ('cand_1','OZON','测试品','77','DISCOVERED')"
    )
    conn.commit()
    conn.close()
    return str(p)


# ── 工具层 ──
def test_inspect_candidate_tool(db):
    reg = build_planner_registry(db)
    r = reg.execute("inspect_candidate", {"candidate_id": "cand_1"})
    assert r["ok"] and r["result"]["found"] is True
    assert r["result"]["status"] == "DISCOVERED"
    assert r["result"]["supplier_count"] == 0


def test_inspect_missing_candidate(db):
    reg = build_planner_registry(db)
    r = reg.execute("inspect_candidate", {"candidate_id": "nope"})
    assert r["ok"] and r["result"]["found"] is False


def test_write_then_recall_memory_tool(db):
    reg = build_planner_registry(db)
    reg.execute("write_memory", {"scope": "candidate:cand_1", "content": "该品利润偏薄"})
    r = reg.execute("recall_memory", {"scope": "candidate:cand_1"})
    assert r["ok"]
    assert any("利润偏薄" in m["content"] for m in r["result"])


def test_registry_has_all_capability_tools(db):
    names = set(build_planner_registry(db).names())
    assert names == {
        "inspect_candidate", "recall_memory", "write_memory",
        "run_sourcing", "run_profit_check", "run_restock_advice", "run_listing",
    }


def test_profit_check_tool_real(db):
    reg = build_planner_registry(db)
    r = reg.execute("run_profit_check", {
        "purchase_price_cny": 30, "sell_price_rub": 1290, "weight_g": 300, "platform": "OZON",
    })
    assert r["ok"] and isinstance(r["result"], dict)
    assert "profit_rate" in r["result"] or "gross_margin_rate" in r["result"]


# ── ReAct 闭环（脚本化 fake client）──
class _ScriptedClient:
    """按预设脚本逐轮返回 ReAct 文本，模拟 LLM 决策。"""
    base_url = "http://fake"
    model = "fake-model"
    timeout = 60

    def __init__(self, script):
        self._script = list(script)
        self._i = 0

    def chat_messages(self, messages, **kw):
        out = self._script[self._i] if self._i < len(self._script) else \
            'Final Answer: {"done": true, "note": "脚本耗尽兜底"}'
        self._i += 1
        return {"content": out, "usage": {}}


def test_planner_full_loop_with_memory(db):
    """决策大脑：先查现状 → 写一条记忆 → 收尾。验证工具真被调、记忆真落库。"""
    script = [
        # 第1步：查候选现状
        'Thought: 先看现状\nAction: inspect_candidate\nAction Input: {"candidate_id": "cand_1"}',
        # 第2步：沉淀一条决策记忆
        'Thought: 记下判断\nAction: write_memory\n'
        'Action Input: {"scope": "candidate:cand_1", "content": "需先找货源再评估", "mem_type": "decision"}',
        # 第3步：收尾
        'Final Answer: {"summary": "已确认候选无货源，建议下一步 run_sourcing", "status": "planned"}',
    ]
    agent = PlannerAgent(db_path=db, client=_ScriptedClient(script))
    result = agent.run_react({"candidate_id": "cand_1", "goal": "推进到可上架"})

    assert result["status"] == "success"
    assert result["final_answer"]["status"] == "planned"
    assert result["steps_taken"] == 3
    # 工具真的写进了记忆库
    from services import memory_service as MEM
    mems = MEM.list_memories(db, scope="candidate:cand_1")
    assert any("先找货源" in m["content"] for m in mems)
    # 步骤轨迹落库（task 前缀 plan_）
    conn = sqlite3.connect(db)
    n = conn.execute(
        "SELECT COUNT(*) FROM sourcing_tool_call WHERE task_id LIKE 'plan_%'"
    ).fetchone()[0]
    conn.close()
    assert n == 3


def test_planner_recovers_from_bad_format(db):
    """LLM 先输出格式错误，planner 应把错误塞回让其自纠，最终仍能收尾。"""
    script = [
        "我觉得应该先看看候选。",  # 无 Action，格式错误
        'Final Answer: {"summary": "纠正后收尾", "status": "ok"}',
    ]
    agent = PlannerAgent(db_path=db, client=_ScriptedClient(script))
    result = agent.run_react({"candidate_id": "cand_1"})
    assert result["status"] == "success"
    assert result["steps_taken"] == 2
