# -*- coding: utf-8 -*-
"""
ReAct Agent 基类

与 BaseAgent 不同：
  BaseAgent       — 固定流程：构造 prompt → 一次 LLM 调用 → 返回结果
  ReActBaseAgent  — 动态流程：LLM 决定调哪个工具 → 执行 → 把结果塞回 → 循环

执行格式（基于文本，兼容性最强）：

    Thought: 当前应该做什么
    Action: tool_name
    Action Input: {"param": "value"}

    （系统执行后追加）
    Observation: 工具返回结果

    Thought: ...
    Action: ...
    Action Input: ...
    Observation: ...

    ...直到：

    Final Answer: {"key": "value"}
"""
import json
import re
import sqlite3
import time
import uuid
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from .ollama_client import OllamaClient, get_client
from tools.tool_registry import ToolRegistry, format_observation


# ──────────────────────────────────────────────
# ReAct 通用 system prompt 模板
# ──────────────────────────────────────────────
REACT_SYSTEM_TEMPLATE = """{role}

【可用工具】
{tools}

【执行规则】
1. 你必须严格按以下格式输出每一步（除非到达终点）：

Thought: <你的推理，简洁明确>
Action: <从可用工具中选一个名字，必须完全匹配>
Action Input: <严格 JSON 对象，包含工具所需的参数>

2. 系统会自动追加：
Observation: <工具执行结果>

3. 看到 Observation 后，继续 Thought → Action → Action Input。

4. 当所有工具调用已完成、可以给出最终结论时，必须严格按以下格式输出（这是唯一的结束方式）：

Final Answer: {{"key": "value", ...}}

⚠️ 关键提醒：
- "Final Answer" 不是一个工具，不要写 "Action: Final Answer"
- 直接以 "Final Answer:" 开头，紧跟合法 JSON
- 也不要只输出一段裸 JSON 而不带 "Final Answer:" 前缀

✅ 正确：
Final Answer: {{"task_id": "xxx", "decision": "..."}}

❌ 错误：
Action: Final Answer
Action Input: {{...}}

❌ 错误：
{{...}}  ← 没有 "Final Answer:" 前缀

5. 硬性约束：
- Action 必须是可用工具列表中的精确名字，不要发明工具
- Action Input 必须是合法 JSON，不要加 markdown 代码块
- 每一轮只能调用一个工具
- 不要编造 Observation，等系统真正返回
- 最多 {max_steps} 步内必须给出 Final Answer
- 不要输出 markdown 标题、代码块包裹、解释性废话

【目标任务】
{user_goal}
"""


