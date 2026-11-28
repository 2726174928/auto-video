# External engine orchestration

Keep each upstream engine in its own environment; their dependency versions can conflict.

- OpenFilm: install the official app/CLI and open exported `openfilm/film.html`. Keep the adjacent assets directory. Test compatibility against your installed version.
- MoneyPrinterTurbo: install and configure following its upstream README. Review generated or licensed output before using it as local footage here.
- Pixelle-Video: separately configure its model, ComfyUI or cloud services. No model service is supplied by auto-video.
- Cinema DNA: optional storyboard reference, not embedded prompts or code.

`auto-video engines` displays the source registry; it does not automatically install or launch third-party software.

## Optional FFmpeg technical tools

The local workflow also uses [kajisho5/ffmpeg-skill](https://github.com/kajisho5/ffmpeg-skill) (MIT). Install it separately; no upstream code is bundled. The bridge was checked against commit `b9087dce5cfc134689abaab89d0cb6f55e2a668d` (package version 4.20.0), not arbitrary future versions.

```sh
git clone https://github.com/kajisho5/ffmpeg-skill.git
git -C ffmpeg-skill checkout b9087dce5cfc134689abaab89d0cb6f55e2a668d
# PowerShell: $env:AUTO_VIDEO_FFMPEG_SKILL = (Resolve-Path ./ffmpeg-skill).Path
# POSIX: export AUTO_VIDEO_FFMPEG_SKILL="$PWD/ffmpeg-skill"
auto-video ffmpeg probe input/example.mp4
auto-video ffmpeg cut input/example.mp4 --start 1 --duration 2 --accurate -o output/cut.mp4
auto-video ffmpeg audio input/example.mp4 --mute -o output/muted.mp4
auto-video ffmpeg loudness input/example.mp4 --measure-only
```

Supported bridge commands: probe, cut, join, fit, audio, loudness, color, check, look, proxy, render and batch. Arguments are passed directly to upstream scripts using the active Python interpreter; JSON output is requested by default. Use `auto-video ffmpeg cut --help` for upstream options. The configured checkout executes local code, so use a trusted copy.

FFmpeg/ffprobe must have their canonical executable filenames. Their parent directories are added to the child process PATH. Temporary files go under `AUTO_VIDEO_WORKSPACE/cache/ffmpeg-skill-tmp` (current directory by default). Encoding defaults to quality 18, veryfast, CPU, with no forced codec so upstream HDR handling stays intact. Existing `FFMPEG_SKILL_ENCODE` overrides are preserved. No downloads or paid services are triggered by the bridge itself.
