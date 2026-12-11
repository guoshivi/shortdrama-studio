"""Real FFmpeg End-to-End tests for CLI (--json), pipeline rendering, QC, and FastAPI Web endpoints."""

import json
import subprocess
from pathlib import Path

from click.testing import CliRunner
from fastapi.testclient import TestClient

from shortdrama_studio.cli import main as cli_main
from shortdrama_studio.config_store import ConfigStore
from shortdrama_studio.ffmpeg_engine import probe_media
from shortdrama_studio.paths import find_ffmpeg
from shortdrama_studio.web.app import create_app


def _generate_synthetic_video(out_path: Path, duration_sec: int = 12) -> None:
    """Create a real vertical MP4 with video + 440Hz audio tone using FFmpeg."""
    ffmpeg = find_ffmpeg()
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size=720x1280:rate=25:duration={duration_sec}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:sample_rate=48000:duration={duration_sec}",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        str(out_path),
    ]
    subprocess.run(cmd, check=True)


def _generate_synthetic_bgm(out_path: Path, duration_sec: int = 6) -> None:
    ffmpeg = find_ffmpeg()
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=220:sample_rate=48000:duration={duration_sec}",
        "-c:a",
        "libmp3lame",
        "-b:a",
        "128k",
        str(out_path),
    ]
    subprocess.run(cmd, check=True)


def test_real_ffmpeg_cli_e2e_with_diff_and_qc(tmp_path: Path):
    cfg_dir = tmp_path / "cfg"
    src_root = tmp_path / "source"
    drama_dir = src_root / "云梦测试"
    drama_dir.mkdir(parents=True)
    bgm_dir = tmp_path / "bgm"
    bgm_dir.mkdir()
    out_root = tmp_path / "output"

    _generate_synthetic_video(drama_dir / "云梦测试-第1集.mp4", duration_sec=16)
    _generate_synthetic_bgm(bgm_dir / "theme.mp3", duration_sec=5)

    runner = CliRunner()

    # 1. Configure fast test parameters (short segment bounds so 16s splits cleanly or passes QC)
    res_set = runner.invoke(
        cli_main,
        [
            "--json",
            "--config-dir",
            str(cfg_dir),
            "params",
            "set",
            "--resolution",
            "720x1280",
            "--fps",
            "25",
            "--video-bitrate",
            "2.0",
            "--audio-bitrate",
            "128",
            "--trim-head",
            "1.0",
            "--trim-tail",
            "1.0",
            "--min-sec",
            "10",
            "--max-sec",
            "25",
            "--target-sec",
            "14",
            "--cut-mode",
            "time",
            "--pitch",
            "3",
            "--bgm-dir",
            str(bgm_dir),
            "--bgm-volume",
            "0.2",
            "--enable-bgm",
        ],
    )
    assert res_set.exit_code == 0, res_set.output
    assert json.loads(res_set.output)["ok"] is True

    # 2. Scan via CLI --json
    res_scan = runner.invoke(
        cli_main, ["--json", "--config-dir", str(cfg_dir), "scan", str(src_root)]
    )
    assert res_scan.exit_code == 0, res_scan.output
    scan_data = json.loads(res_scan.output)
    assert scan_data["ok"] is True
    assert len(scan_data["data"]["dramas"]) == 1

    # 3. Process via CLI --json (real FFmpeg render: trim + crop/scale + drawtext watermark + pitch + BGM + QC)
    res_proc = runner.invoke(
        cli_main,
        [
            "--json",
            "--config-dir",
            str(cfg_dir),
            "process",
            str(src_root),
            "--output-root",
            str(out_root),
            "--no-skip",
        ],
    )
    assert res_proc.exit_code == 0, res_proc.output
    proc_data = json.loads(res_proc.output)
    assert proc_data["ok"] is True
    job = proc_data["data"]
    assert job["current_stage"] == "completed"
    assert len(job["results"]) == 1

    out_ep = out_root / "云梦测试" / "云梦测试-第1集.mp4"
    assert out_ep.is_file()
    info = probe_media(str(out_ep))
    assert info.width == 720 and info.height == 1280
    assert 12.5 <= info.duration_sec <= 15.5
    assert info.has_audio is True

    # 4. Standalone QC CLI check
    res_qc = runner.invoke(
        cli_main,
        ["--json", "--config-dir", str(cfg_dir), "qc", str(out_root / "云梦测试")],
    )
    assert res_qc.exit_code == 0, res_qc.output
    qc_json = json.loads(res_qc.output)
    assert qc_json["ok"] is True
    assert qc_json["data"]["total_episodes"] == 1


def test_fastapi_web_endpoints(tmp_path: Path):
    store = ConfigStore(tmp_path / "web_cfg")
    app = create_app(store=store)
    client = TestClient(app)

    r_root = client.get("/")
    assert r_root.status_code == 200
    assert "ShortDrama Studio" in r_root.text

    r_doc = client.get("/api/doctor")
    assert r_doc.status_code == 200
    assert r_doc.json()["ok"] is True

    r_cfg = client.get("/api/config")
    assert r_cfg.status_code == 200
    assert "presets" in r_cfg.json()

    # Save & list self-configured engine via Web API
    r_eng = client.post(
        "/api/engines/save",
        json={
            "name": "测试文字模型",
            "kind": "text",
            "base_url": "https://api.example.com/v1",
            "model": "gpt-4o-mini",
            "api_key": "sk-demo-key",
            "set_active": True,
        },
    )
    assert r_eng.status_code == 200
    eid = r_eng.json()["engine_id"]
    assert r_eng.json()["active_text_id"] == eid

    r_del = client.delete(f"/api/engines/{eid}")
    assert r_del.status_code == 200
    assert r_del.json()["active_text_id"] == ""
