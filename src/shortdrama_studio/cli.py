"""Agent-Native CLI (CLI-Anything style) for ShortDrama Studio."""

from __future__ import annotations

import json
import shlex
import sys
import webbrowser
from pathlib import Path
from typing import Any, Optional

import click
import uvicorn

from . import __version__
from .ai_renewal import run_drama_renewal, test_engine_connection
from .config_store import ConfigStore
from .ffmpeg_engine import check_ffmpeg_capabilities
from .models import PromptConfig
from .pipeline import JobManager
from .qc import run_drama_qc
from .scanner import list_bgm_files, scan_source_directory


def _emit(ctx: click.Context, data: Any, human_lines: Optional[list[str]] = None) -> None:
    as_json = bool(ctx.obj.get("json_output")) if ctx.obj else False
    if as_json:
        click.echo(json.dumps({"ok": True, "data": data}, ensure_ascii=False, indent=2))
    elif human_lines is not None:
        for line in human_lines:
            click.echo(line)
    else:
        click.echo(json.dumps(data, ensure_ascii=False, indent=2))


def _fail(ctx: click.Context, message: str, exit_code: int = 1) -> None:
    as_json = bool(ctx.obj.get("json_output")) if ctx.obj else False
    if as_json:
        click.echo(json.dumps({"ok": False, "error": message}, ensure_ascii=False, indent=2))
    else:
        click.echo(f"[ERROR] {message}", err=True)
    ctx.exit(exit_code)


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, "-V", "--version")
@click.option("--json", "json_output", is_flag=True, help="Output structured JSON for AI agents.")
@click.option("--config-dir", default="", help="Override config directory path.")
@click.pass_context
def main(ctx: click.Context, json_output: bool, config_dir: str) -> None:
    """ShortDrama Studio — Agent-Native CLI & Local Web UI for short-drama processing."""
    ctx.ensure_object(dict)
    ctx.obj["json_output"] = json_output
    ctx.obj["store"] = ConfigStore(Path(config_dir) if config_dir else None)


@main.command()
@click.pass_context
def doctor(ctx: click.Context) -> None:
    """Inspect FFmpeg, FFprobe, NVENC GPU acceleration, rubberband, and Chinese font readiness."""
    try:
        caps = check_ffmpeg_capabilities(force_refresh=True)
        store: ConfigStore = ctx.obj["store"]
        engines = store.list_engines(mask_keys=True)
        payload = {
            "version": __version__,
            "config_dir": str(store.config_dir),
            "ffmpeg": caps,
            "active_text_engine": engines["active_text_id"],
            "active_image_engine": engines["active_image_id"],
            "engine_count": len(engines["engines"]),
        }
        lines = [
            f"ShortDrama Studio v{__version__}",
            f"  Config Dir : {store.config_dir}",
            f"  FFmpeg     : {caps['ffmpeg']}",
            f"  FFprobe    : {caps['ffprobe']}",
            f"  NVENC GPU  : {'可用 (推荐)' if caps['nvenc_usable'] else '不可用 (将使用 libx264)'}",
            f"  Rubberband : {'支持' if caps['has_rubberband'] else '未启用 (自动回退 asetrate+atempo)'}",
            f"  Drawtext   : {'支持' if caps['has_drawtext'] else '不支持'}",
            f"  中文字体   : {caps['font'] or '未检测到'}",
            f"  AI 引擎数  : {len(engines['engines'])} (text={engines['active_text_id'] or '未设置'}, image={engines['active_image_id'] or '未设置'})",
        ]
        _emit(ctx, payload, lines)
    except Exception as exc:
        _fail(ctx, str(exc))


@main.command()
@click.argument("source_dir", type=click.Path(exists=True, file_okay=False))
@click.option("--output-root", default="", help="Optional custom output root directory.")
@click.pass_context
def scan(ctx: click.Context, source_dir: str, output_root: str) -> None:
    """Scan a source folder and list discovered dramas and episodes."""
    try:
        dramas = scan_source_directory(source_dir, output_root=output_root)
        data = [d.model_dump() for d in dramas]
        lines = [f"扫描目录：{Path(source_dir).resolve()}（共 {len(dramas)} 部剧）"]
        for d in dramas:
            status = "已有成品" if d.has_existing_output else "待处理"
            renewed = f" -> 焕新名: {d.existing_renewal.get('new_title')}" if d.existing_renewal else ""
            lines.append(
                f"  - {d.drama_name} | {d.episode_count} 集 | {d.total_size_mb:.1f} MB | {status}{renewed}"
            )
        _emit(ctx, {"source_dir": str(Path(source_dir).resolve()), "dramas": data}, lines)
    except Exception as exc:
        _fail(ctx, str(exc))


