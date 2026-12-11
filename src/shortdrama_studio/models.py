"""Pydantic data models for ShortDrama Studio."""

from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


class CropConfig(BaseModel):
    """Directional crop percentages (0.0 to 15.0 per side)."""

    top: bool = False
    bottom: bool = False
    left: bool = False
    right: bool = False
    ratio_percent: float = Field(default=3.0, ge=0.0, le=15.0)


class WatermarkConfig(BaseModel):
    """Top-right drama title watermark settings."""

    enabled: bool = True
    font_size: int = Field(default=38, ge=12, le=120)
    alpha: float = Field(default=0.55, ge=0.05, le=1.0)
    stroke_width: int = Field(default=2, ge=0, le=10)
    stroke_alpha: float = Field(default=0.5, ge=0.0, le=1.0)
    margin_x: int = Field(default=36, ge=0, le=300)
    margin_y: int = Field(default=44, ge=0, le=300)
    custom_text: str = ""


class BgmConfig(BaseModel):
    """Background music overlay settings."""

    enabled: bool = False
    directory: str = ""
    volume: float = Field(default=0.22, ge=0.0, le=1.0)


class ProcessParams(BaseModel):
    """Core video processing, segmentation, and differentiation parameters."""

    model_config = ConfigDict(validate_assignment=True)

    preset_name: str = "平台标准(1080P)"
    # Output specs
    resolution: Literal["1080x1920", "720x1280"] = "1080x1920"
    fps: Literal["source", "25", "30"] = "source"
    encoder: Literal["auto", "libx264", "h264_nvenc"] = "auto"
    encode_preset: Literal["ultrafast", "veryfast", "medium"] = "veryfast"
    video_bitrate_mbps: float = Field(default=6.5, ge=1.0, le=25.0)
    bitrate_bufsize_mbps: float = Field(default=13.0, ge=2.0, le=50.0)
    audio_bitrate_kbps: Literal[96, 128, 192] = 128

    # Segmentation & trimming
    trim_head_sec: float = Field(default=3.5, ge=0.0, le=60.0)
    trim_tail_sec: float = Field(default=4.5, ge=0.0, le=60.0)
    min_episode_sec: float = Field(default=45.0, ge=5.0, le=180.0)
    max_episode_sec: float = Field(default=91.0, ge=10.0, le=300.0)
    target_episode_sec: float = Field(default=72.0, ge=8.0, le=240.0)
    cut_mode: Literal["time", "silence"] = "silence"
    silence_noise_db: float = Field(default=-32.0, ge=-60.0, le=-10.0)
    silence_min_duration: float = Field(default=0.35, ge=0.1, le=3.0)

    # Differentiation
    crop: CropConfig = Field(default_factory=CropConfig)
    watermark: WatermarkConfig = Field(default_factory=WatermarkConfig)
    bgm: BgmConfig = Field(default_factory=BgmConfig)
    pitch_shift_percent: Literal[0, 3, 4, 5, 6] = 0

    # Workflow toggles
    skip_existing: bool = True
    run_qc: bool = True
    enable_ai_renewal: bool = False
    output_root: str = ""  # Empty means output inside source root as <剧名> or <新剧名>


class EngineProfile(BaseModel):
    """Self-configured API engine profile (text LLM or image generation)."""

    id: str
    name: str
    kind: Literal["text", "image"] = "text"
    provider_type: Literal["openai-chat", "openai-images", "openai-chat-image"] = "openai-chat"
    base_url: str
    model: str
    api_key: str = ""
    extra_headers: dict[str, str] = Field(default_factory=dict)
    image_size: str = "1024x1536"
    timeout_sec: int = 120


class PromptConfig(BaseModel):
    """Customizable prompts for AI renewal."""

    title_synopsis_system: str
    title_synopsis_user: str
    poster_prompt_system: str
    poster_prompt_user: str


class EpisodeFile(BaseModel):
    """One discovered source video episode."""

    path: str
    filename: str
    episode_index: int
    size_bytes: int


class DramaInfo(BaseModel):
    """One discovered drama folder or grouped set of source videos."""

    drama_name: str
    source_dir: str
    episodes: list[EpisodeFile]
    episode_count: int
    total_size_mb: float
    has_existing_output: bool = False
    existing_output_dir: str = ""
    existing_renewal: Optional[dict] = None


class QCEpisodeResult(BaseModel):
    """Automated ffprobe quality-control result for one output episode."""

    filename: str
    path: str
    duration_sec: float = 0.0
    width: int = 0
    height: int = 0
    video_bitrate_mbps: float = 0.0
    audio_bitrate_kbps: float = 0.0
    fps: float = 0.0
    passed: bool = False
    issues: list[str] = Field(default_factory=list)


class QCReport(BaseModel):
    """Aggregated QC report for one drama output directory."""

    drama_name: str
    output_dir: str
    total_episodes: int
    passed_count: int
    failed_count: int
    all_passed: bool
    episodes: list[QCEpisodeResult] = Field(default_factory=list)


class RenewalResult(BaseModel):
    """AI renewal artifacts produced for one drama."""

    original_name: str
    new_title: str
    synopsis: str
    poster_prompt: str
    poster_path: str = ""
    raw_bg_path: str = ""
    metadata_path: str = ""
    filtered_words: list[str] = Field(default_factory=list)


class JobLogEntry(BaseModel):
    timestamp: str
    level: Literal["INFO", "WARN", "ERROR", "SUCCESS"] = "INFO"
    message: str


class JobState(BaseModel):
    """Live batch job execution state shared between pipeline and Web UI."""

    running: bool = False
    stop_requested: bool = False
    current_drama: str = ""
    current_stage: str = "idle"
    current_episode: str = ""
    dramas_total: int = 0
    dramas_done: int = 0
    episodes_total: int = 0
    episodes_done: int = 0
    progress_percent: float = 0.0
    started_at: str = ""
    finished_at: str = ""
    last_error: str = ""
    results: list[dict] = Field(default_factory=list)
    logs: list[JobLogEntry] = Field(default_factory=list)
