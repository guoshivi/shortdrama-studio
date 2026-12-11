"""Batch processing pipeline and thread-safe JobManager shared by CLI and Web UI."""

from __future__ import annotations

import json
import shutil
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from .ai_renewal import run_drama_renewal
from .config_store import ConfigStore
from .ffmpeg_engine import (
    detect_silence_points,
    pick_random_bgm,
    plan_segments,
    probe_media,
    render_segment,
)
from .models import DramaInfo, JobLogEntry, JobState, ProcessParams, QCReport, RenewalResult
from .qc import run_drama_qc
from .scanner import scan_source_directory


def _now_str() -> str:
    return datetime.now().strftime("%H:%M:%S")


def resolve_output_dir(
    drama: DramaInfo,
    source_root: Path,
    params: ProcessParams,
    effective_title: str,
) -> Path:
    base = Path(params.output_root).resolve() if params.output_root.strip() else (source_root / "_成品输出")
    return base / effective_title


def process_single_drama(
    drama: DramaInfo,
    source_root: Path,
    params: ProcessParams,
    store: ConfigStore,
    force_rerenew: bool = False,
    stop_event: Optional[threading.Event] = None,
    on_log: Optional[Callable[[str, str], None]] = None,
    on_stage: Optional[Callable[[str, str], None]] = None,
    on_episode_done: Optional[Callable[[], None]] = None,
) -> dict:
    """Process one drama: optional AI renewal -> FFmpeg split/render -> optional QC."""
    log = on_log or (lambda _lvl, _msg: None)
    stage = on_stage or (lambda _s, _ep: None)

    effective_title = drama.drama_name
    renewal_info: Optional[dict] = None
    source_folder = Path(drama.source_dir)

    # 1. AI Renewal (optional)
    if params.enable_ai_renewal:
        stage("ai_renewal", "")
        meta_path = source_folder / "renewal.json"
        if meta_path.is_file() and not force_rerenew:
            try:
                renewal_info = json.loads(meta_path.read_text(encoding="utf-8"))
                effective_title = renewal_info.get("new_title") or drama.drama_name
                log("INFO", f"[{drama.drama_name}] 复用已有焕新结果 → 「{effective_title}」")
            except Exception:
                renewal_info = None

        if renewal_info is None:
            res: RenewalResult = run_drama_renewal(
                original_name=drama.drama_name,
                episode_count=drama.episode_count,
                target_dir=str(source_folder),
                store=store,
                on_log=lambda m: log("INFO", f"[{drama.drama_name}] {m}"),
            )
            renewal_info = res.model_dump()
            effective_title = res.new_title

    out_dir = resolve_output_dir(drama, source_root, params, effective_title)

    # Check skip_existing
    if params.skip_existing and out_dir.is_dir():
        existing_mp4s = [p for p in out_dir.iterdir() if p.is_file() and p.suffix.lower() == ".mp4"]
        if existing_mp4s:
            log("WARN", f"[{effective_title}] 检测到已有成品 ({len(existing_mp4s)} 集)，按配置跳过")
            for _ in drama.episodes:
                if on_episode_done:
                    on_episode_done()
            return {
                "drama_name": drama.drama_name,
                "effective_title": effective_title,
                "output_dir": str(out_dir),
                "skipped": True,
                "output_episodes": len(existing_mp4s),
                "renewal": renewal_info,
                "qc": None,
            }

    out_dir.mkdir(parents=True, exist_ok=True)

    # Copy renewal poster & text summary into output folder if available
    if renewal_info:
        for key in ("poster_path", "metadata_path"):
            src_file = renewal_info.get(key)
            if src_file and Path(src_file).is_file():
                dst = out_dir / Path(src_file).name
                if Path(src_file).resolve() != dst.resolve():
                    shutil.copy2(src_file, dst)
        txt_src = source_folder / "剧名与简介.txt"
        if txt_src.is_file():
            dst_txt = out_dir / txt_src.name
            if txt_src.resolve() != dst_txt.resolve():
                shutil.copy2(txt_src, dst_txt)

    # Pick one BGM track for the entire drama (consistent tone across episodes)
    bgm_file = pick_random_bgm(params)
    if bgm_file:
        log("INFO", f"[{effective_title}] 本剧随机匹配 BGM：{Path(bgm_file).name} (音量 {params.bgm.volume})")

    # 2. Video segmentation & rendering
    stage("rendering", "")
    out_ep_counter = 1
    rendered_files: list[str] = []

    for src_ep in drama.episodes:
        if stop_event and stop_event.is_set():
            raise InterruptedError("任务已被用户停止")

        stage("rendering", src_ep.filename)
        media = probe_media(src_ep.path)
        silences: list[float] = []
        if params.cut_mode == "silence" and media.has_audio and media.duration_sec > params.max_episode_sec:
            log("INFO", f"[{effective_title}] 分析静音切点：{src_ep.filename}")
            silences = detect_silence_points(
                src_ep.path,
                noise_db=params.silence_noise_db,
                min_duration=params.silence_min_duration,
            )

        segments = plan_segments(
            total_duration=media.duration_sec,
            trim_head_sec=params.trim_head_sec,
            trim_tail_sec=params.trim_tail_sec,
            min_sec=params.min_episode_sec,
            max_sec=params.max_episode_sec,
            target_sec=params.target_episode_sec,
            cut_mode=params.cut_mode,
            silence_points=silences,
        )

        if not segments:
            log("WARN", f"[{effective_title}] 跳过空视频：{src_ep.filename}")
            if on_episode_done:
                on_episode_done()
            continue

        log(
            "INFO",
            f"[{effective_title}] {src_ep.filename} ({media.duration_sec:.1f}s) → 切分为 {len(segments)} 集",
        )

        for seg in segments:
            if stop_event and stop_event.is_set():
                raise InterruptedError("任务已被用户停止")
            out_name = f"{effective_title}-第{out_ep_counter}集.mp4"
            out_file = out_dir / out_name
            stage("rendering", out_name)
            render_segment(
                input_path=src_ep.path,
                output_path=str(out_file),
                segment=seg,
                params=params,
                drama_title=effective_title,
                media_info=media,
                bgm_file=bgm_file,
                stop_event=stop_event,
            )
            rendered_files.append(str(out_file))
            log(
                "SUCCESS",
                f"[{effective_title}] 已输出 {out_name} ({seg.start_sec:.1f}s~{seg.end_sec:.1f}s, {seg.duration_sec:.1f}s)",
            )
            out_ep_counter += 1

        if on_episode_done:
            on_episode_done()

    # 3. Automated per-episode QC
    qc_report: Optional[dict] = None
    if params.run_qc and rendered_files:
        stage("qc", effective_title)
        log("INFO", f"[{effective_title}] 正在逐集自检 ({len(rendered_files)} 集)...")
        report: QCReport = run_drama_qc(str(out_dir), params, drama_name=effective_title)
        qc_report = report.model_dump()
        if report.all_passed:
            log("SUCCESS", f"[{effective_title}] 自检全部通过 ({report.passed_count}/{report.total_episodes})")
        else:
            log(
                "WARN",
                f"[{effective_title}] 自检发现 {report.failed_count} 集不达标 ({report.passed_count}/{report.total_episodes} 通过)",
            )

    return {
        "drama_name": drama.drama_name,
        "effective_title": effective_title,
        "output_dir": str(out_dir),
        "skipped": False,
        "output_episodes": len(rendered_files),
        "bgm": Path(bgm_file).name if bgm_file else "",
        "renewal": renewal_info,
        "qc": qc_report,
    }


