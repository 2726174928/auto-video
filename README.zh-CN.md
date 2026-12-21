# auto-video

新增[床品视频技能](skills/bedding-video-style/SKILL.md)，调用名`$bedding-video-style`。包括声音先行、动作接续、[成片精修](skills/bedding-video-style/references/editorial-refinement.md)、剪辑契约和待填写复核模板。整包可复制到技能目录；不含私人视频、声音或凭证。

仓库新增独立的`pipeline`准备与质检模块，原有`auto-video`命令及`auto_video`计划格式保持不变。安装后可用`python -m pipeline`或`auto-video-qc`；不要混用两种计划字段。详见[精修工程说明](docs/editorial-refinement.md)和[统一质检](docs/unified-qc.md)。技术检查通过不代表人类连续视听验收通过。

可复用的本地视频编排工具：素材检查 → 人工审片 → 编写剪辑计划 → 配音 → 竖屏导出 → 技术验收与 OpenFilm 可编辑工程。

## 安装与使用

需要 Python 3.11+，并单独安装 FFmpeg、ffprobe 到 PATH。

```powershell
git clone https://github.com/2726174928/auto-video.git
cd auto-video
python -m venv .venv
.venv\Scripts\python -m pip install -e .
.venv\Scripts\auto-video doctor
.venv\Scripts\auto-video inspect ./input ./review
.venv\Scripts\auto-video rough --input ./input --output ./output --duration 45 --captions off
```

基础粗剪为规则选段，不等于语义剪辑。默认丢弃原声；不会凭空生成配音。

审阅联系表和实际片段后，参照 `examples/plan.json` 填写源文件、可用范围、选段理由、中文文案及获授权的音乐，再运行：

```powershell
.venv\Scripts\auto-video validate ./work/plan.json
.venv\Scripts\auto-video render ./work/plan.json --phase all
.venv\Scripts\auto-video batch ./work/a.json ./work/b.json --output ./output
```

计划中的相对路径从计划文件所在目录解析。正式计划渲染固定为 1080×1920、30fps、30–90 秒，无字幕、无字卡、丢弃原音轨，添加新旁白和独立音乐。`--phase voice` 仅制作旁白；`--phase render` 使用已有旁白渲染。Edge TTS 需要联网，会上传旁白文字；也可指定本地 48kHz 单声道 PCM WAV 及其时长离线渲染。

可设置 `AUTO_VIDEO_FFMPEG`、`AUTO_VIDEO_FFPROBE` 指向程序；不自动读取 `.env`。`--preview full` 生成兼容预览，默认复用缓存。历史工程不会默认覆盖，计划变化请使用新版本。

## 增量审片与技术工具

- `auto-video library --root input`：导出 JSON/CSV 素材库，按文件大小和修改时间复用审片记录，源文件变化后使旧标签失效。
- `auto-video library --material demo --tag reading`：检索已有人工审片记录；`--pending` 查看待审或变更素材。记录格式见 [素材库文档](docs/material-library.md)。不会自动识别画面或生成标签。
- `auto-video ffmpeg probe input/example.mp4`：调用独立安装的 FFmpeg skill，支持精确裁切、静音、响度、HDR 与交付检查。需要配置 `AUTO_VIDEO_FFMPEG_SKILL`，见 [安装方式](docs/integrations.md#optional-ffmpeg-technical-tools)。

## 项目目录

床品项目可使用 `$bedding-video-style`。工作流包含配音停顿编辑与词组映射、分轨和混音核验、按起声编排镜头，以及成片音画检查。见[床品制作流程](docs/rhythm-workflow.md)和[技能说明](skills/bedding-video-style/SKILL.md)。

- `auto_video/`：可安装命令行、素材检查、粗剪和已审渲染。
- `examples/`：不含客户信息的计划模板。
- `skills/footage-feed-video/`：可复用 SKILL.md。
- `tests/`：参数校验和合成素材集成检查。
- `docs/integrations.md`：OpenFilm、MoneyPrinterTurbo、Pixelle-Video、Cinema DNA 的独立集成边界。

原工作区客户素材、成片、缓存、模型和安装包均不公开；上游源码未整体复制。项目采用 MIT 许可证，外部软件与媒体使用各自许可证。

已在 Windows 虚拟环境验证安装、单元测试、合成粗剪/完整解码/素材检查，以及离线 30.5 秒已审计划渲染。合成测试不代表真实语音自然度或剪辑创意获得验收。其他平台由 CI 配置验证，不预先宣称已通过。
