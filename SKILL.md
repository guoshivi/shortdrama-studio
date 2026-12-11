---
name: cli-anything-shortdrama
description: >
  Agent-Native CLI for ShortDrama Studio. Use to scan short-drama folders,
  configure encoding/differentiation parameters, manage self-configured LLM and
  Image Generation APIs, run AI title/synopsis/poster renewal, batch split &
  transcode vertical short dramas with FFmpeg (NVENC/libx264), and run automated
  ffprobe per-episode QC. Always pass `--json` when calling programmatically.
---

# ShortDrama Studio (`shortdrama` / `cli-anything-shortdrama`)

## Quick Health Check

```bash
shortdrama --json doctor
```

Verifies FFmpeg, FFprobe, RTX NVENC GPU acceleration, `librubberband`, Chinese fonts, and active AI engines.

## Core Commands

### 1. Scan Dramas
```bash
shortdrama --json scan "D:\dramas_source"
```
Discovers drama subfolders (or flat `剧名-第N集.mp4` files), episode counts, sizes, existing outputs, and prior AI renewal metadata.

### 2. Presets & Parameters
```bash
shortdrama --json preset list
shortdrama --json preset apply "平台标准(1080P)"
shortdrama --json params show
shortdrama --json params set --resolution 1080x1920 --encoder auto --cut-mode silence --pitch 3 --bgm-dir "D:\bgm" --bgm-volume 0.22 --enable-bgm
```

### 3. Self-Configured AI Engines (Text LLM & Image Gen)
API keys are stored strictly locally in `config/engines.json`.
```bash
# Add text LLM engine (OpenAI-compatible)
shortdrama --json engine add --name "DeepSeek" --kind text --base-url "https://api.deepseek.com/v1" --model "deepseek-chat" --api-key "sk-xxx" --activate

# Add image generation engine (OpenAI Images or Chat-Image)
shortdrama --json engine add --name "SiliconFlow-Flux" --kind image --provider-type openai-images --base-url "https://api.siliconflow.cn/v1" --model "black-forest-labs/FLUX.1-schnell" --api-key "sk-xxx" --image-size "1024x1536" --activate

shortdrama --json engine list
shortdrama --json engine test <engine_id>
shortdrama --json engine use <engine_id>
```

### 4. Standalone AI Renewal (Title + Synopsis + Poster)
```bash
shortdrama --json renew "D:\dramas_source\云梦县"
```

### 5. Batch Video Processing & Automated QC
```bash
# Process all dramas in source folder (headless, returns full JSON summary & QC report)
shortdrama --json process "D:\dramas_source" --output-root "D:\dramas_out" --cut-mode silence --pitch 3

# Process specific drama with AI renewal enabled
shortdrama --json process "D:\dramas_source" --drama "云梦县" --ai-renew --no-skip

# Re-run ffprobe QC on an output directory
shortdrama --json qc "D:\dramas_out\云梦县"
```

### 6. Launch Local Web UI or Interactive REPL
```bash
shortdrama serve --host 127.0.0.1 --port 8765
shortdrama repl
```
