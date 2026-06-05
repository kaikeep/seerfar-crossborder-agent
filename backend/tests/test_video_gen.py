# -*- coding: utf-8 -*-
"""图片→轮播视频测试(不真跑 ffmpeg，mock 掉)。"""
import pytest

from services import video_gen as VG


def test_build_concat_format():
    s = VG._build_concat(["/a/1.png", "/a/2.png"], 2.0)
    assert "file '/a/1.png'" in s
    assert "duration 2.0" in s
    # concat 要求最后一张再写一次
    assert s.count("file '/a/2.png'") == 2


def test_build_concat_empty():
    assert VG._build_concat([], 2.0) == ""


def test_build_cmd_has_key_parts():
    cmd = VG._build_cmd("ffmpeg", "/tmp/c.txt", "/tmp/out.mp4", "1024x1024", 25)
    assert cmd[0] == "ffmpeg"
    assert "/tmp/c.txt" in cmd and "/tmp/out.mp4" in cmd
    assert "concat" in cmd and "libx264" in cmd
    vf = cmd[cmd.index("-vf") + 1]
    assert "scale=1024:1024" in vf and "pad=1024:1024" in vf


def test_ffmpeg_bin_from_env(monkeypatch, tmp_path):
    fake = tmp_path / "ffmpeg.exe"
    fake.write_text("")
    monkeypatch.setenv("FFMPEG_BIN", str(fake))
    assert VG._ffmpeg_bin() == str(fake)
    assert VG.ffmpeg_available() is True


def test_make_slideshow_none_without_ffmpeg(monkeypatch):
    monkeypatch.setattr(VG, "_ffmpeg_bin", lambda: None)
    assert VG.make_slideshow(["/a/1.png"], "/tmp/out.mp4") is None


def test_make_slideshow_none_empty_images(monkeypatch):
    monkeypatch.setattr(VG, "_ffmpeg_bin", lambda: "ffmpeg")
    assert VG.make_slideshow([], "/tmp/out.mp4") is None


def test_make_slideshow_success_mocked(monkeypatch, tmp_path):
    monkeypatch.setattr(VG, "_ffmpeg_bin", lambda: "ffmpeg")
    img = tmp_path / "1.png"
    img.write_bytes(b"x")
    out = tmp_path / "out.mp4"

    class _R:
        returncode = 0
        stderr = ""
    monkeypatch.setattr(VG.subprocess, "run", lambda *a, **k: _R())
    assert VG.make_slideshow([str(img)], str(out)) == str(out)


def test_make_slideshow_ffmpeg_error_returns_none(monkeypatch, tmp_path):
    monkeypatch.setattr(VG, "_ffmpeg_bin", lambda: "ffmpeg")
    img = tmp_path / "1.png"
    img.write_bytes(b"x")

    class _R:
        returncode = 1
        stderr = "boom"
    monkeypatch.setattr(VG.subprocess, "run", lambda *a, **k: _R())
    assert VG.make_slideshow([str(img)], str(tmp_path / "o.mp4")) is None


def test_make_and_host_uploads_mp4(monkeypatch, tmp_path):
    """生成成功 → 走 image_host 上传，content_type=video/mp4。"""
    vid = tmp_path / "v.mp4"

    def _fake_make(paths, out, **k):
        vid.write_bytes(b"vid")
        return str(vid)
    monkeypatch.setattr(VG, "make_slideshow", _fake_make)

    from services import image_host
    captured = {}

    def _fake_upload(data, ext="png", content_type="image/png"):
        captured.update(ext=ext, ct=content_type)
        return "https://pub/x.mp4"
    monkeypatch.setattr(image_host, "upload_bytes", _fake_upload)

    url = VG.make_and_host_slideshow(["/a/1.png"])
    assert url == "https://pub/x.mp4"
    assert captured["ext"] == "mp4" and captured["ct"] == "video/mp4"


def test_from_b64_writes_files_and_hosts(monkeypatch):
    """b64 图 → 临时文件 → 调 make_and_host_slideshow。"""
    import base64
    seen = {}

    def _fake(paths, **k):
        seen["n"] = len(paths)
        return "https://pub/v.mp4"
    monkeypatch.setattr(VG, "make_and_host_slideshow", _fake)
    b64 = base64.b64encode(b"png").decode()
    url = VG.make_and_host_from_b64_images([b64, b64])
    assert url == "https://pub/v.mp4" and seen["n"] == 2


def test_from_b64_empty_returns_none(monkeypatch):
    monkeypatch.setattr(VG, "make_and_host_slideshow", lambda *a, **k: "x")
    assert VG.make_and_host_from_b64_images([]) is None
    assert VG.make_and_host_from_b64_images([None, ""]) is None
