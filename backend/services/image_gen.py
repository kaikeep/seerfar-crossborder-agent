# -*- coding: utf-8 -*-
"""图像生成接口 —— provider 无关 + mock 默认 + 真实 OpenAI 可选(opt-in)。

定位：把 ListingAgent 产出的「5 张图 brief」(scene_cn/copy_ru/design_note_cn) 变成真实图片。
与项目其它外部接入(openclaw/ozon)同款约定，"先做好接口、后续插凭证"：
  - 默认 IMAGE_PROVIDER 未设/none → mock：返回确定性占位结果，离线、可测，listing 不依赖网络
  - 设 IMAGE_PROVIDER=openai + OPENAI_API_KEY → 走真实 OpenAI 图像 API
  - 真实调用失败/未配置 → 自动回退 mock 占位，绝不让 listing 因生图崩

env：
  IMAGE_PROVIDER      none(默认) | openai
  OPENAI_API_KEY      OpenAI key (sk-...)
  OPENAI_IMAGE_MODEL  默认 gpt-image-1（也可 dall-e-3）
  OPENAI_IMAGE_BASE   默认 https://api.openai.com/v1
  IMAGE_SIZE          默认 1024x1024
  IMAGE_TIMEOUT       默认 60（秒）
"""
from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

_DEFAULT_MODEL = "gpt-image-1"
_DEFAULT_BASE = "https://api.openai.com/v1"
_DEFAULT_SIZE = "1024x1024"
_DEFAULT_TIMEOUT = 60


def _provider() -> str:
    p = os.environ.get("IMAGE_PROVIDER", "").strip().lower()
    return p if p == "openai" else "none"


def provider_status() -> Dict[str, Any]:
    """给健康检查/看板用：当前生图能力状态（不暴露 key）。"""
    prov = _provider()
    has_key = bool(os.environ.get("OPENAI_API_KEY"))
    return {
        "provider": prov,
        "enabled": prov == "openai" and has_key,
        "model": os.environ.get("OPENAI_IMAGE_MODEL", _DEFAULT_MODEL),
        "reason": (
            "mock（IMAGE_PROVIDER 未设）" if prov == "none"
            else ("就绪" if has_key else "IMAGE_PROVIDER=openai 但缺 OPENAI_API_KEY → 回退 mock")
        ),
    }


def _mock_generate(prompt: str, size: str, n: int, reason: str) -> Dict[str, Any]:
    """确定性占位：同 prompt 永远产同样的 mock url，离线、可测。"""
    images = []
    for i in range(max(1, n)):
        h = hashlib.sha1(f"{prompt}|{size}|{i}".encode("utf-8")).hexdigest()[:16]
        images.append({"url": f"mock://image/{h}.png", "b64_json": None, "index": i})
    return {
        "ok": True, "provider": "mock", "model": "mock",
        "size": size, "images": images, "note": reason,
    }


def _openai_generate(prompt: str, size: str, n: int) -> Optional[Dict[str, Any]]:
    """真实 OpenAI 图像生成。失败/异常一律返回 None（调用方回退 mock）。"""
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        return None
    base = os.environ.get("OPENAI_IMAGE_BASE", _DEFAULT_BASE).rstrip("/")
    model = os.environ.get("OPENAI_IMAGE_MODEL", _DEFAULT_MODEL)
    timeout = int(os.environ.get("IMAGE_TIMEOUT", _DEFAULT_TIMEOUT))
    body = json.dumps({"model": model, "prompt": prompt, "size": size, "n": max(1, n)})
    req = urllib.request.Request(
        f"{base}/images/generations",
        data=body.encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, json.JSONDecodeError, Exception) as e:  # noqa: BLE001
        print(f"[image_gen] OpenAI 调用失败，回退 mock: {type(e).__name__}: {e}")
        return None
    # gpt-image-1 默认回 b64_json；dall-e-3 回 url。两者都兼容。
    items = data.get("data") or []
    images = [
        {"url": it.get("url"), "b64_json": it.get("b64_json"), "index": i}
        for i, it in enumerate(items)
    ]
    if not images:
        return None
    return {
        "ok": True, "provider": "openai", "model": model,
        "size": size, "images": images, "note": "openai 生成",
    }