class ReActBaseAgent(ABC):
    """所有 ReAct Agent 的基类。"""

    REPORT_TYPE = "react_base"           # 子类覆盖
    DEFAULT_MODEL = "qwen3.5:latest"     # 仅 provider=ollama 生效；远程 provider 用其配置模型
    TEMPERATURE = 0.2                    # ReAct 需要稳定的格式输出，温度偏低
    MAX_STEPS = 10                       # 最大循环步数
    MAX_OBSERVATION_CHARS = 2000         # 单次 Observation 截断长度

    def __init__(
        self,
        db_path: str,
        registry: ToolRegistry,
        client: Optional[OllamaClient] = None,
        model: Optional[str] = None,
    ):
        self.db_path = db_path
        self.registry = registry
        self.client = client or get_client(model or self.DEFAULT_MODEL)

    # ──────────────────────────────────────────────
    # 子类必须实现
    # ──────────────────────────────────────────────
    @abstractmethod
    def build_role_prompt(self) -> str:
        """Agent 角色定义（专家身份 + 任务背景）。"""

    @abstractmethod
    def build_user_goal(self, context: Dict[str, Any]) -> str:
        """根据 context 构造用户目标描述。"""

    @abstractmethod
    def build_task_id(self, context: Dict[str, Any]) -> str:
        """生成本次任务的唯一 ID。"""

    # 子类可覆盖：任务开始时写入主表（如 sourcing_task）
    def on_task_start(self, task_id: str, context: Dict[str, Any]):
        pass

    # 子类可覆盖：任务结束时更新主表
    def on_task_end(
        self,
        task_id: str,
        status: str,
        final_output: Optional[Dict[str, Any]],
        total_steps: int,
        error: Optional[str] = None,
    ):
        pass

    # ──────────────────────────────────────────────
    # 主流程
    # ──────────────────────────────────────────────
    def run_react(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """执行 ReAct 循环。"""
        task_id = self.build_task_id(context)
        user_goal = self.build_user_goal(context)
        role = self.build_role_prompt()

        # 在 user_goal 末尾插入 task_id，让 LLM 在调用 save_sourcing_result 时能用上
        user_goal_with_taskid = f"{user_goal}\n\n【任务 ID（保存结果时使用）】\n{task_id}"

        system_prompt = REACT_SYSTEM_TEMPLATE.format(
            role=role,
            tools=self.registry.render_for_prompt(),
            max_steps=self.MAX_STEPS,
            user_goal=user_goal_with_taskid,
        )

        # 任务开始
        self.on_task_start(task_id, context)

        messages: List[Dict[str, str]] = [
            {"role": "system", "content": system_prompt},
        ]
        # 第一次：让模型自己读 system 后开始（assistant 主动发起 Thought）
        messages.append({"role": "user", "content": "请开始。直接输出 Thought / Action / Action Input。"})

        final_answer: Optional[Dict[str, Any]] = None
        last_error: Optional[str] = None
        steps_taken = 0
        history_for_response: List[Dict[str, Any]] = []

        for step_index in range(1, self.MAX_STEPS + 1):
            steps_taken = step_index
            try:
                llm_resp = self._chat_with_messages(messages)
            except Exception as e:
                last_error = f"LLM 调用失败: {e}"
                break

            content = llm_resp["content"].strip()

            # 1) 先尝试提取 Final Answer（兼容 3 种格式）
            final_attempt = self._extract_final_answer(content)
            if final_attempt is not None:
                final_answer = final_attempt
                self._save_step(
                    task_id, step_index,
                    thought=self._extract_thought(content),
                    action_name="<final_answer>",
                    action_input=None,
                    observation=json.dumps(final_answer, ensure_ascii=False),
                    status="success",
                    duration_ms=0,
                )
                history_for_response.append({
                    "step": step_index,
                    "type": "final",
                    "content": content,
                    "parsed": final_answer,
                })
                break

            # 2) 不是 Final Answer，尝试解析 Action
            action_name, action_input, parse_err = self._parse_action(content)
            if parse_err:
                # 格式错误，把错误塞回让模型自纠
                obs = f"FORMAT_ERROR: {parse_err}\n请严格按 'Action: xxx' 和 'Action Input: {{...}}' 格式输出。"
                self._save_step(
                    task_id, step_index,
                    thought=self._extract_thought(content),
                    action_name=action_name or "<parse_failed>",
                    action_input=None,
                    observation=obs,
                    status="parsing_error",
                    duration_ms=0,
                    error_message=parse_err,
                )
                messages.append({"role": "assistant", "content": content})
                messages.append({"role": "user", "content": f"Observation: {obs}"})
                history_for_response.append({
                    "step": step_index, "type": "parse_error",
                    "content": content, "error": parse_err,
                })
                continue

            # 执行工具
            exec_result = self.registry.execute(action_name, action_input)
            observation_text = format_observation(exec_result, self.MAX_OBSERVATION_CHARS)

            # 记录
            self._save_step(
                task_id, step_index,
                thought=self._extract_thought(content),
                action_name=action_name,
                action_input=json.dumps(action_input, ensure_ascii=False, default=str),
                observation=observation_text,
                status="success" if exec_result["ok"] else "failed",
                duration_ms=exec_result["duration_ms"],
                error_message=exec_result.get("error"),
            )
            history_for_response.append({
                "step": step_index,
                "type": "tool_call",
                "thought": self._extract_thought(content),
                "action": action_name,
                "input": action_input,
                "observation_preview": observation_text[:500],
                "ok": exec_result["ok"],
            })

            # 把 LLM 输出 + Observation 塞回
            messages.append({"role": "assistant", "content": content})
            messages.append({"role": "user", "content": f"Observation: {observation_text}"})

        # 终止状态判定
        if final_answer is not None:
            status = "success"
        elif last_error:
            status = "failed"
        elif steps_taken >= self.MAX_STEPS:
            status = "max_steps_exceeded"
            last_error = f"超过最大步数 {self.MAX_STEPS}，未给出 Final Answer"
        else:
            status = "failed"
            last_error = last_error or "未知终止原因"
        self.on_task_end(task_id, status, final_answer, steps_taken, last_error)

        return {
            "task_id": task_id,
            "status": status,
            "final_answer": final_answer,
            "steps_taken": steps_taken,
            "history": history_for_response,
            "error": last_error,
            "model": self.client.model,
        }

    # ──────────────────────────────────────────────
    # 内部：调用 LLM（传完整 messages）
    # ──────────────────────────────────────────────
    def _chat_with_messages(
        self,
        messages: List[Dict[str, str]],
        max_retries: int = 3,
    ) -> Dict[str, Any]:
        """统一走 LLM 客户端接口 (provider 无关 + 限流)。
        provider/base_url/超时/重试/限流都由 client 负责, ReAct 不再自己拼 HTTP。
        agent_key 用 REPORT_TYPE 做限流分桶 (如 sourcing)。
        """
        return self.client.chat_messages(
            messages,
            temperature=self.TEMPERATURE,
            num_ctx=16384,
            max_retries=max_retries,
            agent_key=self.REPORT_TYPE,
        )

    # ──────────────────────────────────────────────
    # 内部：解析 LLM 输出
    # ──────────────────────────────────────────────
    @staticmethod
    def _extract_thought(content: str) -> str:
        """从 LLM 输出里抽取 Thought 部分。"""
        m = re.search(r"Thought:\s*(.+?)(?=\n(?:Action|Final|$))", content, re.S | re.I)
        return (m.group(1).strip() if m else content[:300]).strip()

    @staticmethod
    def _parse_action(content: str) -> Tuple[Optional[str], Optional[Dict], Optional[str]]:
        """从 LLM 输出抽取 Action 名 + Action Input JSON。

        返回 (action_name, action_input_dict, error_message)
        """
        # 提取 Action 名
        m_action = re.search(r"Action:\s*([a-zA-Z_][a-zA-Z0-9_]*)", content)
        if not m_action:
            return None, None, "未找到 'Action: <tool_name>'"
        action_name = m_action.group(1).strip()

        # 提取 Action Input
        m_input = re.search(r"Action Input:\s*(\{[\s\S]*?\})\s*(?:\n\s*\n|\Z)", content)
        if not m_input:
            # 兜底：匹配第一个完整的 JSON 对象
            m_input = re.search(r"Action Input:\s*(\{[\s\S]*\})", content)
        if not m_input:
            return action_name, None, "未找到 'Action Input: {...}'"

        raw = m_input.group(1).strip()
        # 去掉可能的 markdown 包裹
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*\n?", "", raw)
            raw = re.sub(r"\n?```\s*$", "", raw)

        try:
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                return action_name, None, f"Action Input 必须是 JSON 对象，收到 {type(parsed).__name__}"
            return action_name, parsed, None
        except json.JSONDecodeError as e:
            return action_name, None, f"Action Input JSON 解析失败: {e}"

    @staticmethod
    def _extract_final_answer(content: str) -> Optional[Dict[str, Any]]:
        """从 LLM 输出里抽取 Final Answer JSON。
        兼容 3 种格式：
          1. Final Answer: {...}                        ← 标准格式
          2. Action: Final Answer\nAction Input: {...}   ← LLM 容易误用
          3. 纯 JSON（无任何前缀，但 JSON 在内容末尾）   ← LLM 直接输出结果
        """

        def _try(raw: str) -> Optional[Dict[str, Any]]:
            raw = raw.strip()
            if raw.startswith("```"):
                raw = re.sub(r"^```(?:json)?\s*\n?", "", raw)
                raw = re.sub(r"\n?```\s*$", "", raw).strip()
            # 整体解析
            try:
                obj = json.loads(raw)
                return obj if isinstance(obj, dict) else None
            except json.JSONDecodeError:
                pass
            # 找第一个完整 {...}
            m_obj = re.search(r"\{[\s\S]*\}", raw)
            if m_obj:
                try:
                    obj = json.loads(m_obj.group(0))
                    return obj if isinstance(obj, dict) else None
                except json.JSONDecodeError:
                    return None
            return None

        # 模式 1: Final Answer: {...}
        m = re.search(r"Final\s+Answer\s*:\s*([\s\S]+)$", content, re.I)
        if m:
            parsed = _try(m.group(1))
            if parsed is not None:
                return parsed

        # 模式 2: Action: Final Answer ... Action Input: {...}
        m = re.search(
            r"Action\s*:\s*Final\s+Answer[\s\S]*?Action\s+Input\s*:\s*([\s\S]+?)(?:\Z|\n\s*\n)",
            content, re.I,
        )
        if m:
            parsed = _try(m.group(1))
            if parsed is not None:
                return parsed

        # 模式 3: 内容里既无 Action:（不是工具调用）也无明确 Final Answer 前缀
        #         但有完整 JSON 对象 → 视为隐式 Final Answer
        has_action_call = re.search(r"^\s*Action\s*:\s*[a-zA-Z_]", content, re.M)
        if not has_action_call:
            # 找最后一个 { 起到内容末尾
            last_brace = content.rfind("{")
            if last_brace >= 0:
                parsed = _try(content[last_brace:])
                if parsed is not None and len(parsed) >= 2:  # 至少 2 个键，避免误判碎片
                    return parsed

        return None

    # ──────────────────────────────────────────────
    # 内部：每一步入库
    # ──────────────────────────────────────────────
    def _save_step(
        self,
        task_id: str,
        step_index: int,
        thought: str,
        action_name: str,
        action_input: Optional[str],
        observation: str,
        status: str,
        duration_ms: int,
        error_message: Optional[str] = None,
    ):
        try:
            conn = sqlite3.connect(self.db_path)
            conn.execute(
                """
                INSERT INTO sourcing_tool_call
                  (task_id, step_index, thought, action_name, action_input,
                   observation, status, duration_ms, error_message, created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    task_id, step_index, thought, action_name, action_input,
                    observation[: self.MAX_OBSERVATION_CHARS],
                    status, duration_ms, error_message,
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            conn.commit()
            conn.close()
        except Exception as e:
            print(f"[ReActAgent] _save_step failed: {e}")
