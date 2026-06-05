# -*- coding: utf-8 -*-
"""图片公网托管 adapter —— 把图片(b64/二进制)传到 S3 兼容存储，拿到公网 URL。

为什么需要：Ozon 上架要的是【公网可访问的图片 URL】(Ozon 服务器主动来抓)，而
image_gen 产出的是 b64、1688 原图 URL 又常带防盗链/俄罗斯不一定可达 → 都要先 re-host
到你自己的存储,拿到稳定 URL 再填进 Ozon images[]。这就是喂料口③。

设计(同项目 openclaw/ozon/image_gen 一套约定)：
  - 默认 IMAGE_HOST_PROVIDER 未设/none → 不传，原样透传(可测、不依赖网络)
  - 设 IMAGE_HOST_PROVIDER=s3 + 凭证 → 传到 S3 兼容存储(Cloudflare R2 / AWS S3 /
    Backblaze B2 / 阿里云/腾讯云 OSS 都兼容 S3 协议，一套代码全覆盖)
  - 失败一律返回 None / 透传，绝不让 listing 崩

⚠️ 约束：URL 必须能被 Ozon 服务器(俄罗斯)抓到 → 选全球 CDN 可达的存储(推荐 R2)。
   国内 OSS 从俄罗斯访问可能慢/不稳，务必实测。

env：
  IMAGE_HOST_PROVIDER     none(默认) | s3
  IMAGE_HOST_ENDPOINT     上传端点，如 https://<acct>.r2.cloudflarestorage.com
  IMAGE_HOST_BUCKET       桶名
  IMAGE_HOST_ACCESS_KEY / IMAGE_HOST_SECRET_KEY
  IMAGE_HOST_PUBLIC_BASE  公网读取基址(R2 如 https://pub-xxx.r2.dev 或自定义域)；
                          不设则回退 {ENDPOINT}/{BUCKET}
  IMAGE_HOST_REGION       默认 auto(R2)
  IMAGE_HOST_PREFIX       key 前缀，默认 ozon/
依赖：真实上传需要 boto3(pip install boto3)；未装时优雅返回 None。
"""
from __future__ import annotations

import base64
import hashlib
import os
from typing import Any, Dict, List, Optional

_DEFAULT_PREFIX = "ozon/"


def _provider() -> str:
    p = os.environ.get("IMAGE_HOST_PROVIDER", "").strip().lower()
    return p if p == "s3" else "none"


def host_status() -> Dict[str, Any]:
    """给健康检查用：托管能力状态(不暴露 secret)。"""
    prov = _provider()
    have = all(os.environ.get(k) for k in
               ("IMAGE_HOST_ENDPOINT", "IMAGE_HOST_BUCKET",
                "IMAGE_HOST_ACCESS_KEY", "IMAGE_HOST_SECRET_KEY"))
    return {
        "provider": prov,
        "enabled": prov == "s3" and have,
        "public_base": os.environ.get("IMAGE_HOST_PUBLIC_BASE") or None,
        "reason": (
            "未启用(IMAGE_HOST_PROVIDER 未设)" if prov == "none"
            else ("就绪" if have else "provider=s3 但缺 endpoint/bucket/key → 不会上传")
        ),
    }


def _public_url_for(key: str) -> str:
    base = os.environ.get("IMAGE_HOST_PUBLIC_BASE")
    if not base:
        endpoint = (os.environ.get("IMAGE_HOST_ENDPOINT") or "").rstrip("/")
        bucket = os.environ.get("IMAGE_HOST_BUCKET") or ""
        base = f"{endpoint}/{bucket}"
    return f"{base.rstrip('/')}/{key}"


def _make_key(data: bytes, ext: str = "png") -> str:
    """按内容哈希生成 key(同图同 key → 幂等，不重复占空间)。"""
    prefix = os.environ.get("IMAGE_HOST_PREFIX", _DEFAULT_PREFIX)
    h = hashlib.sha1(data).hexdigest()[:20]
    return f"{prefix}{h}.{ext}"


def _get_s3_client():
    """构造 S3 兼容 client。boto3 缺失/配置不全 → None(调用方透传)。"""
    if _provider() != "s3":
        return None
    endpoint = os.environ.get("IMAGE_HOST_ENDPOINT")
    ak = os.environ.get("IMAGE_HOST_ACCESS_KEY")
    sk = os.environ.get("IMAGE_HOST_SECRET_KEY")
    if not (endpoint and ak and sk and os.environ.get("IMAGE_HOST_BUCKET")):
        return None
    try:
        import boto3  # 延迟导入：只在真用 s3 时才需要
    except ImportError:
        print("[image_host] 未安装 boto3，无法上传(pip install boto3)→ 透传")
        return None
    try:
        return boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=ak,
            aws_secret_access_key=sk,
            region_name=os.environ.get("IMAGE_HOST_REGION", "auto"),
        )
    except Exception as e:  # noqa: BLE001
        print(f"[image_host] 构造 S3 client 失败: {type(e).__name__}: {e}")
        return None


def upload_bytes(data: bytes, ext: str = "png",
                 content_type: str = "image/png") -> Optional[str]:
    """上传二进制图片，返回公网 URL。未启用/失败 → None。"""
    if not data:
        return None
    client = _get_s3_client()
    if client is None:
        return None
    key = _make_key(data, ext)
    bucket = os.environ.get("IMAGE_HOST_BUCKET")
    try:
        client.put_object(Bucket=bucket, Key=key, Body=data, ContentType=content_type)
    except Exception as e:  # noqa: BLE001
        print(f"[image_host] 上传失败,透传原图: {type(e).__name__}: {e}")
        return None
    return _public_url_for(key)


def upload_b64(b64: str, ext: str = "png") -> Optional[str]:
    """上传 base64 图片(image_gen / OpenAI 的 b64_json)。失败 → None。"""
    if not b64:
        return None
    try:
        data = base64.b64decode(b64)
    except Exception:
        return None
    return upload_bytes(data, ext=ext)


def host_generated(images: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """给 image_gen.generate_for_briefs() 的产物逐张补 hosted_url。

    每项形如 {image_no, purpose, image:{url,b64_json,...}}。
    - 有 b64_json 且 host 启用 → 上传，hosted_url=公网URL
    - 否则 hosted_url 透传已有 url(mock:// 或现成 http url)
    host 关闭/失败时不报错，hosted_url 退回 url。
    """
    for item in images or []:
        img = item.get("image") or {}
        hosted = None
        if img.get("b64_json"):
            hosted = upload_b64(img["b64_json"])
        hosted = hosted or img.get("url")     # 上传失败/未启用 → 透传
        img["hosted_url"] = hosted
        # 丢掉 b64：上传后它就是死重，留着会被序列化进 product_candidate.extra_json
        # （每图几 MB base64 → 单行膨胀撑爆库）。下游只用 hosted_url/url。
        img.pop("b64_json", None)
        item["image"] = img
    return images


def usable_urls(images: List[Dict[str, Any]]) -> List[str]:
    """抽出可填进 Ozon images[] 的 URL 列表(优先 hosted_url)。"""
    out = []
    for item in images or []:
        img = item.get("image") or {}
        u = img.get("hosted_url") or img.get("url")
        if u and not str(u).startswith("mock://"):   # mock 占位不进真实上架
            out.append(u)
    return out
