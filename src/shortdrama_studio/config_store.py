"""Persistent JSON configuration storage for params, engines, prompts, and forbidden words."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Optional

from .models import EngineProfile, ProcessParams, PromptConfig
from .paths import get_config_dir


PRESETS: dict[str, dict] = {
    "平台标准(1080P)": {
        "preset_name": "平台标准(1080P)",
        "resolution": "1080x1920",
        "fps": "source",
        "encode_preset": "veryfast",
        "video_bitrate_mbps": 6.5,
        "bitrate_bufsize_mbps": 13.0,
        "audio_bitrate_kbps": 128,
        "trim_head_sec": 3.5,
        "trim_tail_sec": 4.5,
        "min_episode_sec": 45.0,
        "max_episode_sec": 91.0,
        "target_episode_sec": 72.0,
        "cut_mode": "silence",
    },
    "极速批量(1080P)": {
        "preset_name": "极速批量(1080P)",
        "resolution": "1080x1920",
        "fps": "30",
        "encode_preset": "ultrafast",
        "video_bitrate_mbps": 6.4,
        "bitrate_bufsize_mbps": 12.8,
        "audio_bitrate_kbps": 128,
        "trim_head_sec": 3.5,
        "trim_tail_sec": 4.5,
        "min_episode_sec": 45.0,
        "max_episode_sec": 91.0,
        "target_episode_sec": 75.0,
        "cut_mode": "time",
    },
    "轻量化分发(720P)": {
        "preset_name": "轻量化分发(720P)",
        "resolution": "720x1280",
        "fps": "25",
        "encode_preset": "veryfast",
        "video_bitrate_mbps": 3.8,
        "bitrate_bufsize_mbps": 7.6,
        "audio_bitrate_kbps": 96,
        "trim_head_sec": 3.5,
        "trim_tail_sec": 4.5,
        "min_episode_sec": 45.0,
        "max_episode_sec": 91.0,
        "target_episode_sec": 72.0,
        "cut_mode": "silence",
    },
    "高画质留档(1080P)": {
        "preset_name": "高画质留档(1080P)",
        "resolution": "1080x1920",
        "fps": "30",
        "encode_preset": "medium",
        "video_bitrate_mbps": 8.0,
        "bitrate_bufsize_mbps": 16.0,
        "audio_bitrate_kbps": 192,
        "trim_head_sec": 3.5,
        "trim_tail_sec": 4.5,
        "min_episode_sec": 45.0,
        "max_episode_sec": 91.0,
        "target_episode_sec": 70.0,
        "cut_mode": "silence",
    },
}

DEFAULT_PROMPTS = PromptConfig(
    title_synopsis_system=(
        "你是一位资深短剧发行策划，擅长为短视频平台的竖屏短剧起有网感、悬念强、"
        "符合审核规范的新剧名和吸睛简介。严格输出 JSON，不要包含多余解释。"
    ),
    title_synopsis_user=(
        "原剧名：{original_name}\n"
        "集数：{episode_count}\n"
        "禁止出现的敏感词：{forbidden_words}\n\n"
        "请为这部短剧策划一个全新的中文剧名（4~10个字，不要带书名号或标点，有戏剧冲突感）"
        "和一段 80~140 字的平台推广简介。\n"
        "请严格按以下 JSON 格式返回：\n"
        '{{\n  "new_title": "新剧名",\n  "synopsis": "简介内容"\n}}'
    ),
    poster_prompt_system=(
        "你是一位电影与竖屏短剧海报视觉总监。请根据剧名和简介生成一段 AI 绘画提示词，"
        "用于生成竖屏 9:16 或 3:4 电影感海报底图。要求画面中不要包含任何文字、字母、水印或 Logo，"
        "顶部与底部保留适度留白方便后期排版剧名。"
    ),
    poster_prompt_user=(
        "剧名：{new_title}\n"
        "简介：{synopsis}\n\n"
        "请只返回最终用于文生图模型的 Prompt 文本，不要加前缀解释。"
        "要求：电影级光影、高质感人物氛围、竖构图、无任何文字水印。"
    ),
)


class ConfigStore:
    """Manages local JSON config files inside config/."""

    def __init__(self, config_dir: Optional[Path] = None):
        self.config_dir = Path(config_dir) if config_dir else get_config_dir()
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.params_file = self.config_dir / "params.json"
        self.engines_file = self.config_dir / "engines.json"
        self.prompts_file = self.config_dir / "prompts.json"
        self.default_prompts_file = self.config_dir / "prompts.default.json"
        self.forbidden_file = self.config_dir / "forbidden_words.json"
        self.app_state_file = self.config_dir / "app_state.json"

    # ---------- App State (last source dir, etc.) ----------
    def load_app_state(self) -> dict:
        if self.app_state_file.is_file():
            try:
                return json.loads(self.app_state_file.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"last_source_dir": ""}

    def save_app_state(self, updates: dict) -> dict:
        state = self.load_app_state()
        state.update(updates)
        self.app_state_file.write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return state

    # ---------- Process Params & Presets ----------
    def list_presets(self) -> dict[str, dict]:
        return PRESETS

    def load_params(self) -> ProcessParams:
        if self.params_file.is_file():
            try:
                data = json.loads(self.params_file.read_text(encoding="utf-8"))
                return ProcessParams.model_validate(data)
            except Exception:
                pass
        return ProcessParams()

    def save_params(self, params: ProcessParams) -> ProcessParams:
        self.params_file.write_text(
            params.model_dump_json(indent=2), encoding="utf-8"
        )
        return params

    def apply_preset(self, preset_name: str) -> ProcessParams:
        if preset_name not in PRESETS:
            raise ValueError(f"未知预设：{preset_name}，可选：{list(PRESETS.keys())}")
        current = self.load_params().model_dump()
        current.update(PRESETS[preset_name])
        updated = ProcessParams.model_validate(current)
        return self.save_params(updated)

    # ---------- Engines (Text LLM & Image Gen) ----------
    def _load_engines_raw(self) -> dict:
        if self.engines_file.is_file():
            try:
                return json.loads(self.engines_file.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {
            "active_text_id": "",
            "active_image_id": "",
            "engines": [],
        }

    def _save_engines_raw(self, raw: dict) -> None:
        self.engines_file.write_text(
            json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def list_engines(self, mask_keys: bool = False) -> dict:
        raw = self._load_engines_raw()
        engines = [EngineProfile.model_validate(e) for e in raw.get("engines", [])]
        items = []
        for e in engines:
            d = e.model_dump()
            if mask_keys and d["api_key"]:
                k = d["api_key"]
                d["api_key_masked"] = (
                    f"{k[:4]}****{k[-4:]}" if len(k) > 10 else "****"
                )
                d["has_api_key"] = True
            else:
                d["api_key_masked"] = ""
                d["has_api_key"] = bool(d["api_key"])
            items.append(d)
        return {
            "active_text_id": raw.get("active_text_id", ""),
            "active_image_id": raw.get("active_image_id", ""),
            "engines": items,
        }

    def get_engine(self, engine_id: str) -> Optional[EngineProfile]:
        raw = self._load_engines_raw()
        for e in raw.get("engines", []):
            if e.get("id") == engine_id:
                return EngineProfile.model_validate(e)
        return None

    def get_active_engine(self, kind: str) -> Optional[EngineProfile]:
        raw = self._load_engines_raw()
        key = "active_text_id" if kind == "text" else "active_image_id"
        active_id = raw.get(key, "")
        if active_id:
            eng = self.get_engine(active_id)
            if eng and eng.kind == kind:
                return eng
        # Fallback to first configured engine of matching kind
        for e in raw.get("engines", []):
            if e.get("kind") == kind:
                return EngineProfile.model_validate(e)
        return None

    def upsert_engine(
        self,
        name: str,
        kind: str,
        base_url: str,
        model: str,
        api_key: str,
        provider_type: Optional[str] = None,
        engine_id: Optional[str] = None,
        image_size: str = "1024x1536",
        timeout_sec: int = 120,
        set_active: bool = False,
    ) -> EngineProfile:
        raw = self._load_engines_raw()
        engines = raw.get("engines", [])

        if not provider_type:
            provider_type = "openai-chat" if kind == "text" else "openai-images"

        eid = engine_id or f"{kind}-{uuid.uuid4().hex[:8]}"
        profile = EngineProfile(
            id=eid,
            name=name.strip(),
            kind=kind,
            provider_type=provider_type,
            base_url=base_url.strip().rstrip("/"),
            model=model.strip(),
            api_key=api_key.strip(),
            image_size=image_size.strip() or "1024x1536",
            timeout_sec=timeout_sec,
        )

        replaced = False
        for i, existing in enumerate(engines):
            if existing.get("id") == eid:
                # Preserve existing api_key if caller sent empty placeholder during edit
                if not profile.api_key and existing.get("api_key"):
                    profile.api_key = existing["api_key"]
                engines[i] = profile.model_dump()
                replaced = True
                break
        if not replaced:
            engines.append(profile.model_dump())

        raw["engines"] = engines
        active_key = "active_text_id" if kind == "text" else "active_image_id"
        if set_active or not raw.get(active_key):
            raw[active_key] = eid
        self._save_engines_raw(raw)
        return profile

    def set_active_engine(self, engine_id: str) -> dict:
        raw = self._load_engines_raw()
        target = self.get_engine(engine_id)
        if not target:
            raise ValueError(f"引擎不存在：{engine_id}")
        active_key = "active_text_id" if target.kind == "text" else "active_image_id"
        raw[active_key] = engine_id
        self._save_engines_raw(raw)
        return {
            "active_text_id": raw.get("active_text_id", ""),
            "active_image_id": raw.get("active_image_id", ""),
        }

    def delete_engine(self, engine_id: str) -> bool:
        raw = self._load_engines_raw()
        engines = raw.get("engines", [])
        new_engines = [e for e in engines if e.get("id") != engine_id]
        if len(new_engines) == len(engines):
            return False
        raw["engines"] = new_engines
        if raw.get("active_text_id") == engine_id:
            first_text = next((e["id"] for e in new_engines if e.get("kind") == "text"), "")
            raw["active_text_id"] = first_text
        if raw.get("active_image_id") == engine_id:
            first_img = next((e["id"] for e in new_engines if e.get("kind") == "image"), "")
            raw["active_image_id"] = first_img
        self._save_engines_raw(raw)
        return True

    # ---------- Prompts ----------
    def load_default_prompts(self) -> PromptConfig:
        if self.default_prompts_file.is_file():
            try:
                return PromptConfig.model_validate(
                    json.loads(self.default_prompts_file.read_text(encoding="utf-8"))
                )
            except Exception:
                pass
        return DEFAULT_PROMPTS.model_copy()

    def load_prompts(self) -> PromptConfig:
        if self.prompts_file.is_file():
            try:
                return PromptConfig.model_validate(
                    json.loads(self.prompts_file.read_text(encoding="utf-8"))
                )
            except Exception:
                pass
        return self.load_default_prompts()

    def save_prompts(self, prompts: PromptConfig) -> PromptConfig:
        self.prompts_file.write_text(
            prompts.model_dump_json(indent=2), encoding="utf-8"
        )
        return prompts

    def reset_prompts(self) -> PromptConfig:
        defaults = self.load_default_prompts()
        if self.prompts_file.is_file():
            self.prompts_file.unlink()
        return defaults

    # ---------- Forbidden Words ----------
    def load_forbidden_words(self) -> list[str]:
        if self.forbidden_file.is_file():
            try:
                data = json.loads(self.forbidden_file.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("words"), list):
                    return [str(w).strip() for w in data["words"] if str(w).strip()]
                if isinstance(data, list):
                    return [str(w).strip() for w in data if str(w).strip()]
            except Exception:
                pass
        return []

    def save_forbidden_words(self, words: list[str]) -> list[str]:
        cleaned = list(dict.fromkeys(w.strip() for w in words if w.strip()))
        self.forbidden_file.write_text(
            json.dumps({"words": cleaned}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return cleaned