# ---------- Presets ----------
@main.group()
def preset() -> None:
    """List or apply built-in encoding presets."""


@preset.command("list")
@click.pass_context
def preset_list(ctx: click.Context) -> None:
    store: ConfigStore = ctx.obj["store"]
    presets = store.list_presets()
    lines = [
        f"  - {name}: {cfg['resolution']} | {cfg['video_bitrate_mbps']}Mbps | {cfg['encode_preset']} | 切口:{cfg['cut_mode']}"
        for name, cfg in presets.items()
    ]
    _emit(ctx, presets, ["内置预设列表："] + lines)


@preset.command("apply")
@click.argument("name")
@click.pass_context
def preset_apply(ctx: click.Context, name: str) -> None:
    store: ConfigStore = ctx.obj["store"]
    try:
        updated = store.apply_preset(name)
        _emit(ctx, updated.model_dump(), [f"已应用预设：{name}"])
    except Exception as exc:
        _fail(ctx, str(exc))


# ---------- Params ----------
@main.group()
def params() -> None:
    """Inspect or modify saved processing parameters."""


@params.command("show")
@click.pass_context
def params_show(ctx: click.Context) -> None:
    store: ConfigStore = ctx.obj["store"]
    p = store.load_params()
    _emit(ctx, p.model_dump())


@params.command("set")
@click.option("--resolution", type=click.Choice(["1080x1920", "720x1280"]))
@click.option("--fps", type=click.Choice(["source", "25", "30"]))
@click.option("--encoder", type=click.Choice(["auto", "libx264", "h264_nvenc"]))
@click.option("--encode-preset", type=click.Choice(["ultrafast", "veryfast", "medium"]))
@click.option("--video-bitrate", type=float)
@click.option("--audio-bitrate", type=click.Choice(["96", "128", "192"]))
@click.option("--trim-head", type=float)
@click.option("--trim-tail", type=float)
@click.option("--min-sec", type=float)
@click.option("--max-sec", type=float)
@click.option("--target-sec", type=float)
@click.option("--cut-mode", type=click.Choice(["time", "silence"]))
@click.option("--pitch", type=click.Choice(["0", "3", "4", "5", "6"]))
@click.option("--bgm-dir", type=str)
@click.option("--bgm-volume", type=float)
@click.option("--enable-bgm/--disable-bgm", default=None)
@click.option("--enable-ai/--disable-ai", default=None)
@click.option("--skip-existing/--no-skip-existing", default=None)
@click.option("--run-qc/--no-qc", default=None)
@click.option("--output-root", type=str)
@click.pass_context
def params_set(ctx: click.Context, **kwargs: Any) -> None:
    store: ConfigStore = ctx.obj["store"]
    try:
        p = store.load_params()
        if kwargs["resolution"]:
            p.resolution = kwargs["resolution"]
        if kwargs["fps"]:
            p.fps = kwargs["fps"]
        if kwargs["encoder"]:
            p.encoder = kwargs["encoder"]
        if kwargs["encode_preset"]:
            p.encode_preset = kwargs["encode_preset"]
        if kwargs["video_bitrate"] is not None:
            p.video_bitrate_mbps = kwargs["video_bitrate"]
            p.bitrate_bufsize_mbps = round(kwargs["video_bitrate"] * 2.0, 1)
        if kwargs["audio_bitrate"]:
            p.audio_bitrate_kbps = int(kwargs["audio_bitrate"])
        if kwargs["trim_head"] is not None:
            p.trim_head_sec = kwargs["trim_head"]
        if kwargs["trim_tail"] is not None:
            p.trim_tail_sec = kwargs["trim_tail"]
        if kwargs["min_sec"] is not None:
            p.min_episode_sec = kwargs["min_sec"]
        if kwargs["max_sec"] is not None:
            p.max_episode_sec = kwargs["max_sec"]
        if kwargs["target_sec"] is not None:
            p.target_episode_sec = kwargs["target_sec"]
        if kwargs["cut_mode"]:
            p.cut_mode = kwargs["cut_mode"]
        if kwargs["pitch"] is not None:
            p.pitch_shift_percent = int(kwargs["pitch"])
        if kwargs["bgm_dir"] is not None:
            p.bgm.directory = kwargs["bgm_dir"]
        if kwargs["bgm_volume"] is not None:
            p.bgm.volume = kwargs["bgm_volume"]
        if kwargs["enable_bgm"] is not None:
            p.bgm.enabled = kwargs["enable_bgm"]
        if kwargs["enable_ai"] is not None:
            p.enable_ai_renewal = kwargs["enable_ai"]
        if kwargs["skip_existing"] is not None:
            p.skip_existing = kwargs["skip_existing"]
        if kwargs["run_qc"] is not None:
            p.run_qc = kwargs["run_qc"]
        if kwargs["output_root"] is not None:
            p.output_root = kwargs["output_root"]

        saved = store.save_params(p)
        _emit(ctx, saved.model_dump(), ["处理参数已更新保存。"])
    except Exception as exc:
        _fail(ctx, str(exc))