class JobManager:
    """Thread-safe batch job controller for Web UI and CLI."""

    def __init__(self, store: ConfigStore):
        self.store = store
        self._lock = threading.Lock()
        self._state = JobState()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def get_state(self) -> JobState:
        with self._lock:
            return self._state.model_copy(deep=True)

    def _append_log(self, level: str, message: str) -> None:
        with self._lock:
            self._state.logs.append(
                JobLogEntry(timestamp=_now_str(), level=level, message=message)
            )
            if len(self._state.logs) > 400:
                self._state.logs = self._state.logs[-400:]

    def stop(self) -> bool:
        with self._lock:
            if not self._state.running:
                return False
            self._state.stop_requested = True
            self._stop_event.set()
        self._append_log("WARN", "已收到停止指令，正在安全中止当前编码任务...")
        return True

    def start_batch(
        self,
        source_dir: str,
        selected_dramas: Optional[list[str]] = None,
        params: Optional[ProcessParams] = None,
        force_rerenew: bool = False,
        blocking: bool = False,
    ) -> JobState:
        with self._lock:
            if self._state.running:
                raise RuntimeError("当前已有批处理任务正在运行，请等待完成或先停止。")

        run_params = params or self.store.load_params()
        all_dramas = scan_source_directory(source_dir, output_root=run_params.output_root)
        if selected_dramas:
            wanted = set(selected_dramas)
            dramas = [d for d in all_dramas if d.drama_name in wanted]
        else:
            dramas = all_dramas

        if not dramas:
            raise ValueError("未找到可处理的短剧目录或视频文件。")

        total_eps = sum(d.episode_count for d in dramas)
        source_root = Path(source_dir).resolve()

        with self._lock:
            self._stop_event.clear()
            self._state = JobState(
                running=True,
                stop_requested=False,
                current_stage="starting",
                dramas_total=len(dramas),
                dramas_done=0,
                episodes_total=total_eps,
                episodes_done=0,
                progress_percent=0.0,
                started_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                finished_at="",
                last_error="",
                results=[],
                logs=[],
            )

        self._append_log(
            "INFO",
            f"批处理启动：共 {len(dramas)} 部剧 / {total_eps} 个源视频 | 分辨率 {run_params.resolution} | 码率 {run_params.video_bitrate_mbps}M",
        )

        def _worker():
            try:
                for drama in dramas:
                    if self._stop_event.is_set():
                        raise InterruptedError("任务已被用户停止")

                    with self._lock:
                        self._state.current_drama = drama.drama_name

                    def _on_stage(st: str, ep: str):
                        with self._lock:
                            self._state.current_stage = st
                            self._state.current_episode = ep

                    def _on_ep_done():
                        with self._lock:
                            self._state.episodes_done += 1
                            if self._state.episodes_total > 0:
                                self._state.progress_percent = round(
                                    min(100.0, self._state.episodes_done / self._state.episodes_total * 100.0),
                                    1,
                                )

                    res = process_single_drama(
                        drama=drama,
                        source_root=source_root,
                        params=run_params,
                        store=self.store,
                        force_rerenew=force_rerenew,
                        stop_event=self._stop_event,
                        on_log=self._append_log,
                        on_stage=_on_stage,
                        on_episode_done=_on_ep_done,
                    )
                    with self._lock:
                        self._state.results.append(res)
                        self._state.dramas_done += 1

                with self._lock:
                    self._state.progress_percent = 100.0
                    self._state.current_stage = "completed"
                self._append_log("SUCCESS", "全部选中剧集处理完成！")
            except InterruptedError:
                with self._lock:
                    self._state.current_stage = "stopped"
                self._append_log("WARN", "批处理任务已停止。")
            except Exception as exc:
                with self._lock:
                    self._state.current_stage = "error"
                    self._state.last_error = str(exc)
                self._append_log("ERROR", f"处理出错：{exc}")
            finally:
                with self._lock:
                    self._state.running = False
                    self._state.finished_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        if blocking:
            _worker()
            return self.get_state()

        self._thread = threading.Thread(target=_worker, daemon=True)
        self._thread.start()
        return self.get_state()