def generate_image(prompt: str, size: Optional[str] = None, n: int = 1) -> Dict[str, Any]:
    """单次生图。统一返回 {ok, provider, model, size, images:[{url,b64_json,index}], note}。

    provider=openai 且有 key → 真实生成；失败或未配置 → mock 占位（不抛异常）。
    """
    size = size or os.environ.get("IMAGE_SIZE", _DEFAULT_SIZE)
    if _provider() == "openai":
        out = _openai_generate(prompt, size, n)
        if out is not None:
            return out
        return _mock_generate(prompt, size, n, reason="openai 失败/未配置 → mock")
    return _mock_generate(prompt, size, n, reason="provider=none → mock")


def brief_to_prompt(brief: Dict[str, Any]) -> str:
    """把 listing 的一条 image_brief 拼成生图 prompt。"""
    parts = []
    if brief.get("purpose"):
        parts.append(str(brief["purpose"]))
    if brief.get("scene_cn"):
        parts.append(f"场景：{brief['scene_cn']}")
    if brief.get("design_note_cn"):
        parts.append(f"设计要点：{brief['design_note_cn']}")
    if brief.get("copy_ru"):
        parts.append(f"图上文字(俄语)：{brief['copy_ru']}")
    return "。".join(parts) or "电商商品主图"


