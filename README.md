# ShortDrama Studio · 双模式短剧处理器

一个干净、无卡密、完全本地运行的**双模式**（Agent-Native CLI + 本地 Web 控制台）短剧批量剪辑与 AI 焕新工具。

## 核心特性

1. **双模式共用一套引擎**
   - **Web 控制台模式**：双击 `start_web.bat`（或运行 `shortdrama serve`），在浏览器里点选目录、调参数、试听 BGM、自填 API、看实时进度与质检表。
   - **Agent-Native CLI 模式**（遵循 `HKUDS/CLI-Anything` 规范）：所有命令支持 `--json` 结构化输出、内置 `repl` 交互模式与 [SKILL.md](SKILL.md)，可直接交给 AI Agent 自动化批处理。
2. **FFmpeg 短剧批量剪辑与封装**
   - 自动扫描剧集子目录与 `剧名-第N集.mp4` 命名；支持勾选、跳过已有成品、安全停止。
   - 自动去头（默认 3.5s）/ 去尾（默认 4.5s）+ 自动分集（45~91s，尾段不足最短时长自动并入前一集或均衡重切）。
   - 支持 **吸附静音**（`silencedetect`）和 **纯时间点** 两种切分模式。
   - 自动优先使用 **NVIDIA NVENC GPU 硬件编码**（无 GPU 时自动回退 `libx264`）。
3. **差异化去重处理**
   - 上下左右指定边裁切 + 等比无变形放大回目标分辨率（1080×1920 / 720×1280）。
   - 右上角半透明剧名水印（字号、透明度、描边均可调，使用系统自带黑体/雅黑字体）。
   - 每部剧随机匹配 BGM 混音（支持 Web 端实时调音量试听）。
   - 原声音高微调（+3% ~ +6%，优先 `librubberband` 变调不变速，不影响口型）。
4. **AI 焕新（自填 API 模式）**
   - 支持管理多个**文字模型引擎**（任何 OpenAI 兼容 `/chat/completions` 接口）和**出图引擎**（支持 `/images/generations` 及中转站 Chat 出图模式），支持一键测速/测试连接。
   - 自动生成新剧名、平台简介（结合本地可编辑违禁词表二次过滤）、海报底图提示词、AI 底图，并用 Pillow 自动合成高质感中文排版竖屏海报 `<新剧名>.jpg`。
5. **逐集自动质检 (QC)**
   - 渲染完成后自动用 `ffprobe` 校验每集时长、分辨率、视频码率、音频码率并生成结构化报告。

## 快速开始

### 启动 Web 界面
双击运行项目根目录的 `start_web.bat`，浏览器将自动打开 `http://127.0.0.1:8765`。

### 使用命令行 (CLI)
```powershell
.\shortdrama.bat doctor
.\shortdrama.bat --json scan "D:\短剧源目录"
.\shortdrama.bat --json process "D:\短剧源目录" --cut-mode silence --pitch 3
```