# ---------- Self-Configured AI Engines ----------
@main.group()
def engine() -> None:
    """Manage self-configured LLM (text) and Image Generation API profiles."""


@engine.command("list")
@click.pass_context
def engine_list(ctx: click.Context) -> None:
    store: ConfigStore = ctx.obj["store"]
    data = store.list_engines(mask_keys=True)
    lines = ["已配置的 AI 引擎："]
    for e in data["engines"]:
        active = ""
        if e["id"] == data["active_text_id"] or e["id"] == data["active_image_id"]:
            active = " [当前激活]"
        lines.append(
            f"  - [{e['kind']}] {e['name']} (id={e['id']}) | {e['provider_type']} | model={e['model']} | {e['base_url']}{active}"
        )
    if not data["engines"]:
        lines.append("  (暂无引擎，可用 `shortdrama engine add` 添加)")
    _emit(ctx, data, lines)


@engine.command("add")
@click.option("--name", required=True, help="Display name for this API engine.")
@click.option("--kind", type=click.Choice(["text", "image"]), required=True, help="Engine role: text (LLM) or image (poster gen).")
@click.option("--base-url", required=True, help="OpenAI-compatible base URL, e.g. https://api.openai.com/v1")
@click.option("--model", required=True, help="Model identifier, e.g. deepseek-chat or flux-1-schnell")
@click.option("--api-key", required=True, help="API Key (stored locally only).")
@click.option("--provider-type", type=click.Choice(["openai-chat", "openai-images", "openai-chat-image"]), default=None)
@click.option("--image-size", default="1024x1536", help="Image generation size for image engines.")
@click.option("--activate", is_flag=True, help="Set as active engine immediately.")
@click.pass_context
def engine_add(
    ctx: click.Context,
    name: str,
    kind: str,
    base_url: str,
    model: str,
    api_key: str,
    provider_type: Optional[str],
    image_size: str,
    activate: bool,
) -> None:
    store: ConfigStore = ctx.obj["store"]
    try:
        prof = store.upsert_engine(
            name=name,
            kind=kind,
            base_url=base_url,
            model=model,
            api_key=api_key,
            provider_type=provider_type,
            image_size=image_size,
            set_active=activate,
        )
        out = prof.model_dump()
        out["api_key"] = "****"
        _emit(ctx, out, [f"已添加引擎：{prof.name} (id={prof.id}, kind={prof.kind})"])
    except Exception as exc:
        _fail(ctx, str(exc))


@engine.command("use")
@click.argument("engine_id")
@click.pass_context
def engine_use(ctx: click.Context, engine_id: str) -> None:
    store: ConfigStore = ctx.obj["store"]
    try:
        res = store.set_active_engine(engine_id)
        _emit(ctx, res, [f"已设为当前引擎：{engine_id}"])
    except Exception as exc:
        _fail(ctx, str(exc))


@engine.command("test")
@click.argument("engine_id")
@click.pass_context
def engine_test(ctx: click.Context, engine_id: str) -> None:
    store: ConfigStore = ctx.obj["store"]
    eng = store.get_engine(engine_id)
    if not eng:
        _fail(ctx, f"未找到引擎：{engine_id}")
        return
    res = test_engine_connection(eng)
    if res["ok"]:
        _emit(ctx, res, [f"[OK] {eng.name} ({res['latency_ms']}ms): {res['message']}"])
    else:
        if ctx.obj.get("json_output"):
            click.echo(json.dumps({"ok": False, "data": res}, ensure_ascii=False, indent=2))
            ctx.exit(1)
        else:
            _fail(ctx, f"{eng.name}: {res['message']}")


@engine.command("delete")
@click.argument("engine_id")
@click.pass_context
def engine_delete(ctx: click.Context, engine_id: str) -> None:
    store: ConfigStore = ctx.obj["store"]
    ok = store.delete_engine(engine_id)
    if not ok:
        _fail(ctx, f"未找到引擎：{engine_id}")
        return
    _emit(ctx, {"deleted": engine_id}, [f"已删除引擎：{engine_id}"])


