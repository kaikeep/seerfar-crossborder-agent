# -*- coding: utf-8 -*-
"""
工具注册器
ReAct Agent 用它管理可调用的工具集合。
工具用装饰器注册：

    registry = ToolRegistry()

    @registry.register(
        name="search_1688_products",
        description="在 1688 搜索商品",
        parameters={
            "type": "object",
            "properties": {
                "keyword": {"type": "string", "description": "中文关键词"},
                "max_price": {"type": "number", "description": "最高价（元），可选"},
            },
            "required": ["keyword"],
        },
    )
    def search_1688_products(keyword: str, max_price: float = None):
        ...
"""
import json
import time
from typing import Any, Callable, Dict, List, Optional


class ToolRegistry:
    """Agent 工具集合。"""

    def __init__(self):
        self._tools: Dict[str, Dict[str, Any]] = {}

    # ──────────────────────────────────────────────
    # 注册
    # ──────────────────────────────────────────────
    def register(
        self,
        name: str,
        description: str,
        parameters: Dict[str, Any],
    ) -> Callable:
        """装饰器：注册一个工具。"""

        def decorator(func: Callable) -> Callable:
            if name in self._tools:
                raise ValueError(f"工具重名: {name}")
            self._tools[name] = {
                "name": name,
                "description": description,
                "parameters": parameters,
                "func": func,
            }
            return func

        return decorator

    # ──────────────────────────────────────────────
    # 查询
    # ──────────────────────────────────────────────
    def get(self, name: str) -> Optional[Dict[str, Any]]:
        return self._tools.get(name)

    def names(self) -> List[str]:
        return list(self._tools.keys())

    def all(self) -> Dict[str, Dict[str, Any]]:
        return self._tools

    # ──────────────────────────────────────────────
    # 执行
    # ──────────────────────────────────────────────
    def execute(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """执行一个工具调用。返回 {ok, result, error, duration_ms}。"""
        if name not in self._tools:
            return {
                "ok": False,
                "result": None,
                "error": f"未注册的工具: {name}。可用工具: {self.names()}",
                "duration_ms": 0,
            }

        start = time.time()
        try:
            func = self._tools[name]["func"]
            result = func(**(arguments or {}))
            return {
                "ok": True,
                "result": result,
                "error": None,
                "duration_ms": int((time.time() - start) * 1000),
            }
        except TypeError as e:
            return {
                "ok": False,
                "result": None,
                "error": f"参数错误: {e}",
                "duration_ms": int((time.time() - start) * 1000),
            }
        except Exception as e:
            return {
                "ok": False,
                "result": None,
                "error": f"{type(e).__name__}: {e}",
                "duration_ms": int((time.time() - start) * 1000),
            }

    # ──────────────────────────────────────────────
    # 渲染成 prompt 文本（供 LLM 阅读）
    # ──────────────────────────────────────────────
    def render_for_prompt(self) -> str:
        """生成可读的工具说明，嵌入 system prompt。"""
        lines = []
        for name, tool in self._tools.items():
            params = tool["parameters"].get("properties", {})
            required = set(tool["parameters"].get("required", []))

            param_strs = []
            for pname, pinfo in params.items():
                ptype = pinfo.get("type", "any")
                pdesc = pinfo.get("description", "")
                opt = "" if pname in required else "?"
                param_strs.append(f"{pname}{opt}: {ptype}  // {pdesc}")

            params_block = "\n      ".join(param_strs) if param_strs else "无参数"

            lines.append(
                f"- {name}\n"
                f"  说明: {tool['description']}\n"
                f"  参数:\n      {params_block}"
            )
        return "\n\n".join(lines)


# ──────────────────────────────────────────────
# 工具结果统一格式化（截断长内容）
# ──────────────────────────────────────────────
def format_observation(result: Dict[str, Any], max_chars: int = 2000) -> str:
    """把工具执行结果格式化成 Observation 文本，长内容截断。"""
    if not result["ok"]:
        return f"ERROR: {result['error']}"

    payload = result["result"]
    if isinstance(payload, (dict, list)):
        text = json.dumps(payload, ensure_ascii=False, indent=2)
    else:
        text = str(payload)

    if len(text) > max_chars:
        text = text[:max_chars] + f"\n... (已截断，原长 {len(text)} 字符)"
    return text
