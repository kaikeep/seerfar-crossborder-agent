# -*- coding: utf-8 -*-
"""
Agent 基类
负责：prompt 组装 → LLM 调用 → JSON 解析 → 入库 agent_report
"""
import json
import sqlite3
from abc import ABC, abstractmethod
from typing import Dict, Any, Optional
from datetime import datetime

from .ollama_client import OllamaClient, get_client


class BaseAgent(ABC):
    """所有具体 Agent 必须继承本类。"""

    # 子类覆盖：report_type 用于 DB 分类
    REPORT_TYPE = "base"
    # 仅在 provider=ollama 时生效的默认模型；远程 provider(deepseek/openai)用其配置模型，
    # 此值被 get_client 忽略（见 ollama_client.get_client 的模型解析）。
    DEFAULT_MODEL = "qwen3.5:latest"
    # 子类可覆盖：生成温度（0=保守，0.7=创造）
    TEMPERATURE = 0.3
    # 子类可覆盖：开启长期记忆（recall 注入 prompt + run 后 reflect 写回）
    # 默认 False，保证现有 9 个 agent 行为完全不变
    USE_MEMORY = False
    MEMORY_RECALL_K = 5

    def __init__(
        self,
        db_path: str,
        client: Optional[OllamaClient] = None,
        model: Optional[str] = None,
    ):
        self.db_path = db_path
        self.client = client or get_client(model or self.DEFAULT_MODEL)
        # 当前请求 context，run() 调用前自动赋值，供 build_system_prompt 取 platform
        self._current_ctx: Dict[str, Any] = {}

    # 子类可用：取当前请求的平台代码（OZON / WB），不会破坏 build_system_prompt 签名
    def current_platform(self) -> str:
        return (self._current_ctx.get("platform") or "OZON").upper()

    def current_platform_profile(self):
        """返回 PlatformProfile（含 prompt_traits / listing_rules）。"""
        try:
            from services.platform_config import get_profile
        except ImportError:
            from ..services.platform_config import get_profile  # 包内 fallback
        return get_profile(self.current_platform())

    # ──────────────────────────────────────────────
    # 子类必须实现
    # ──────────────────────────────────────────────
    @abstractmethod
    def build_system_prompt(self) -> str:
        """系统 prompt（角色 + 硬性规则）。"""

    @abstractmethod
    def build_user_prompt(self, context: Dict[str, Any]) -> str:
        """用户 prompt（数据 + 输出 schema）。"""

    # ──────────────────────────────────────────────
    # 主流程
    # ──────────────────────────────────────────────
    def run(
        self,
        context: Dict[str, Any],
        save_to_db: bool = True,
    ) -> Dict[str, Any]:
        """组装 prompt → 调用 LLM → 解析 → 入库。"""
        # 暂存 context，供 build_system_prompt() 通过 self.current_platform() 获取
        self._current_ctx = context or {}
        system = self.build_system_prompt()
        user = self.build_user_prompt(context)

        # 长期记忆（opt-in）：把相关历史记忆追加到 user prompt 末尾
        if self.USE_MEMORY:
            recall_block = self._recall_block(context)
            if recall_block:
                user = f"{user}\n\n{recall_block}"

        # 子类可覆盖 NUM_CTX / MAX_TOKENS / FORCE_JSON_MODE 调整 LLM 行为
        extra_opts: Dict[str, Any] = {}
        if hasattr(self, "NUM_CTX") and self.NUM_CTX:
            extra_opts["num_ctx"] = self.NUM_CTX
        if hasattr(self, "MAX_TOKENS") and self.MAX_TOKENS:
            extra_opts["max_tokens"] = self.MAX_TOKENS

        # FORCE_JSON_MODE 默认 True（使用 Ollama format=json 强约束）
        # 当输出特别长（如 ListingAgent 5 张图+长描述），
        # JSON mode 容易让 LLM 提前 EOS 输出残缺 JSON
        # → 子类可设 FORCE_JSON_MODE = False 让模型自由输出，再用正则提 JSON
        force_json = getattr(self, "FORCE_JSON_MODE", True)

        try:
            if force_json:
                result = self.client.chat_json(
                    prompt=user,
                    system=system,
                    temperature=self.TEMPERATURE,
                    **extra_opts,
                )
            else:
                # 不开 JSON mode，直接拿文本后正则提取 JSON
                raw_result = self.client.chat(
                    prompt=user,
                    system=system,
                    json_mode=False,
                    temperature=self.TEMPERATURE,
                    **extra_opts,
                )
                content = raw_result["content"].strip()
                # 去 markdown 包裹
                import re as _re
                if content.startswith("```"):
                    content = _re.sub(r"^```(?:json)?\s*\n?", "", content)
                    content = _re.sub(r"\n?```\s*$", "", content).strip()
                # 走 ollama_client 的 robust 解析器（含修复 + 截断兜底）
                from .ollama_client import _parse_json_robust
                parsed = _parse_json_robust(content)
                if parsed is None:
                    raise RuntimeError(
                        f"模型输出无法提取 JSON（修复后仍失败）。前 500 字符: {content[:500]}"
                    )
                result = {
                    "data": parsed,
                    "usage": raw_result["usage"],
                    "raw_content": content,
                }
            output = result["data"]
            usage = result["usage"]
            raw = result["raw_content"]
            status = "success"
            error = None
        except Exception as e:
            output = None
            usage = {}
            raw = ""
            status = "failed"
            error = str(e)

        if save_to_db:
            self._save_report(context, output, raw, usage, status, error)

        # 长期记忆（opt-in）：成功时把本次结论 reflect 回记忆库
        if self.USE_MEMORY and status == "success" and output is not None:
            try:
                self._reflect(context, output)
            except Exception as e:  # 记忆失败不应影响主流程
                print(f"[Agent] reflect failed: {e}")

        return {
            "status": status,
            "data": output,
            "usage": usage,
            "error": error,
            "model": self.client.model,
        }

    # ──────────────────────────────────────────────
    # 长期记忆钩子（USE_MEMORY=True 时生效；子类可覆盖定制 scope/内容）
    # ──────────────────────────────────────────────
    def _memory_scope(self, context: Dict[str, Any]) -> Optional[str]:
        """本次任务关联的记忆 scope。默认按 candidate > category 推导。"""
        if context.get("candidate_id"):
            return f"candidate:{context['candidate_id']}"
        if context.get("category_id"):
            return f"category:{context['category_id']}"
        return None

    def _recall_block(self, context: Dict[str, Any]) -> str:
        """recall 相关记忆并渲染成 prompt 文本块。"""
        scope = self._memory_scope(context)
        if not scope:
            return ""
        try:
            from services.memory_service import recall_as_prompt
        except ImportError:
            from ..services.memory_service import recall_as_prompt
        return recall_as_prompt(self.db_path, scope, k=self.MEMORY_RECALL_K)

    def _reflect(self, context: Dict[str, Any], output: Dict[str, Any]) -> None:
        """把本次结论写回记忆库。默认取 output 的 conclusion/decision/title 当一条 decision 记忆。"""
        scope = self._memory_scope(context)
        if not scope or not isinstance(output, dict):
            return
        content = (
            output.get("conclusion") or output.get("decision")
            or output.get("summary") or output.get("title")
        )
        if not content:
            return
        try:
            from services.memory_service import write_memory
        except ImportError:
            from ..services.memory_service import write_memory
        write_memory(
            self.db_path, scope=scope, content=str(content)[:500],
            mem_type="decision", importance=0.6, source_run=self.REPORT_TYPE,
        )

    # ──────────────────────────────────────────────
    # 入库
    # ──────────────────────────────────────────────
    def _save_report(self, context, output, raw, usage, status, error):
        try:
            conn = sqlite3.connect(self.db_path)
            title = ""
            content = ""
            if isinstance(output, dict):
                title = output.get("title", "") or output.get("conclusion", "")[:80]
                content = output.get("conclusion", "") or json.dumps(output, ensure_ascii=False)[:1000]

            conn.execute(
                """
                INSERT INTO agent_report
                  (report_type, platform, snapshot_date, category_id, title, content,
                   input_json, output_json, model_name, token_usage, status, error_message, created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    self.REPORT_TYPE,
                    context.get("platform"),
                    context.get("snapshot_date"),
                    context.get("category_id"),
                    title,
                    content,
                    json.dumps(context, ensure_ascii=False, default=str),
                    json.dumps(output, ensure_ascii=False, default=str) if output is not None else None,
                    self.client.model,
                    usage.get("completion_tokens", 0),
                    status,
                    error,
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            conn.commit()
            conn.close()
        except Exception as e:
            print(f"[Agent] save_report failed: {e}")

    # ──────────────────────────────────────────────
    # 缓存读取（避免重复调 LLM）
    # ──────────────────────────────────────────────
    def get_cached_report(
        self,
        platform: str,
        category_id: str,
        snapshot_date: Optional[str] = None,
        max_age_hours: int = 24,
    ) -> Optional[Dict[str, Any]]:
        """查最近一份成功的报告，没有就返回 None。"""
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            sql = (
                "SELECT * FROM agent_report "
                "WHERE report_type=? AND platform=? AND category_id=? AND status='success' "
            )
            params = [self.REPORT_TYPE, platform, category_id]
            if snapshot_date:
                sql += "AND snapshot_date=? "
                params.append(snapshot_date)
            # max_age_hours：只认时间窗内的缓存，过期当未命中
            # （否则不传 snapshot_date 时会长期返回几周前的旧分析）
            if max_age_hours and max_age_hours > 0:
                sql += "AND created_at >= datetime('now', ?) "
                params.append(f"-{int(max_age_hours)} hours")
            sql += "ORDER BY id DESC LIMIT 1"
            row = conn.execute(sql, params).fetchone()
            conn.close()
            if not row:
                return None
            return {
                "status": "success",
                "data": json.loads(row["output_json"]) if row["output_json"] else None,
                "model": row["model_name"],
                "cached": True,
                "created_at": row["created_at"],
            }
        except Exception as e:
            print(f"[Agent] get_cached_report failed: {e}")
            return None
