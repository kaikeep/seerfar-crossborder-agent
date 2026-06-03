# -*- coding: utf-8 -*-
"""
Ollama HTTP 客户端封装
支持：
  - 强制 JSON 输出（format=json）
  - 模型动态切换（首次切换会有 5-20s 加载延迟）
  - 超时控制
  - 优雅降级（Ollama 未启动时返回明确错误）
"""
import json
import os
import re
import requests
from typing import Optional, Dict, Any, List

from .llm_config import DEFAULT_MODEL, DEFAULT_TIMEOUT, _OLLAMA_FALLBACK

# base url 改为 env 驱动 (OLLAMA_URL / LLM_BASE_URL), 默认强制 IPv4 避免 Windows ::1 解析问题。
# 容器里 docker-compose 设 OLLAMA_URL=http://ollama:11434, 不再硬编码 127.0.0.1。
OLLAMA_BASE = os.environ.get("LLM_BASE_URL") or os.environ.get("OLLAMA_URL", _OLLAMA_FALLBACK)
OLLAMA_BASE = OLLAMA_BASE.rstrip("/")

DEFAULT_CTX = 8192      # 上下文窗口


def _acquire_rate_token(agent_key: Optional[str]) -> None:
    """若配置了限流且传了 agent_key, 取一个令牌 (阻塞等待)。"""
    if not agent_key:
        return
    from .llm_config import load_config
    from .rate_limiter import get_registry
    cfg = load_config()
    if cfg.rate_capacity <= 0:
        return
    reg = get_registry(cfg.rate_capacity, cfg.rate_refill)
    if not reg.acquire(agent_key, block=True, timeout=cfg.timeout):
        raise RuntimeError(f"LLM 限流超时 (agent={agent_key}, 等待 > {cfg.timeout}s)")