# ---------- Prompts & Forbidden Words ----------
@main.group()
def prompt() -> None:
    """View, update, or reset AI renewal prompt templates."""


@prompt.command("show")
@click.pass_context
def prompt_show(ctx: click.Context) -> None:
    store: ConfigStore = ctx.obj["store"]
    _emit(ctx, store.load_prompts().model_dump())


@prompt.command("reset")
@click.pass_context
def prompt_reset(ctx: click.Context) -> None:
    store: ConfigStore = ctx.obj["store"]
    p = store.reset_prompts()
    _emit(ctx, p.model_dump(), ["已恢复默认提示词模板。"])


@main.command("bgm-list")
@click.argument("bgm_dir", type=click.Path(exists=True, file_okay=False))
@click.pass_context
def bgm_list_cmd(ctx: click.Context, bgm_dir: str) -> None:
    """List supported BGM audio files in a directory."""
    files = list_bgm_files(bgm_dir)
    lines = [f"BGM 目录 {bgm_dir}（共 {len(files)} 首）："] + [
        f"  - {f['name']} ({f['size_kb']} KB)" for f in files
    ]
    _emit(ctx, files, lines)


# ---------- AI Renewal Standalone ----------
@main.command()
@click.argument("drama_dir", type=click.Path(exists=True, file_okay=False))
@click.option("--drama-name", default="", help="Original drama name (defaults to folder name).")
@click.option("--episodes", default=0, type=int, help="Episode count hint.")
@click.pass_context
def renew(ctx: click.Context, drama_dir: str, drama_name: str, episodes: int) -> None:
    """Run AI renewal (new title, synopsis, AI poster + typography) for one drama folder."""
    store: ConfigStore = ctx.obj["store"]
    p = Path(drama_dir).resolve()
    name = drama_name.strip() or p.name
    ep_count = episodes
    if ep_count <= 0:
        dramas = scan_source_directory(str(p))
        ep_count = sum(d.episode_count for d in dramas) or 1
    try:
        res = run_drama_renewal(
            original_name=name,
            episode_count=ep_count,
            target_dir=str(p),
            store=store,
            on_log=None if ctx.obj.get("json_output") else click.echo,
        )
        _emit(
            ctx,
            res.model_dump(),
            [
                f"焕新完成：{res.original_name} -> {res.new_title}",
                f"海报文件：{res.poster_path}",
                f"简介：{res.synopsis}",
            ],
        )
    except Exception as exc:
        _fail(ctx, str(exc))


# ---------- Batch Process ----------
@main.command()
@click.argument("source_dir", type=click.Path(exists=True, file_okay=False))
@click.option("--drama", "dramas", multiple=True, help="Process only specified drama name(s); repeatable.")
@click.option("--output-root", default=None, help="Override output root directory.")
@click.option("--resolution", type=click.Choice(["1080x1920", "720x1280"]), default=None)
@click.option("--encoder", type=click.Choice(["auto", "libx264", "h264_nvenc"]), default=None)
@click.option("--cut-mode", type=click.Choice(["time", "silence"]), default=None)
@click.option("--pitch", type=click.Choice(["0", "3", "4", "5", "6"]), default=None)
@click.option("--bgm-dir", default=None, help="Enable BGM overlay from this folder.")
@click.option("--bgm-volume", type=float, default=None)
@click.option("--ai-renew/--no-ai-renew", default=None, help="Enable or disable AI renewal before splitting.")
@click.option("--rerenew", is_flag=True, help="Force regenerating AI renewal even if renewal.json exists.")
@click.option("--no-skip", is_flag=True, help="Overwrite existing rendered drama outputs.")
@click.option("--no-qc", is_flag=True, help="Skip automated ffprobe QC check.")
@click.pass_context
def process(
    ctx: click.Context,
    source_dir: str,
    dramas: tuple[str, ...],
    output_root: Optional[str],
    resolution: Optional[str],
    encoder: Optional[str],
    cut_mode: Optional[str],
    pitch: Optional[str],
    bgm_dir: Optional[str],
    bgm_volume: Optional[float],
    ai_renew: Optional[bool],
    rerenew: bool,
    no_skip: bool,
    no_qc: bool,
) -> None:
    """Batch process short dramas: trim, split, differentiate, watermark, optional AI renew & QC."""
    store: ConfigStore = ctx.obj["store"]
    p = store.load_params()
    if output_root is not None:
        p.output_root = output_root
    if resolution is not None:
        p.resolution = resolution
    if encoder is not None:
        p.encoder = encoder
    if cut_mode is not None:
        p.cut_mode = cut_mode
    if pitch is not None:
        p.pitch_shift_percent = int(pitch)
    if bgm_dir is not None:
        p.bgm.enabled = True
        p.bgm.directory = bgm_dir
    if bgm_volume is not None:
        p.bgm.volume = bgm_volume
    if ai_renew is not None:
        p.enable_ai_renewal = ai_renew
    if no_skip:
        p.skip_existing = False
    if no_qc:
        p.run_qc = False

    jm = JobManager(store)
    try:
        state = jm.start_batch(
            source_dir=source_dir,
            selected_dramas=list(dramas) if dramas else None,
            params=p,
            force_rerenew=rerenew,
            blocking=True,
        )
        if state.last_error:
            _fail(ctx, state.last_error)
            return

        lines = [
            f"批处理完成：{state.dramas_done}/{state.dramas_total} 部剧 | 状态: {state.current_stage}"
        ]
        for r in state.results:
            qc_s = ""
            if r.get("qc"):
                qc_s = f" | QC {r['qc']['passed_count']}/{r['qc']['total_episodes']} 通过"
            skip_s = " (已跳过)" if r.get("skipped") else ""
            lines.append(
                f"  - {r['drama_name']} -> {r['effective_title']} | {r['output_episodes']} 集{skip_s}{qc_s} | {r['output_dir']}"
            )
        _emit(ctx, state.model_dump(), lines)
    except Exception as exc:
        _fail(ctx, str(exc))


