"""Source directory scanner for dramas, episodes, existing outputs, and BGM files."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

from .models import DramaInfo, EpisodeFile

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".ts", ".flv", ".m4v", ".webm"}
AUDIO_EXTS = {".mp3", ".m4a", ".wav", ".flac", ".ogg", ".aac"}

# Patterns to extract drama name and episode index from filenames like:
#   云梦县-第1集.mp4, 云梦县_第02集.mp4, 第3集.mp4, EP04.mp4, 05.mp4
EPISODE_PATTERNS = [
    re.compile(r"^(?P<title>.+?)[-_—\s]+第\s*(?P<num>\d+)\s*[集话期]$"),
    re.compile(r"^(?P<title>.+?)第\s*(?P<num>\d+)\s*[集话期]$"),
    re.compile(r"^第\s*(?P<num>\d+)\s*[集话期]$"),
    re.compile(r"^(?P<title>.+?)[-_—\s]+(?:EP|E|ep|e)\s*(?P<num>\d+)$"),
    re.compile(r"^(?:EP|E|ep|e)\s*(?P<num>\d+)$"),
    re.compile(r"^(?P<title>.+?)[-_—\s]+(?P<num>\d{1,4})$"),
    re.compile(r"^(?P<num>\d{1,4})$"),
]


def parse_episode_filename(filename: str, fallback_drama: str) -> tuple[str, int]:
    """Extract (drama_name, episode_index) from a video filename."""
    stem = Path(filename).stem.strip()
    for pat in EPISODE_PATTERNS:
        m = pat.match(stem)
        if m:
            num = int(m.group("num"))
            title = m.groupdict().get("title")
            drama = title.strip(" -_—") if title and title.strip(" -_—") else fallback_drama
            return drama, num
    # Fallback: search for any number in filename
    nums = re.findall(r"\d+", stem)
    idx = int(nums[-1]) if nums else 999999
    return fallback_drama, idx


def _load_renewal_meta(folder: Path) -> Optional[dict]:
    meta_file = folder / "renewal.json"
    if meta_file.is_file():
        try:
            return json.loads(meta_file.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None


def _detect_existing_output(
    drama_name: str,
    source_root: Path,
    output_root: Optional[Path] = None,
    renewal_meta: Optional[dict] = None,
) -> tuple[bool, str]:
    """Check whether rendered output episodes already exist for a drama."""
    base_out = output_root if output_root else (source_root / "_成品输出")
    candidate_names = [drama_name]
    if renewal_meta and renewal_meta.get("new_title"):
        candidate_names.insert(0, str(renewal_meta["new_title"]))

    for name in candidate_names:
        cand = base_out / name
        if cand.is_dir():
            mp4s = [p for p in cand.iterdir() if p.is_file() and p.suffix.lower() == ".mp4"]
            if mp4s:
                return True, str(cand)
    return False, ""


def scan_source_directory(
    source_dir: str,
    output_root: str = "",
) -> list[DramaInfo]:
    """Scan a directory containing drama subfolders or direct episode files.

    Layout A (Recommended):
        source_dir/
            云梦县/
                云梦县-第1集.mp4
                云梦县-第2集.mp4
            霸总归来/
                霸总归来-第1集.mp4

    Layout B (Single drama folder or flat folder):
        source_dir/
            云梦县-第1集.mp4
            云梦县-第2集.mp4
    """
    root = Path(source_dir).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"源目录不存在：{source_dir}")

    out_root_path = Path(output_root).resolve() if output_root.strip() else None
    dramas: list[DramaInfo] = []

    # 1. Check immediate subdirectories (ignore hidden/output dirs)
    subdirs = sorted(
        [
            d
            for d in root.iterdir()
            if d.is_dir()
            and not d.name.startswith(".")
            and not d.name.startswith("_成品")
            and d.name not in {"_output", "output", "成品"}
        ],
        key=lambda p: p.name,
    )

    for sub in subdirs:
        videos = [
            f for f in sub.iterdir() if f.is_file() and f.suffix.lower() in VIDEO_EXTS
        ]
        if not videos:
            continue

        episodes: list[EpisodeFile] = []
        for vf in videos:
            _, idx = parse_episode_filename(vf.name, fallback_drama=sub.name)
            episodes.append(
                EpisodeFile(
                    path=str(vf),
                    filename=vf.name,
                    episode_index=idx,
                    size_bytes=vf.stat().st_size,
                )
            )
        episodes.sort(key=lambda e: (e.episode_index, e.filename))
        total_mb = round(sum(e.size_bytes for e in episodes) / (1024 * 1024), 2)
        renewal_meta = _load_renewal_meta(sub)
        has_out, out_dir = _detect_existing_output(
            sub.name, root, out_root_path, renewal_meta
        )
        dramas.append(
            DramaInfo(
                drama_name=sub.name,
                source_dir=str(sub),
                episodes=episodes,
                episode_count=len(episodes),
                total_size_mb=total_mb,
                has_existing_output=has_out,
                existing_output_dir=out_dir,
                existing_renewal=renewal_meta,
            )
        )

    # 2. Check direct video files in root (group by parsed drama name)
    direct_videos = [
        f for f in root.iterdir() if f.is_file() and f.suffix.lower() in VIDEO_EXTS
    ]
    if direct_videos:
        grouped: dict[str, list[EpisodeFile]] = {}
        for vf in direct_videos:
            dname, idx = parse_episode_filename(vf.name, fallback_drama=root.name)
            grouped.setdefault(dname, []).append(
                EpisodeFile(
                    path=str(vf),
                    filename=vf.name,
                    episode_index=idx,
                    size_bytes=vf.stat().st_size,
                )
            )
        for dname, eps in sorted(grouped.items()):
            eps.sort(key=lambda e: (e.episode_index, e.filename))
            total_mb = round(sum(e.size_bytes for e in eps) / (1024 * 1024), 2)
            renewal_meta = _load_renewal_meta(root)
            has_out, out_dir = _detect_existing_output(
                dname, root, out_root_path, renewal_meta
            )
            dramas.append(
                DramaInfo(
                    drama_name=dname,
                    source_dir=str(root),
                    episodes=eps,
                    episode_count=len(eps),
                    total_size_mb=total_mb,
                    has_existing_output=has_out,
                    existing_output_dir=out_dir,
                    existing_renewal=renewal_meta,
                )
            )

    return dramas


def list_bgm_files(bgm_dir: str) -> list[dict]:
    """List supported BGM audio files in a directory."""
    if not bgm_dir or not Path(bgm_dir).is_dir():
        return []
    root = Path(bgm_dir).resolve()
    files = sorted(
        [f for f in root.iterdir() if f.is_file() and f.suffix.lower() in AUDIO_EXTS],
        key=lambda p: p.name.lower(),
    )
    return [
        {
            "name": f.name,
            "path": str(f),
            "size_kb": round(f.stat().st_size / 1024, 1),
        }
        for f in files
    ]
