"""FastAPI local Web UI server sharing the same core engine as the CLI."""

from __future__ import annotations

import os
import string
import subprocess
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from .. import __version__
from ..ai_renewal import run_drama_renewal, test_engine_connection
from ..config_store import ConfigStore
from ..ffmpeg_engine import check_ffmpeg_capabilities
from ..models import ProcessParams, PromptConfig
from ..pipeline import JobManager
from ..qc import run_drama_qc
from ..scanner import AUDIO_EXTS, list_bgm_files, scan_source_directory


class ScanRequest(BaseModel):
    source_dir: str
    output_root: str = ""


class StartJobRequest(BaseModel):
    source_dir: str
    selected_dramas: list[str] = []
    params: Optional[ProcessParams] = None
    force_rerenew: bool = False


class PresetRequest(BaseModel):
    preset_name: str


class EngineSaveRequest(BaseModel):
    id: Optional[str] = None
    name: str
    kind: str  # "text" or "image"
    provider_type: Optional[str] = None
    base_url: str
    model: str
    api_key: str = ""
    image_size: str = "1024x1536"
    timeout_sec: int = 120
    set_active: bool = False


class EngineActionRequest(BaseModel):
    engine_id: str


class ForbiddenSaveRequest(BaseModel):
    words: list[str]


class QCRequest(BaseModel):
    output_dir: str
    drama_name: str = ""


class RenewRequest(BaseModel):
    drama_dir: str
    drama_name: str = ""
    episode_count: int = 0


class OpenPathRequest(BaseModel):
    path: str