class OllamaClient:
    """Ollama 本地大模型 HTTP 客户端。"""

    def __init__(
        self,
        base_url: str = OLLAMA_BASE,
        model: str = DEFAULT_MODEL,
        timeout: int = DEFAULT_TIMEOUT,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    # ──────────────────────────────────────────────
    # 健康检查与模型列表
    # ──────────────────────────────────────────────
    def health(self) -> bool:
        try:
            r = requests.get(f"{self.base_url}/api/tags", timeout=3)
            return r.status_code == 200
        except Exception:
            return False

    def list_models(self) -> List[str]:
        try:
            r = requests.get(f"{self.base_url}/api/tags", timeout=5)
            r.raise_for_status()
            return [m.get("name", "") for m in r.json().get("models", [])]
        except Exception:
            return []

    # ──────────────────────────────────────────────
    # Chat
    # ──────────────────────────────────────────────
    def chat(
        self,
        prompt: str,
        system: Optional[str] = None,
        json_mode: bool = False,
        model: Optional[str] = None,
        temperature: float = 0.3,
        num_ctx: int = DEFAULT_CTX,
        max_tokens: Optional[int] = None,
        max_retries: int = 3,
    ) -> Dict[str, Any]:
        """调用 /api/chat，返回 {content, usage, raw}。
        对 502/503/504/Timeout 自动重试。
        间隔 5s → 15s → 30s（适应 qwen3.5 冷启动加载约 60-90s 的场景）。
        """
        import time as _time
        # 自适应退避：模型冷启动加载需要 60-90s
        BACKOFF_SECONDS = [5, 15, 30]
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        options = {
            "temperature": temperature,
            "num_ctx": num_ctx,
        }
        if max_tokens:
            options["num_predict"] = max_tokens

        payload = {
            "model": model or self.model,
            "messages": messages,
            "stream": False,
            "options": options,
            # 关闭 reasoning 模型（qwen3.x）的 thinking 输出
            # 否则 format=json 模式下 content 会为空，推理内容跑到 message.thinking
            "think": False,
        }
        if json_mode:
            payload["format"] = "json"

        url = f"{self.base_url}/api/chat"
        last_err: Optional[Exception] = None

        for attempt in range(max_retries + 1):
            try:
                r = requests.post(url, json=payload, timeout=self.timeout)

                # 502/503/504 → 暂时性，退避后重试
                if r.status_code in (502, 503, 504):
                    last_err = RuntimeError(f"Ollama {r.status_code} 暂时不可用（attempt {attempt+1}）")
                    if attempt < max_retries:
                        _time.sleep(BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS)-1)])
                        continue
                    raise last_err

                r.raise_for_status()
                data = r.json()
                msg = data.get("message", {}) or {}
                content = msg.get("content", "") or ""
                # 兜底：reasoning 模型即使关了 think 也可能有些内容在 thinking 字段
                if not content.strip() and msg.get("thinking"):
                    print(f"[OllamaClient] content 为空，从 thinking 字段兜底（len={len(msg['thinking'])}）")
                    content = msg["thinking"]
                usage = {
                    "prompt_tokens": data.get("prompt_eval_count", 0),
                    "completion_tokens": data.get("eval_count", 0),
                    "total_duration_ms": data.get("total_duration", 0) // 1_000_000,
                    "load_duration_ms": data.get("load_duration", 0) // 1_000_000,
                }
                return {"content": content, "usage": usage, "raw": data}

            except requests.exceptions.Timeout as e:
                last_err = e
                if attempt < max_retries:
                    _time.sleep(2 ** attempt)
                    continue
                raise RuntimeError(
                    f"Ollama 调用超时（>{self.timeout}s × {max_retries+1} 次重试）。"
                    f"可能模型还在加载或显存不足。"
                )
            except requests.exceptions.ConnectionError:
                raise RuntimeError(
                    f"无法连接 Ollama。请检查 {self.base_url} 是否启动："
                    f"在终端运行 `ollama serve`，并确认模型已 pull："
                    f"`ollama pull {model or self.model}`"
                )
            except requests.exceptions.HTTPError as e:
                # 已 raise_for_status 之外的情况
                raise RuntimeError(f"Ollama HTTP 错误: {e}")
            except Exception as e:
                if isinstance(last_err, Exception) and attempt >= max_retries:
                    raise RuntimeError(f"Ollama 调用失败（已重试 {max_retries} 次）: {e}")
                raise RuntimeError(f"Ollama 调用失败: {type(e).__name__}: {e}")

        # 不应到达这里
        raise last_err or RuntimeError("Ollama 调用失败（未知原因）")

    def chat_messages(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.2,
        num_ctx: int = 16384,
        max_retries: int = 3,
        agent_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """传完整对话历史 (ReAct 用)。返回 {content, usage}。
        agent_key 非空时先过限流器 (token bucket)。
        """
        import time as _time
        _acquire_rate_token(agent_key)
        BACKOFF_SECONDS = [5, 15, 30]
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": temperature, "num_ctx": num_ctx},
            "think": False,
        }
        url = f"{self.base_url}/api/chat"
        last_err: Optional[Exception] = None
        for attempt in range(max_retries + 1):
            try:
                r = requests.post(url, json=payload, timeout=self.timeout)
                if r.status_code in (502, 503, 504):
                    last_err = RuntimeError(f"Ollama {r.status_code} 暂时不可用")
                    if attempt < max_retries:
                        _time.sleep(BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)])
                        continue
                    r.raise_for_status()
                r.raise_for_status()
                data = r.json()
                msg = data.get("message", {}) or {}
                content = msg.get("content", "") or ""
                if not content.strip() and msg.get("thinking"):
                    content = msg["thinking"]
                return {
                    "content": content,
                    "usage": {
                        "prompt_tokens": data.get("prompt_eval_count", 0),
                        "completion_tokens": data.get("eval_count", 0),
                    },
                }
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
                last_err = e
                if attempt < max_retries:
                    _time.sleep(BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)])
                    continue
                raise
        raise last_err or RuntimeError("Ollama chat_messages 失败")

    def chat_json(
        self,
        prompt: str,
        system: Optional[str] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """强制 JSON 输出 + 自动解析，返回 {data, usage, raw_content}。"""
        result = self.chat(prompt, system=system, json_mode=True, **kwargs)
        content = result["content"].strip()

        # 部分模型仍可能用 markdown 包裹，做一次清洗
        if content.startswith("```"):
            # 去掉 ``` 或 ```json 包裹
            content = re.sub(r"^```(?:json)?\s*\n?", "", content)
            content = re.sub(r"\n?```\s*$", "", content)
            content = content.strip()

        # 多级解析 + 容错修复
        parsed = _parse_json_robust(content)
        if parsed is None:
            raise RuntimeError(
                f"模型输出非合法 JSON（修复后仍失败）。前 500 字符: {content[:500]}"
            )

        return {
            "data": parsed,
            "usage": result["usage"],
            "raw_content": content,
        }


def _parse_json_robust(content: str) -> Optional[Any]:
    """多级 JSON 解析（带容错修复）。

    顺序：
      1) 直接 json.loads
      2) 提取第一个 {...} 块再解析
      3) 用 _repair_json 修复常见错误（漏冒号/漏逗号/单引号）后再解析
    """
    # Level 1: 直接解析
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        pass

    # Level 2: 提取第一个 JSON 对象块
    match = re.search(r"\{[\s\S]*\}", content)
    if not match:
        return None
    block = match.group(0)
    try:
        return json.loads(block)
    except json.JSONDecodeError:
        pass

    # Level 3: 修复后再试
    repaired = _repair_json(block)
    try:
        result = json.loads(repaired)
        print(f"[ollama_client] JSON 解析失败但修复成功（修了 {len(block) - len(repaired) if len(block) < len(repaired) else len(repaired) - len(block)} 处变化）")
        return result
    except json.JSONDecodeError:
        pass

    # Level 4: 截断不完整的尾部（找最后一个完整 } 之前的）
    truncated = _truncate_to_valid(repaired)
    if truncated:
        try:
            return json.loads(truncated)
        except json.JSONDecodeError:
            pass

    return None


def _repair_json(text: str) -> str:
    """修复 LLM 输出中常见的 JSON 错误（启发式）。

    覆盖的错误模式（按实际 listing_agent 故障日志倒推）：
      1) value 后跟新 key 漏逗号:  ` 3 "purpose":` → ` 3, "purpose":`
      2) value 后换行接新 key 漏逗号
      3) 尾随逗号 (合法的 JSON5 但 json.loads 不接受)
      4) 单引号 key
    """
    s = text

    # ── 1) 关键修复：value 后紧跟 "key": 但中间没逗号 ──
    # 模式: [数字 或 引号字符串结尾 或 ] 或 }] 后跟空白后跟 "xxx":
    # 这是 LLM 长 JSON 输出最常见的错误
    s = re.sub(
        r'([\d"\]\}])(\s+)("([^"\\]+)"\s*:)',
        r'\1,\2\3',
        s,
    )

    # ── 2) 换行情况（已被 1 覆盖大部分，作为兜底） ──
    # value\n  "key" → value,\n  "key"
    s = re.sub(
        r'([\d"\]\}])\s*\n(\s*)"([a-zA-Z_])',
        r'\1,\n\2"\3',
        s,
    )

    # ── 3) 尾随逗号 ──
    s = re.sub(r',(\s*[\]\}])', r'\1', s)

    # ── 4) 单引号 key ──
    s = re.sub(r"'([a-zA-Z_][a-zA-Z0-9_]*)'\s*:", r'"\1":', s)

    return s


def _truncate_to_valid(text: str) -> Optional[str]:
    """尾部不完整时，截断到最后一个能闭合 JSON 的位置。
    扫描栈记录 { 和 [ 的位置，找到最深合法点截断 + 补齐闭合符。"""
    stack = []
    last_valid_end = -1
    in_string = False
    escape = False
    i = 0
    n = len(text)

    while i < n:
        c = text[i]
        if escape:
            escape = False
        elif c == "\\" and in_string:
            escape = True
        elif c == '"':
            in_string = not in_string
        elif not in_string:
            if c in "{[":
                stack.append((c, i))
            elif c in "}]":
                if not stack:
                    break
                stack.pop()
                if not stack:
                    last_valid_end = i  # 整个 root 闭合
        i += 1

    if last_valid_end >= 0:
        return text[: last_valid_end + 1]

    # 没找到完整闭合 → 尝试在最深 { 处截断并补闭合
    if stack:
        # 找最早的 stack[0]，到当前再补足所有闭合
        first_open_pos = stack[0][1]
        # 截到最后一个完整的 key:value pair 结尾
        truncated = text[first_open_pos:]
        # 去掉残缺尾部（最后一个完整 "..." 之后的所有内容）
        last_quote = truncated.rfind('"')
        if last_quote > 0:
            # 找一个安全截断点
            safe = truncated[:last_quote + 1]
            # 补足闭合括号
            for ch, _ in reversed(stack):
                safe += "}" if ch == "{" else "]"
            return text[:first_open_pos] + safe

    return None


# 全局单例（避免重复创建）
_default_client: Optional[Any] = None


def get_client(model: Optional[str] = None):
    """获取默认 LLM 客户端 —— 按 LLM_PROVIDER 选 ollama / openai(vLLM) / deepseek。
    若配置了冗余 (LLM_FALLBACK_PROVIDER 或 DEEPSEEK_API_KEY), 返回带故障转移的包装客户端。
    返回的对象接口统一: chat / chat_json / chat_messages / health / list_models。
    """
    global _default_client
    import os
    from .llm_config import load_config, load_fallback_config
    from .fallback_client import build_client_from_config, FallbackLLMClient
    cfg = load_config()

    # 调用方(agent)传的 model 是按本地 Ollama 取的默认名(如 qwen3.5:latest)。
    # 优先级：LLM_MODEL(env) > agent 传入(仅 provider=ollama) > provider 默认模型。
    # 远程 provider(deepseek/openai)忽略 agent 的 ollama 模型名，否则会 model-not-found；
    # 这样切 provider 只改 env、不用动每个 agent 的 DEFAULT_MODEL。
    if os.environ.get("LLM_MODEL"):
        effective_model = None            # env 已进 cfg.model，最高优先
    elif model and cfg.provider == "ollama":
        effective_model = model           # 本地默认：尊重 agent 选的 ollama 模型
    else:
        effective_model = None            # 远程 provider：用 provider 配置模型
    want_model = effective_model or cfg.model

    if _default_client is not None and getattr(_default_client, "model", None) == want_model:
        return _default_client

    primary_cfg = cfg
    if effective_model:
        primary_cfg = replace_model(cfg, effective_model)
    primary = build_client_from_config(primary_cfg)

    fb_cfg = load_fallback_config()
    if fb_cfg is not None:
        fallback = build_client_from_config(fb_cfg)
        _default_client = FallbackLLMClient(primary, fallback)
    else:
        _default_client = primary
    return _default_client


def replace_model(cfg, model: str):
    """复制 LLMConfig 并替换 model。"""
    from dataclasses import replace
    return replace(cfg, model=model)


def reset_client() -> None:
    """测试用: 丢弃单例 (改了 env 后重新选 provider)。"""
    global _default_client
    _default_client = None
