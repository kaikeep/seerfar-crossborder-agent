# -*- coding: utf-8 -*-
"""图片公网托管 adapter 测试：默认透传 + S3 上传(mock client) + 失败回退。"""
import base64

import pytest

from services import image_host as IH


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in ("IMAGE_HOST_PROVIDER", "IMAGE_HOST_ENDPOINT", "IMAGE_HOST_BUCKET",
              "IMAGE_HOST_ACCESS_KEY", "IMAGE_HOST_SECRET_KEY",
              "IMAGE_HOST_PUBLIC_BASE", "IMAGE_HOST_REGION", "IMAGE_HOST_PREFIX"):
        monkeypatch.delenv(k, raising=False)
    yield


class _FakeS3:
    def __init__(self):
        self.calls = []
    def put_object(self, Bucket, Key, Body, ContentType):
        self.calls.append({"Bucket": Bucket, "Key": Key, "len": len(Body), "ct": ContentType})


def _enable(monkeypatch, public_base="https://pub-x.r2.dev"):
    monkeypatch.setenv("IMAGE_HOST_PROVIDER", "s3")
    monkeypatch.setenv("IMAGE_HOST_ENDPOINT", "https://acct.r2.cloudflarestorage.com")
    monkeypatch.setenv("IMAGE_HOST_BUCKET", "imgs")
    monkeypatch.setenv("IMAGE_HOST_ACCESS_KEY", "ak")
    monkeypatch.setenv("IMAGE_HOST_SECRET_KEY", "sk")
    if public_base:
        monkeypatch.setenv("IMAGE_HOST_PUBLIC_BASE", public_base)


# ── 默认 off ──
def test_disabled_by_default_returns_none():
    assert IH.upload_bytes(b"data") is None


def test_host_status_default():
    s = IH.host_status()
    assert s["provider"] == "none" and s["enabled"] is False


def test_host_status_enabled(monkeypatch):
    _enable(monkeypatch)
    assert IH.host_status()["enabled"] is True


# ── S3 上传 ──
def test_upload_bytes_returns_public_url(monkeypatch):
    _enable(monkeypatch)
    fake = _FakeS3()
    monkeypatch.setattr(IH, "_get_s3_client", lambda: fake)
    url = IH.upload_bytes(b"\x89PNG fake")
    assert url.startswith("https://pub-x.r2.dev/ozon/") and url.endswith(".png")
    assert fake.calls[0]["Bucket"] == "imgs"


def test_upload_is_content_addressed(monkeypatch):
    _enable(monkeypatch)
    monkeypatch.setattr(IH, "_get_s3_client", lambda: _FakeS3())
    a = IH.upload_bytes(b"same")
    b = IH.upload_bytes(b"same")
    assert a == b   # 同内容同 key


def test_public_url_falls_back_to_endpoint_bucket(monkeypatch):
    _enable(monkeypatch, public_base=None)
    monkeypatch.setattr(IH, "_get_s3_client", lambda: _FakeS3())
    url = IH.upload_bytes(b"x")
    assert url.startswith("https://acct.r2.cloudflarestorage.com/imgs/ozon/")


def test_upload_failure_returns_none(monkeypatch):
    _enable(monkeypatch)
    class _Boom(_FakeS3):
        def put_object(self, **k):
            raise RuntimeError("net down")
    monkeypatch.setattr(IH, "_get_s3_client", lambda: _Boom())
    assert IH.upload_bytes(b"x") is None


def test_upload_b64(monkeypatch):
    _enable(monkeypatch)
    monkeypatch.setattr(IH, "_get_s3_client", lambda: _FakeS3())
    b64 = base64.b64encode(b"imgdata").decode()
    assert IH.upload_b64(b64).startswith("https://pub-x.r2.dev/")


# ── host_generated 透传 / 上传 ──
def test_host_generated_passthrough_when_disabled():
    images = [{"image_no": 1, "image": {"url": "mock://image/abc.png", "b64_json": None}}]
    out = IH.host_generated(images)
    assert out[0]["image"]["hosted_url"] == "mock://image/abc.png"  # 关闭时透传


def test_host_generated_uploads_b64_when_enabled(monkeypatch):
    _enable(monkeypatch)
    monkeypatch.setattr(IH, "_get_s3_client", lambda: _FakeS3())
    b64 = base64.b64encode(b"png").decode()
    images = [{"image_no": 1, "image": {"url": None, "b64_json": b64}}]
    out = IH.host_generated(images)
    assert out[0]["image"]["hosted_url"].startswith("https://pub-x.r2.dev/")
    # b64 必须被剥掉，否则会被序列化进 extra_json 撑爆库
    assert "b64_json" not in out[0]["image"]


def test_host_generated_strips_b64_even_when_disabled():
    """host 关闭(透传)时也要剥 b64——它不该进持久化。"""
    b64 = base64.b64encode(b"png").decode()
    images = [{"image_no": 1, "image": {"url": "https://x/a.png", "b64_json": b64}}]
    out = IH.host_generated(images)
    assert "b64_json" not in out[0]["image"]
    assert out[0]["image"]["hosted_url"] == "https://x/a.png"


def test_usable_urls_excludes_mock():
    images = [
        {"image": {"hosted_url": "https://cdn/a.png"}},
        {"image": {"url": "mock://image/x.png"}},      # mock 不进真实上架
        {"image": {"hosted_url": None, "url": "https://cdn/b.png"}},
    ]
    assert IH.usable_urls(images) == ["https://cdn/a.png", "https://cdn/b.png"]
