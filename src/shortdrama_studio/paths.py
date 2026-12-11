"""Runtime path discovery for FFmpeg, FFprobe, fonts, and config files."""

from __future__ import annotations

import os
import shutil
from pathlib import Path


def get_project_root() -> Path:
    env_root = os.environ.get("SHORTDRAMA_HOME")
    if env_root:
        return Path(env_root).resolve()
    # src/shortdrama_studio/paths.py -> project root
    return Path(__file__).resolve().parent.parent.parent


def get_config_dir() -> Path:
    cfg = get_project_root() / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    return cfg


def find_ffmpeg() -> str:
    env_bin = os.environ.get("FFMPEG_PATH")
    if env_bin and Path(env_bin).is_file():
        return str(Path(env_bin).resolve())

    which = shutil.which("ffmpeg")
    if which:
        return which

    candidates = [
        Path.home() / "tools" / "ffmpeg-portable" / "ffmpeg-master-latest-win64-gpl" / "bin" / "ffmpeg.exe",
        Path("C:/ffmpeg/bin/ffmpeg.exe"),
        Path("C:/Program Files/ffmpeg/bin/ffmpeg.exe"),
    ]
    for c in candidates:
        if c.is_file():
            return str(c)

    # Glob fallback under ~/tools
    tools_dir = Path.home() / "tools"
    if tools_dir.is_dir():
        for found in tools_dir.rglob("ffmpeg.exe"):
            return str(found)

    raise FileNotFoundError(
        "未找到 ffmpeg 可执行文件。请将 ffmpeg 加入 PATH，或设置环境变量 FFMPEG_PATH。"
    )


def find_ffprobe() -> str:
    env_bin = os.environ.get("FFPROBE_PATH")
    if env_bin and Path(env_bin).is_file():
        return str(Path(env_bin).resolve())

    which = shutil.which("ffprobe")
    if which:
        return which

    try:
        ffmpeg_path = Path(find_ffmpeg())
        sibling = ffmpeg_path.with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
        if sibling.is_file():
            return str(sibling)
    except FileNotFoundError:
        pass

    raise FileNotFoundError(
        "未找到 ffprobe 可执行文件。请将 ffprobe 加入 PATH，或设置环境变量 FFPROBE_PATH。"
    )


def find_chinese_font() -> str:
    env_font = os.environ.get("SHORTDRAMA_FONT")
    if env_font and Path(env_font).is_file():
        return str(Path(env_font).resolve())

    candidates = [
        Path("C:/Windows/Fonts/simhei.ttf"),
        Path("C:/Windows/Fonts/msyhbd.ttc"),
        Path("C:/Windows/Fonts/msyh.ttc"),
        Path("C:/Windows/Fonts/NotoSansSC-VF.ttf"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
        Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
        Path("/System/Library/Fonts/PingFang.ttc"),
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    return ""


def escape_ffmpeg_filter_path(path: str) -> str:
    """Escape a filesystem path for FFmpeg filter arguments (e.g., drawtext fontfile)."""
    normalized = path.replace("\\", "/")
    normalized = normalized.replace(":", "\\:")
    normalized = normalized.replace("'", "\\'")
    return normalized


def escape_ffmpeg_drawtext(text: str) -> str:
    """Escape text for FFmpeg drawtext filter."""
    text = text.replace("\\", "\\\\")
    text = text.replace(":", "\\:")
    text = text.replace("'", "\\'")
    text = text.replace("%", "\\%")
    return text