# ---------- Automated QC ----------
@main.command()
@click.argument("output_dir", type=click.Path(exists=True, file_okay=False))
@click.option("--drama-name", default="", help="Optional display name.")
@click.pass_context
def qc(ctx: click.Context, output_dir: str, drama_name: str) -> None:
    """Run automated ffprobe quality-control checks on a rendered drama folder."""
    store: ConfigStore = ctx.obj["store"]
    try:
        report = run_drama_qc(output_dir, store.load_params(), drama_name=drama_name or None)
        lines = [
            f"质检报告：{report.drama_name} | 通过 {report.passed_count}/{report.total_episodes} | {'全部达标' if report.all_passed else '存在异常'}"
        ]
        for ep in report.episodes:
            tag = "PASS" if ep.passed else "FAIL"
            issue_str = f" -> {'; '.join(ep.issues)}" if ep.issues else ""
            lines.append(
                f"  [{tag}] {ep.filename} | {ep.duration_sec}s | {ep.width}x{ep.height} | V:{ep.video_bitrate_mbps}M | A:{ep.audio_bitrate_kbps}k{issue_str}"
            )
        _emit(ctx, report.model_dump(), lines)
    except Exception as exc:
        _fail(ctx, str(exc))


# ---------- Web UI Server ----------
@main.command()
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", default=8765, show_default=True, type=int)
@click.option("--open-browser/--no-open-browser", default=True, help="Automatically open the Web UI in default browser.")
@click.pass_context
def serve(ctx: click.Context, host: str, port: int, open_browser: bool) -> None:
    """Launch the local FastAPI Web UI server."""
    from .web.app import create_app

    store: ConfigStore = ctx.obj["store"]
    app = create_app(store=store)
    url = f"http://{host}:{port}"
    click.echo(f"ShortDrama Studio Web UI 已启动：{url}")
    if open_browser:
        webbrowser.open(url)
    uvicorn.run(app, host=host, port=port, log_level="warning")


# ---------- Interactive REPL (CLI-Anything convention) ----------
@main.command()
@click.pass_context
def repl(ctx: click.Context) -> None:
    """Start an interactive CLI-Anything style REPL session."""
    click.echo(f"ShortDrama Studio REPL v{__version__}（输入 help 查看命令，exit 退出）")
    while True:
        try:
            raw = click.prompt("shortdrama", prompt_suffix="> ", default="", show_default=False).strip()
        except (EOFError, KeyboardInterrupt):
            click.echo("\nBye.")
            break
        if not raw:
            continue
        if raw.lower() in {"exit", "quit", "q"}:
            break
        if raw.lower() == "help":
            args = ["--help"]
        else:
            args = shlex.split(raw)
        try:
            main.main(args=args, prog_name="shortdrama", standalone_mode=False)
        except SystemExit:
            pass
        except Exception as exc:
            click.echo(f"[ERROR] {exc}", err=True)


if __name__ == "__main__":
    main()