def generate_for_briefs(
    briefs: List[Dict[str, Any]], size: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """把 ListingAgent 的 image_brief 列表逐条生图。

    返回与 brief 对齐的列表，每项 = brief 关键字段 + {prompt, provider, image}。
    某条失败不影响其它条（各自回退 mock）。
    """
    out: List[Dict[str, Any]] = []
    for b in briefs or []:
        prompt = brief_to_prompt(b)
        res = generate_image(prompt, size=size, n=1)
        imgs = res.get("images") or [{}]
        out.append({
            "image_no": b.get("image_no"),
            "purpose": b.get("purpose"),
            "prompt": prompt,
            "provider": res.get("provider"),
            "image": imgs[0],            # {url, b64_json, index}
        })
    return out


# ════════════════════════════════════════════════════════════════
# 图生图（image-to-image）：1688 实拍图 + 俄语文本 → Ozon 本地化图
# ════════════════════════════════════════════════════════════════
def fetch_image_bytes(url: str, timeout: int = 20) -> Optional[bytes]:
    """下载一张图片(如 1688 实拍图 URL) → bytes。防盗链/失效/mock → None。"""
    if not url or str(url).startswith("mock://"):
        return None
    try:
        import requests
        r = requests.get(url, timeout=timeout, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code == 200 and r.content:
            return r.content
        print(f"[image_gen] 下载图 HTTP {r.status_code}: {url}")
    except Exception as e:  # noqa: BLE001
        print(f"[image_gen] 下载图失败 {url}: {type(e).__name__}: {e}")
    return None


def _openai_edit(image_bytes: bytes, prompt: str, size: str) -> Optional[Dict[str, Any]]:
    """OpenAI 图生图：POST /images/edits（multipart：参考图 + prompt）。失败 → None。"""
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        return None
    base = os.environ.get("OPENAI_IMAGE_BASE", _DEFAULT_BASE).rstrip("/")
    model = os.environ.get("OPENAI_IMAGE_MODEL", _DEFAULT_MODEL)
    timeout = int(os.environ.get("IMAGE_TIMEOUT", _DEFAULT_TIMEOUT))
    try:
        import requests
        r = requests.post(
            f"{base}/images/edits",
            headers={"Authorization": f"Bearer {key}"},
            files={"image": ("src.png", image_bytes, "image/png")},
            data={"model": model, "prompt": prompt, "size": size, "n": "1"},
            timeout=timeout,
        )
        if r.status_code >= 400:
            print(f"[image_gen] edits HTTP {r.status_code}: {r.text[:300]}")
            return None
        data = r.json()
    except Exception as e:  # noqa: BLE001
        print(f"[image_gen] edits 调用失败,回退 mock: {type(e).__name__}: {e}")
        return None
    items = data.get("data") or []
    images = [{"url": it.get("url"), "b64_json": it.get("b64_json"), "index": i}
              for i, it in enumerate(items)]
    if not images:
        return None
    return {"ok": True, "provider": "openai", "model": model, "size": size,
            "images": images, "note": "openai 图生图"}


def edit_image(image_bytes: bytes, prompt: str, size: Optional[str] = None) -> Dict[str, Any]:
    """图生图：参考图(bytes) + 文本 prompt → 新图。返回结构同 generate_image。
    provider=openai 且有 key → 真实 /images/edits；否则/失败/无图 → mock 占位。"""
    size = size or os.environ.get("IMAGE_SIZE", _DEFAULT_SIZE)
    if not image_bytes:
        return _mock_generate(prompt, size, 1, reason="无参考图 → mock")
    if _provider() == "openai":
        out = _openai_edit(image_bytes, prompt, size)
        if out is not None:
            return out
        return _mock_generate(prompt, size, 1, reason="openai edits 失败/未配置 → mock")
    return _mock_generate(prompt, size, 1, reason="provider=none → mock")


def localize_images(source_urls: List[str], prompt: str,
                    size: Optional[str] = None) -> List[Dict[str, Any]]:
    """对一批 1688 实拍图逐张做「图 + 俄语文本 → Ozon 本地化图」。

    返回结构与 generate_for_briefs 对齐（每项含 image:{url,b64_json}），可直接：
      → image_host.host_generated() → Ozon images[]
      → 取 b64 喂 video_gen.make_and_host_from_b64_images() → Ozon video
    下载不到/某张失败不影响其它张（跳过）。
    """
    out: List[Dict[str, Any]] = []
    for i, url in enumerate(source_urls or [], 1):
        data = fetch_image_bytes(url)
        if not data:
            continue                       # 防盗链/失效 → 跳过该图
        res = edit_image(data, prompt, size=size)
        imgs = res.get("images") or [{}]
        out.append({
            "image_no": i,
            "purpose": "localized",
            "source_url": url,
            "prompt": prompt,
            "provider": res.get("provider"),
            "image": imgs[0],
        })
    return out


def localize_for_briefs(
    source_urls: List[str], briefs: List[Dict[str, Any]], size: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """每条 listing 图 brief 配一张 1688 实拍图做图生图（图[i] + brief[i] 的俄语文本）。

    brief 多于实拍图（或某图下载失败）时，多出的 brief **回退纯文生图**，保证 5 张图齐。
    返回结构同 generate_for_briefs，可直接 host_generated → Ozon images[] / 喂视频。
    """
    urls = list(source_urls or [])
    out: List[Dict[str, Any]] = []
    for i, b in enumerate(briefs or []):
        prompt = brief_to_prompt(b)
        data = fetch_image_bytes(urls[i]) if i < len(urls) else None
        if data:                                   # 有对应实拍图 → 图生图
            res = edit_image(data, prompt, size=size)
            src = urls[i]
        else:                                      # 无实拍图/下载失败 → 纯文生图兜底
            res = generate_image(prompt, size=size, n=1)
            src = None
        imgs = res.get("images") or [{}]
        out.append({
            "image_no": b.get("image_no"),
            "purpose": b.get("purpose"),
            "prompt": prompt,
            "source_url": src,
            "provider": res.get("provider"),
            "image": imgs[0],
        })
    return out
