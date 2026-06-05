# -*- coding: utf-8 -*-
"""图片 → 轮播视频(MP4 幻灯片)。给 Ozon 商品卡加视频，提卡片质量分 + 转化。

用 ffmpeg(系统二进制)把多张图拼成 MP4：每张定时停留，自动缩放/补边到统一尺寸。
不依赖网络；ffmpeg 缺失则优雅返回 None(调用方可跳过视频，不崩)。

依赖：需要 ffmpeg。装法二选一：
    winget install Gyan.FFmpeg        # 系统装(推荐)
    pip install imageio-ffmpeg        # 或让 Python 自带一个 ffmpeg
env:
    FFMPEG_BIN  指定 ffmpeg 路径(默认从 PATH 找；找不到再试 imageio-ffmpeg)
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import List, Optional


def _ffmpeg_bin() -> Optional[str]:
    b = os.environ.get("FFMPEG_BIN")
    if b and Path(b).exists():
        return b
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def ffmpeg_available() -> bool:
    return _ffmpeg_bin() is not None


def _build_concat(image_paths: List[str], seconds_per_image: float) -> str:
    """ffmpeg concat demuxer 文件内容(每张图停留 N 秒)。"""
    lines: List[str] = []
    for p in image_paths:
        lines.append(f"file '{p}'")
        lines.append(f"duration {seconds_per_image}")
    if image_paths:
        lines.append(f"file '{image_paths[-1]}'")   # concat 要求最后一张再写一次
    return "\n".join(lines)


def _build_cmd(ffmpeg: str, concat_file: str, out_path: str, size: str, fps: int) -> List[str]:
    """缩放+补边到统一尺寸(不同图尺寸不会报错)，输出 H.264/yuv420p(通用可播)。"""
    wh = size.replace("x", ":")
    vf = (f"scale={wh}:force_original_aspect_ratio=decrease,"
          f"pad={wh}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p")
    return [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", concat_file,
            "-vf", vf, "-r", str(fps), "-c:v", "libx264", "-pix_fmt", "yuv420p", out_path]


def make_slideshow(
    image_paths: List[str],
    out_path: str,
    seconds_per_image: float = 2.0,
    size: str = "1024x1024",
    fps: int = 25,
) -> Optional[str]:
    """把多张本地图片拼成 MP4 幻灯片。成功返回 out_path，失败/无 ffmpeg → None。"""
    ffmpeg = _ffmpeg_bin()
    if not ffmpeg or not image_paths:
        return None
    posix = [Path(p).resolve().as_posix() for p in image_paths]
    concat = _build_concat(posix, seconds_per_image)
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        f.write(concat)
        concat_file = f.name
    try:
        cmd = _build_cmd(ffmpeg, concat_file, str(out_path), size, fps)
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if r.returncode != 0:
            print(f"[video_gen] ffmpeg 失败: {(r.stderr or '')[-500:]}")
            return None
        return str(out_path)
    except Exception as e:  # noqa: BLE001
        print(f"[video_gen] 异常: {type(e).__name__}: {e}")
        return None
    finally:
        try:
            os.unlink(concat_file)
        except OSError:
            pass


def make_and_host_slideshow(
    image_paths: List[str],
    seconds_per_image: float = 2.0,
    size: str = "1024x1024",
) -> Optional[str]:
    """生成幻灯片视频并传到公网(复用 image_host)，返回公网 URL。失败 → None。"""
    out = Path(tempfile.gettempdir()) / f"slideshow_{os.getpid()}.mp4"
    path = make_slideshow(image_paths, str(out), seconds_per_image=seconds_per_image, size=size)
    if not path:
        return None
    try:
        from services import image_host
        data = Path(path).read_bytes()
        return image_host.upload_bytes(data, ext="mp4", content_type="video/mp4")
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def make_and_host_from_b64_images(
    images_b64: List[str], seconds_per_image: float = 2.0, size: str = "1024x1024",
) -> Optional[str]:
    """多张 base64 图(image_gen/OpenAI 产出) → 临时文件 → 幻灯片 → 托管 → 公网 URL。

    给 listing 直接用:不落盘留存、失败/无 ffmpeg → None(调用方跳过视频,不崩)。
    """
    import base64
    valid = [b for b in (images_b64 or []) if b]
    if not valid:
        return None
    tmpdir = Path(tempfile.mkdtemp())
    paths: List[str] = []
    try:
        for i, b64 in enumerate(valid):
            try:
                p = tmpdir / f"img_{i}.png"
                p.write_bytes(base64.b64decode(b64))
                paths.append(str(p))
            except Exception:
                continue
        if not paths:
            return None
        return make_and_host_slideshow(paths, seconds_per_image=seconds_per_image, size=size)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