def create_app(store: Optional[ConfigStore] = None) -> FastAPI:
    cfg_store = store or ConfigStore()
    job_manager = JobManager(cfg_store)
    static_dir = Path(__file__).resolve().parent / "static"

    app = FastAPI(title="ShortDrama Studio", version=__version__)

    @app.get("/", response_class=HTMLResponse)
    def index():
        html_file = static_dir / "index.html"
        return HTMLResponse(html_file.read_text(encoding="utf-8"))

    @app.get("/api/doctor")
    def api_doctor():
        try:
            caps = check_ffmpeg_capabilities()
            return {"ok": True, "version": __version__, "ffmpeg": caps}
        except Exception as exc:
            return {"ok": False, "version": __version__, "error": str(exc)}

    @app.get("/api/config")
    def api_get_config():
        return {
            "ok": True,
            "version": __version__,
            "params": cfg_store.load_params().model_dump(),
            "presets": cfg_store.list_presets(),
            "engines": cfg_store.list_engines(mask_keys=True),
            "prompts": cfg_store.load_prompts().model_dump(),
            "forbidden_words": cfg_store.load_forbidden_words(),
            "app_state": cfg_store.load_app_state(),
        }

    @app.post("/api/params")
    def api_save_params(params: ProcessParams):
        saved = cfg_store.save_params(params)
        return {"ok": True, "params": saved.model_dump()}

    @app.post("/api/preset")
    def api_apply_preset(req: PresetRequest):
        try:
            saved = cfg_store.apply_preset(req.preset_name)
            return {"ok": True, "params": saved.model_dump()}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    # ---------- Directory Browser ----------
    @app.get("/api/ls")
    def api_ls(path: str = Query(default="")):
        if not path.strip():
            # List Windows drives or POSIX root
            if os.name == "nt":
                drives = [
                    f"{d}:\\"
                    for d in string.ascii_uppercase
                    if Path(f"{d}:\\").exists()
                ]
                return {
                    "ok": True,
                    "current": "",
                    "parent": "",
                    "dirs": [{"name": d, "path": d} for d in drives],
                }
            path = "/"

        target = Path(path).resolve()
        if not target.is_dir():
            raise HTTPException(status_code=400, detail=f"目录不存在：{path}")

        dirs = []
        try:
            for item in sorted(target.iterdir(), key=lambda p: p.name.lower()):
                if item.is_dir() and not item.name.startswith("$"):
                    dirs.append({"name": item.name, "path": str(item)})
        except PermissionError:
            pass

        parent = str(target.parent) if target.parent != target else ""
        return {
            "ok": True,
            "current": str(target),
            "parent": parent,
            "dirs": dirs,
        }

    @app.post("/api/open")
    def api_open_path(req: OpenPathRequest):
        p = Path(req.path)
        if not p.exists():
            raise HTTPException(status_code=404, detail=f"路径不存在：{req.path}")
        try:
            if os.name == "nt":
                os.startfile(str(p))  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", str(p)])
            return {"ok": True}
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))

    # ---------- Scan & BGM ----------
    @app.post("/api/scan")
    def api_scan(req: ScanRequest):
        try:
            dramas = scan_source_directory(req.source_dir, output_root=req.output_root)
            cfg_store.save_app_state({"last_source_dir": str(Path(req.source_dir).resolve())})
            return {
                "ok": True,
                "source_dir": str(Path(req.source_dir).resolve()),
                "dramas": [d.model_dump() for d in dramas],
            }
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/bgm/list")
    def api_bgm_list(directory: str = Query(default="")):
        files = list_bgm_files(directory)
        return {"ok": True, "files": files}

    @app.get("/api/bgm/stream")
    def api_bgm_stream(path: str = Query(...)):
        p = Path(path).resolve()
        if not p.is_file() or p.suffix.lower() not in AUDIO_EXTS:
            raise HTTPException(status_code=404, detail="音频文件不存在或格式不支持")
        return FileResponse(str(p))

    @app.get("/api/file")
    def api_preview_file(path: str = Query(...)):
        p = Path(path).resolve()
        if not p.is_file() or p.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
            raise HTTPException(status_code=404, detail="图片文件不存在")
        return FileResponse(str(p))

    # ---------- Self-Configured AI Engines ----------
    @app.get("/api/engines")
    def api_list_engines():
        return {"ok": True, **cfg_store.list_engines(mask_keys=True)}

    @app.post("/api/engines/save")
    def api_save_engine(req: EngineSaveRequest):
        if req.kind not in {"text", "image"}:
            raise HTTPException(status_code=400, detail="引擎类型必须是 text 或 image")
        prof = cfg_store.upsert_engine(
            name=req.name,
            kind=req.kind,
            base_url=req.base_url,
            model=req.model,
            api_key=req.api_key,
            provider_type=req.provider_type,
            engine_id=req.id,
            image_size=req.image_size,
            timeout_sec=req.timeout_sec,
            set_active=req.set_active,
        )
        return {
            "ok": True,
            "engine_id": prof.id,
            **cfg_store.list_engines(mask_keys=True),
        }

    @app.post("/api/engines/activate")
    def api_activate_engine(req: EngineActionRequest):
        try:
            cfg_store.set_active_engine(req.engine_id)
            return {"ok": True, **cfg_store.list_engines(mask_keys=True)}
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.post("/api/engines/test")
    def api_test_engine(req: EngineActionRequest):
        eng = cfg_store.get_engine(req.engine_id)
        if not eng:
            raise HTTPException(status_code=404, detail="引擎不存在")
        return test_engine_connection(eng)

    @app.delete("/api/engines/{engine_id}")
    def api_delete_engine(engine_id: str):
        ok = cfg_store.delete_engine(engine_id)
        if not ok:
            raise HTTPException(status_code=404, detail="引擎不存在")
        return {"ok": True, **cfg_store.list_engines(mask_keys=True)}

    # ---------- Prompts & Forbidden Words ----------
    @app.get("/api/prompts")
    def api_get_prompts():
        return {"ok": True, "prompts": cfg_store.load_prompts().model_dump()}

    @app.post("/api/prompts")
    def api_save_prompts(prompts: PromptConfig):
        saved = cfg_store.save_prompts(prompts)
        return {"ok": True, "prompts": saved.model_dump()}

    @app.post("/api/prompts/reset")
    def api_reset_prompts():
        p = cfg_store.reset_prompts()
        return {"ok": True, "prompts": p.model_dump()}

    @app.get("/api/forbidden")
    def api_get_forbidden():
        return {"ok": True, "words": cfg_store.load_forbidden_words()}

    @app.post("/api/forbidden")
    def api_save_forbidden(req: ForbiddenSaveRequest):
        words = cfg_store.save_forbidden_words(req.words)
        return {"ok": True, "words": words}

    # ---------- Job Pipeline & QC & Standalone Renewal ----------
    @app.post("/api/start")
    def api_start_job(req: StartJobRequest):
        try:
            params = req.params or cfg_store.load_params()
            cfg_store.save_params(params)
            state = job_manager.start_batch(
                source_dir=req.source_dir,
                selected_dramas=req.selected_dramas or None,
                params=params,
                force_rerenew=req.force_rerenew,
                blocking=False,
            )
            return {"ok": True, "state": state.model_dump()}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/stop")
    def api_stop_job():
        stopped = job_manager.stop()
        return {"ok": True, "stopped": stopped}

    @app.get("/api/state")
    def api_job_state():
        return {"ok": True, "state": job_manager.get_state().model_dump()}

    @app.post("/api/qc")
    def api_qc(req: QCRequest):
        try:
            report = run_drama_qc(
                req.output_dir,
                cfg_store.load_params(),
                drama_name=req.drama_name or None,
            )
            return {"ok": True, "report": report.model_dump()}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/renew")
    def api_renew(req: RenewRequest):
        try:
            p = Path(req.drama_dir).resolve()
            name = req.drama_name.strip() or p.name
            ep_count = req.episode_count
            if ep_count <= 0:
                dramas = scan_source_directory(str(p))
                ep_count = sum(d.episode_count for d in dramas) or 1
            res = run_drama_renewal(
                original_name=name,
                episode_count=ep_count,
                target_dir=str(p),
                store=cfg_store,
            )
            return {"ok": True, "result": res.model_dump()}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    return app
