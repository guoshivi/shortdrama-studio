"""Core FFmpeg/FFprobe video processing, silence-aware segmentation, and rendering engine."""

from __future__ import annotations

import json
import math
import random
import re
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .models import ProcessParams
from .paths import (
    escape_ffmpeg_drawtext,
    escape_ffmpeg_filter_path,
    find_chinese_font,
    find_ffmpeg,
    find_ffprobe,
)
from .scanner import list_bgm_files

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_CAPABILITIES_CACHE: Optional[dict] = None


@dataclass
class MediaInfo:
    path: str
    duration_sec: float
    width: int
    height: int
    fps: float
    video_bitrate_bps: int
    audio_bitrate_bps: int
    has_audio: bool
    audio_sample_rate: int = 48000


@dataclass
class SegmentSpec:
    start_sec: float
    end_sec: float

    @property
    def duration_sec(self) -> float:
        return round(self.end_sec - self.start_sec, 3)


def check_ffmpeg_capabilities(force_refresh: bool = False) -> dict:
    """Inspect local FFmpeg/FFprobe binaries, filters (rubberband/drawtext), and NVENC support."""
    global _CAPABILITIES_CACHE
    if _CAPABILITIES_CACHE is not None and not force_refresh:
        return _CAPABILITIES_CACHE

    info = {
        "ffmpeg": "",
        "ffprobe": "",
        "version": "",
        "font": find_chinese_font(),
        "has_libx264": False,
        "has_h264_nvenc": False,
        "nvenc_usable": False,
        "has_rubberband": False,
        "has_drawtext": False,
        "has_silencedetect": False,
    }

    ffmpeg = find_ffmpeg()
    ffprobe = find_ffprobe()
    info["ffmpeg"] = ffmpeg
    info["ffprobe"] = ffprobe

    ver = subprocess.run(
        [ffmpeg, "-version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        creationflags=_CREATE_NO_WINDOW,
    )
    if ver.stdout:
        info["version"] = ver.stdout.splitlines()[0].strip()

    enc = subprocess.run(
        [ffmpeg, "-hide_banner", "-encoders"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        creationflags=_CREATE_NO_WINDOW,
    )
    enc_text = (enc.stdout or "") + (enc.stderr or "")
    info["has_libx264"] = "libx264" in enc_text
    info["has_h264_nvenc"] = "h264_nvenc" in enc_text

    flt = subprocess.run(
        [ffmpeg, "-hide_banner", "-filters"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        creationflags=_CREATE_NO_WINDOW,
    )
    flt_text = (flt.stdout or "") + (flt.stderr or "")
    info["has_rubberband"] = "rubberband" in flt_text
    info["has_drawtext"] = "drawtext" in flt_text
    info["has_silencedetect"] = "silencedetect" in flt_text

    # Quick real probe for NVENC usability on current GPU driver
    if info["has_h264_nvenc"]:
        probe_nv = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=256x256:d=0.1",
                "-c:v",
                "h264_nvenc",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            creationflags=_CREATE_NO_WINDOW,
        )
        info["nvenc_usable"] = probe_nv.returncode == 0

    _CAPABILITIES_CACHE = info
    return info


def probe_media(video_path: str) -> MediaInfo:
    """Extract duration, dimensions, fps, bitrates, and audio presence via ffprobe."""
    ffprobe = find_ffprobe()
    cmd = [
        ffprobe,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(video_path),
    ]
    res = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        creationflags=_CREATE_NO_WINDOW,
    )
    if res.returncode != 0 or not res.stdout.strip():
        raise RuntimeError(f"ffprobe 读取失败：{video_path}\n{res.stderr}")

    data = json.loads(res.stdout)
    fmt = data.get("format", {})
    streams = data.get("streams", [])

    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not v_stream:
        raise RuntimeError(f"未检测到视频流：{video_path}")

    duration = float(fmt.get("duration") or v_stream.get("duration") or 0.0)
    width = int(v_stream.get("width") or 0)
    height = int(v_stream.get("height") or 0)

    fps = 0.0
    rate_str = v_stream.get("avg_frame_rate") or v_stream.get("r_frame_rate") or "0/1"
    if "/" in rate_str:
        n, d = rate_str.split("/", 1)
        if float(d) > 0:
            fps = round(float(n) / float(d), 3)
    else:
        fps = float(rate_str)

    v_br = int(v_stream.get("bit_rate") or 0)
    a_br = int(a_stream.get("bit_rate") or 0) if a_stream else 0
    total_br = int(fmt.get("bit_rate") or 0)
    if v_br == 0 and total_br > 0:
        v_br = max(0, total_br - a_br)

    sample_rate = int(a_stream.get("sample_rate") or 48000) if a_stream else 48000

    return MediaInfo(
        path=str(video_path),
        duration_sec=round(duration, 3),
        width=width,
        height=height,
        fps=fps,
        video_bitrate_bps=v_br,
        audio_bitrate_bps=a_br,
        has_audio=a_stream is not None,
        audio_sample_rate=sample_rate,
    )


def detect_silence_points(
    video_path: str,
    noise_db: float = -32.0,
    min_duration: float = 0.35,
) -> list[float]:
    """Run FFmpeg silencedetect and return midpoints (seconds) of silence intervals."""
    ffmpeg = find_ffmpeg()
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-i",
        str(video_path),
        "-vn",
        "-af",
        f"silencedetect=noise={noise_db}dB:d={min_duration}",
        "-f",
        "null",
        "-",
    ]
    res = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        creationflags=_CREATE_NO_WINDOW,
    )
    stderr = res.stderr or ""
    starts = [float(x) for x in re.findall(r"silence_start:\s*([0-9.]+)", stderr)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([0-9.]+)", stderr)]

    midpoints: list[float] = []
    for s, e in zip(starts, ends):
        if e >= s:
            midpoints.append(round((s + e) / 2.0, 3))
    return midpoints


def plan_segments(
    total_duration: float,
    trim_head_sec: float = 3.5,
    trim_tail_sec: float = 4.5,
    min_sec: float = 45.0,
    max_sec: float = 91.0,
    target_sec: float = 72.0,
    cut_mode: str = "silence",
    silence_points: Optional[list[float]] = None,
) -> list[SegmentSpec]:
    """Compute episode segments with head/tail trimming, optional silence snapping, and short-tail merge.

    Rules:
    - Effective window is [effective_start, effective_end].
      If trimming would leave less than 5 seconds, fallback to [0, total_duration].
    - If effective duration <= max_sec, return a single segment (no split needed).
    - Otherwise split aiming near `target_sec` within [min_sec, max_sec]:
      - In `silence` mode, snap to the silence point closest to `cur + target_sec`
        within [cur + min_sec, cur + max_sec] that avoids creating an unmergeable tail.
      - If the final trailing remainder is shorter than `min_sec`:
        - Merge it into the previous segment if combined duration <= max_sec;
        - Otherwise rebalance the last two segments evenly so both fall inside [min_sec, max_sec].
    """
    if total_duration <= 0.5:
        return []

    eff_start = trim_head_sec
    eff_end = total_duration - trim_tail_sec
    if eff_end - eff_start < 5.0:
        # Source is too short for full head+tail trim; keep full video safely
        eff_start = 0.0
        eff_end = total_duration

    eff_dur = eff_end - eff_start
    if eff_dur <= max_sec:
        return [SegmentSpec(round(eff_start, 3), round(eff_end, 3))]

    target_sec = max(min_sec, min(target_sec, max_sec))
    silences = sorted(p for p in (silence_points or []) if eff_start < p < eff_end)

    cuts: list[float] = [eff_start]
    cur = eff_start

    while eff_end - cur > max_sec:
        remaining = eff_end - cur
        # If remaining fits in 2 segments, balance cleanly near midpoint (with optional silence snap)
        if remaining <= 2.0 * max_sec and remaining >= 2.0 * min_sec:
            ideal = cur + remaining / 2.0
            lo = max(cur + min_sec, eff_end - max_sec)
            hi = min(cur + max_sec, eff_end - min_sec)
            chosen = ideal
            if cut_mode == "silence" and silences:
                cands = [p for p in silences if lo <= p <= hi]
                if cands:
                    chosen = min(cands, key=lambda p: abs(p - ideal))
            cuts.append(round(chosen, 3))
            cur = chosen
            break

        ideal = cur + target_sec
        lo = cur + min_sec
        hi = min(cur + max_sec, eff_end)
        chosen = min(ideal, hi)
        if cut_mode == "silence" and silences:
            cands = [p for p in silences if lo <= p <= hi]
            if cands:
                chosen = min(cands, key=lambda p: abs(p - ideal))

        # Safety guard against non-progress
        if chosen <= cur + 1.0:
            chosen = min(cur + target_sec, eff_end)
        cuts.append(round(chosen, 3))
        cur = chosen

    cuts.append(round(eff_end, 3))

    # Build segments and check tail length
    segments = [SegmentSpec(cuts[i], cuts[i + 1]) for i in range(len(cuts) - 1)]

    if len(segments) >= 2 and segments[-1].duration_sec < min_sec:
        last = segments.pop()
        prev = segments.pop()
        combined = last.end_sec - prev.start_sec
        if combined <= max_sec:
            segments.append(SegmentSpec(prev.start_sec, last.end_sec))
        else:
            # Rebalance last two segments so both meet min_sec..max_sec
            mid = round(prev.start_sec + combined / 2.0, 3)
            if cut_mode == "silence" and silences:
                lo = max(prev.start_sec + min_sec, last.end_sec - max_sec)
                hi = min(prev.start_sec + max_sec, last.end_sec - min_sec)
                cands = [p for p in silences if lo <= p <= hi]
                if cands:
                    mid = min(cands, key=lambda p: abs(p - mid))
            segments.append(SegmentSpec(prev.start_sec, mid))
            segments.append(SegmentSpec(mid, last.end_sec))

    return segments


def _resolve_encoder(params: ProcessParams, caps: dict) -> str:
    if params.encoder == "h264_nvenc":
        if caps.get("nvenc_usable"):
            return "h264_nvenc"
        return "libx264"
    if params.encoder == "auto" and caps.get("nvenc_usable"):
        return "h264_nvenc"
    return "libx264"


def _map_nvenc_preset(encode_preset: str) -> str:
    return {
        "ultrafast": "p1",
        "veryfast": "p3",
        "medium": "p5",
    }.get(encode_preset, "p4")


def build_video_filter(
    params: ProcessParams,
    drama_title: str,
    caps: dict,
) -> str:
    """Build FFmpeg video filter chain: directional crop -> aspect-preserving scale/pad -> watermark."""
    out_w, out_h = (int(x) for x in params.resolution.split("x"))
    filters: list[str] = []

    # 1. Directional crop (then scale back proportionally without stretching)
    crop = params.crop
    ratio = crop.ratio_percent / 100.0
    if ratio > 0 and any([crop.top, crop.bottom, crop.left, crop.right]):
        left_r = ratio if crop.left else 0.0
        right_r = ratio if crop.right else 0.0
        top_r = ratio if crop.top else 0.0
        bottom_r = ratio if crop.bottom else 0.0
        w_factor = max(0.5, 1.0 - left_r - right_r)
        h_factor = max(0.5, 1.0 - top_r - bottom_r)
        filters.append(
            f"crop=iw*{w_factor:.4f}:ih*{h_factor:.4f}:iw*{left_r:.4f}:ih*{top_r:.4f}"
        )

    # 2. Proportional scale + center crop/fill to target portrait resolution (no distortion)
    filters.append(
        f"scale={out_w}:{out_h}:force_original_aspect_ratio=increase:flags=lanczos"
    )
    filters.append(f"crop={out_w}:{out_h}")
    filters.append("setsar=1")

    # 3. FPS override if requested
    if params.fps in {"25", "30"}:
        filters.append(f"fps={params.fps}")

    # 4. Top-right translucent drama title watermark (applied after crop & scale)
    wm = params.watermark
    wm_text = (wm.custom_text.strip() or drama_title.strip())
    if wm.enabled and wm_text and caps.get("has_drawtext"):
        font_path = caps.get("font") or find_chinese_font()
        safe_text = escape_ffmpeg_drawtext(wm_text)
        parts = [
            f"text='{safe_text}'",
            f"fontsize={wm.font_size}",
            f"fontcolor=white@{wm.alpha:.2f}",
            f"borderw={wm.stroke_width}",
            f"bordercolor=black@{wm.stroke_alpha:.2f}",
            f"x=w-tw-{wm.margin_x}",
            f"y={wm.margin_y}",
        ]
        if font_path:
            parts.insert(0, f"fontfile='{escape_ffmpeg_filter_path(font_path)}'")
        filters.append("drawtext=" + ":".join(parts))

    filters.append("format=yuv420p")
    return ",".join(filters)


def build_audio_filter(
    params: ProcessParams,
    source_sample_rate: int,
    has_source_audio: bool,
    bgm_file: Optional[str],
    caps: dict,
) -> tuple[str, str]:
    """Return (filter_complex_audio_part, output_audio_label).

    Supports pitch shifting (rubberband preferred, asetrate+atempo fallback) and BGM mixing.
    """
    pitch_factor = 1.0 + (params.pitch_shift_percent / 100.0)
    parts: list[str] = []

    if has_source_audio:
        a_chain = ["aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"]
        if params.pitch_shift_percent > 0:
            if caps.get("has_rubberband"):
                a_chain.append(f"rubberband=pitch={pitch_factor:.4f}:tempo=1.0")
            else:
                sr = source_sample_rate or 48000
                new_sr = int(round(sr * pitch_factor))
                inv_tempo = 1.0 / pitch_factor
                a_chain.append(
                    f"asetrate={new_sr},aresample=48000,atempo={inv_tempo:.5f}"
                )
        parts.append("[0:a]" + ",".join(a_chain) + "[voice]")
    else:
        parts.append("anullsrc=r=48000:cl=stereo[voice]")

    if bgm_file and params.bgm.enabled and params.bgm.volume > 0:
        vol = round(params.bgm.volume, 3)
        parts.append(
            f"[1:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
            f"volume={vol}[bgm]"
        )
        parts.append(
            "[voice][bgm]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]"
        )
        return ";".join(parts), "[aout]"

    return ";".join(parts), "[voice]"


def pick_random_bgm(params: ProcessParams) -> Optional[str]:
    if not params.bgm.enabled or not params.bgm.directory:
        return None
    files = list_bgm_files(params.bgm.directory)
    if not files:
        return None
    return random.choice(files)["path"]


def render_segment(
    input_path: str,
    output_path: str,
    segment: SegmentSpec,
    params: ProcessParams,
    drama_title: str,
    media_info: MediaInfo,
    bgm_file: Optional[str] = None,
    stop_event: Optional[threading.Event] = None,
    on_progress: Optional[Callable[[float], None]] = None,
) -> Path:
    """Render one episode segment to MP4 using FFmpeg."""
    ffmpeg = find_ffmpeg()
    caps = check_ffmpeg_capabilities()
    encoder = _resolve_encoder(params, caps)

    v_filter = build_video_filter(params, drama_title, caps)
    a_filter, a_out_label = build_audio_filter(
        params=params,
        source_sample_rate=media_info.audio_sample_rate,
        has_source_audio=media_info.has_audio,
        bgm_file=bgm_file,
        caps=caps,
    )

    filter_complex = f"[0:v]{v_filter}[vout];{a_filter}"

    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(".tmp.mp4")

    cmd: list[str] = [
        ffmpeg,
        "-hide_banner",
        "-y",
        "-ss",
        f"{segment.start_sec:.3f}",
        "-t",
        f"{segment.duration_sec:.3f}",
        "-i",
        str(input_path),
    ]

    if bgm_file and params.bgm.enabled and params.bgm.volume > 0:
        cmd.extend(["-stream_loop", "-1", "-i", str(bgm_file)])

    v_br_k = int(round(params.video_bitrate_mbps * 1000))
    buf_k = int(round(params.bitrate_bufsize_mbps * 1000))
    max_k = int(round(max(v_br_k * 1.35, v_br_k + 800)))

    cmd.extend(["-filter_complex", filter_complex, "-map", "[vout]", "-map", a_out_label])

    if encoder == "h264_nvenc":
        cmd.extend(
            [
                "-c:v",
                "h264_nvenc",
                "-preset",
                _map_nvenc_preset(params.encode_preset),
                "-rc",
                "vbr",
                "-b:v",
                f"{v_br_k}k",
                "-maxrate",
                f"{max_k}k",
                "-bufsize",
                f"{buf_k}k",
                "-pix_fmt",
                "yuv420p",
            ]
        )
    else:
        cmd.extend(
            [
                "-c:v",
                "libx264",
                "-preset",
                params.encode_preset,
                "-b:v",
                f"{v_br_k}k",
                "-minrate",
                f"{int(v_br_k * 0.92)}k",
                "-maxrate",
                f"{max_k}k",
                "-bufsize",
                f"{buf_k}k",
                "-pix_fmt",
                "yuv420p",
            ]
        )

    cmd.extend(
        [
            "-c:a",
            "aac",
            "-b:a",
            f"{params.audio_bitrate_kbps}k",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-movflags",
            "+faststart",
            "-shortest",
            "-progress",
            "pipe:1",
            "-nostats",
            str(tmp_path),
        ]
    )

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="ignore",
        creationflags=_CREATE_NO_WINDOW,
    )

    stderr_lines: list[str] = []

    def _drain_stderr():
        assert proc.stderr is not None
        for line in proc.stderr:
            stderr_lines.append(line.rstrip())

    t_err = threading.Thread(target=_drain_stderr, daemon=True)
    t_err.start()

    try:
        assert proc.stdout is not None
        dur_us = max(1.0, segment.duration_sec * 1_000_000.0)
        for line in proc.stdout:
            if stop_event and stop_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                if tmp_path.exists():
                    tmp_path.unlink(missing_ok=True)
                raise InterruptedError("任务已被用户停止")

            line = line.strip()
            if line.startswith("out_time_us=") and on_progress:
                try:
                    val = int(line.split("=", 1)[1])
                    pct = max(0.0, min(100.0, (val / dur_us) * 100.0))
                    on_progress(pct)
                except ValueError:
                    pass

        ret = proc.wait()
        t_err.join(timeout=2)
        if ret != 0:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            tail = "\n".join(stderr_lines[-15:])
            raise RuntimeError(f"FFmpeg 编码失败 (code={ret})：\n{tail}")

        if out_path.exists():
            out_path.unlink()
        tmp_path.replace(out_path)
        if on_progress:
            on_progress(100.0)
        return out_path
    finally:
        if proc.poll() is None:
            proc.kill()
