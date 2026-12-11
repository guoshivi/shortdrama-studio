"""Per-episode automated quality control (QC) using ffprobe."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from .ffmpeg_engine import probe_media
from .models import ProcessParams, QCEpisodeResult, QCReport


def inspect_episode(
    video_path: str,
    params: ProcessParams,
    bitrate_tolerance_ratio: float = 0.85,
) -> QCEpisodeResult:
    """Validate one output MP4 against platform hard specs."""
    p = Path(video_path)
    issues: list[str] = []

    try:
        info = probe_media(str(p))
    except Exception as exc:
        return QCEpisodeResult(
            filename=p.name,
            path=str(p),
            passed=False,
            issues=[f"无法解析视频流: {exc}"],
        )

    expected_w, expected_h = (int(x) for x in params.resolution.split("x"))
    v_mbps = round(info.video_bitrate_bps / 1_000_000.0, 2)
    a_kbps = round(info.audio_bitrate_bps / 1_000.0, 1)

    # Duration bounds (allow slight 1.5s encoder GOP tolerance)
    if info.duration_sec < max(5.0, params.min_episode_sec - 1.5):
        issues.append(
            f"时长过短: {info.duration_sec:.1f}s < {params.min_episode_sec:.0f}s"
        )
    if info.duration_sec > params.max_episode_sec + 1.5:
        issues.append(
            f"时长过长: {info.duration_sec:.1f}s > {params.max_episode_sec:.0f}s"
        )

    # Resolution
    if info.width != expected_w or info.height != expected_h:
        issues.append(
            f"分辨率不符: {info.width}x{info.height} != {expected_w}x{expected_h}"
        )

    # Video bitrate
    min_v_mbps = round(params.video_bitrate_mbps * bitrate_tolerance_ratio, 2)
    if v_mbps < min_v_mbps:
        issues.append(
            f"视频码率偏低: {v_mbps:.2f}Mbps < {min_v_mbps:.2f}Mbps"
        )

    # Audio stream & bitrate
    if not info.has_audio:
        issues.append("缺少音频轨")
    elif a_kbps < params.audio_bitrate_kbps * 0.75:
        issues.append(
            f"音频码率偏低: {a_kbps:.0f}kbps < {params.audio_bitrate_kbps}kbps"
        )

    return QCEpisodeResult(
        filename=p.name,
        path=str(p),
        duration_sec=round(info.duration_sec, 2),
        width=info.width,
        height=info.height,
        video_bitrate_mbps=v_mbps,
        audio_bitrate_kbps=a_kbps,
        fps=info.fps,
        passed=len(issues) == 0,
        issues=issues,
    )


def run_drama_qc(
    output_dir: str,
    params: ProcessParams,
    drama_name: Optional[str] = None,
) -> QCReport:
    """Run per-episode QC on all MP4 files inside a drama output folder."""
    out_path = Path(output_dir).resolve()
    if not out_path.is_dir():
        raise FileNotFoundError(f"成品目录不存在：{output_dir}")

    mp4s = sorted(
        [f for f in out_path.iterdir() if f.is_file() and f.suffix.lower() == ".mp4"],
        key=lambda p: p.name,
    )
    results = [inspect_episode(str(f), params) for f in mp4s]
    passed = sum(1 for r in results if r.passed)
    failed = len(results) - passed

    return QCReport(
        drama_name=drama_name or out_path.name,
        output_dir=str(out_path),
        total_episodes=len(results),
        passed_count=passed,
        failed_count=failed,
        all_passed=(len(results) > 0 and failed == 0),
        episodes=results,
    )
