# auto-video

[简体中文](README.zh-CN.md)

Reusable local-footage workflows: inspect, review, rough-cut, narrate, render and export an editable OpenFilm timeline.

## Quick start

Requires Python 3.11+ and FFmpeg/ffprobe on PATH. FFmpeg must include libx264; HDR conversion also requires zscale/tonemap. Windows is tested; other platforms use the same configurable tool discovery.

```sh
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
python -m pip install -e .
auto-video doctor
auto-video inspect ./input ./review
auto-video rough --input ./input --output ./output --duration 45 --captions off
```

The rough-cut command uses scene detection and chronological sampling. It is not semantic editing and does not add narration. Source sound is muted by default. Explicit `--source-audio keep` preserves it; optional ASR requires `pip install -e ".[asr]"` and may download a model.

## Reviewed, narrated videos

Review the inventory and contact sheets first, then fill in `examples/plan.json` with real shots, visible facts, narration and authorized music.

```sh
auto-video validate work/demo/plan.json
auto-video render work/demo/plan.json --phase voice
auto-video render work/demo/plan.json --phase render
auto-video batch work/demo/plan.json --output output
```

Use `--phase all` for both phases. Paths in plans are relative to the plan file. `workspace` controls shared caches. Batch results go to `output/<product>/<name>`.

Reviewed rendering supports 1080x1920, 30fps and 30–90 seconds. It discards all source audio and adds no captions or title cards. Music is a separate, authorized input. Edge TTS sends narration text to an online service; no API key is needed, but network availability and naturalness are not guaranteed. For offline rendering, supply `voice_file` (48kHz, mono, 16-bit PCM WAV) and `voice_duration`, then use `--phase render`.

The renderer fits footage to actual speech duration rather than slowing speech. It caches probes, speech and encoded shots. Default `--workers 2 --threads 2`; `--preview cached` reuses matching proxies or references project-local originals; `--preview full` creates compatible SDR proxies. Existing edited timelines are protected. Use a new version for changed plans; `--resume` is only for unchanged plans.

Outputs include narrated MP4, silent picture MP4, `openfilm/film.html`, quality JSON, shot and cut contact sheets. Preview and final export differ in resolution, HDR handling and audio mastering; they are not pixel-identical.

## Incremental review and technical tools

`auto-video library --root input` builds a JSON/CSV catalog, reuses explicit review records and invalidates old tags when source size or modification time changes. Query with `--tag reading`, `--material demo` or `--pending`. See [review schema and workflow](docs/material-library.md). It does not automatically understand footage.

`auto-video ffmpeg` connects a separately installed FFmpeg skill for accurate cuts, muting, loudness, HDR and delivery checks. See [installation and examples](docs/integrations.md#optional-ffmpeg-technical-tools).

## Configuration variables

Install FFmpeg separately. Override tools with `AUTO_VIDEO_FFMPEG` and `AUTO_VIDEO_FFPROBE`; optional variables are `AUTO_VIDEO_WORKSPACE` and `AUTO_VIDEO_FONT`. See `.env.example`; `.env` is not automatically loaded. No binaries, model weights, media, credentials or fonts are bundled.

## Upstream projects

`auto-video engines` lists external sources. OpenFilm opens the exported timeline. MoneyPrinterTurbo and Pixelle-Video are optional, separately installed AI video engines. Cinema DNA is a storyboard reference. They are not vendored or exposed through a fabricated common API. See [integration notes](docs/integrations.md) and [third-party notices](THIRD_PARTY_NOTICES.md).

## Reusable agent skill

Copy [skills/footage-feed-video](skills/footage-feed-video) into a compatible SKILL.md environment. The skill guides visual review, plan creation and validation, using the installed CLI. It does not itself provide a vision model.

For bedding footage, copy [skills/bedding-video-style](skills/bedding-video-style) and invoke `$bedding-video-style`. It includes narration-first planning, action continuity, editorial refinement, review templates and offline helpers. Defaults describe this user's bedding workflow; current task instructions take precedence. No private media or credentials are bundled.

The bedding workflow maps protected phrases through pause edits, verifies narration and music stems against the lossless mix and the encoded audition, and checks the exported audio against the approved mix. Use the [bedding workflow](docs/rhythm-workflow.md) for source scanning, phrase-aligned cuts and local quality checks.

### Refining an existing cut

[Editorial refinement](skills/bedding-video-style/references/editorial-refinement.md) checks that the evidence shot lasts through the complete phrase and that object/contact states match across intended continuity cuts. Motion scores alone cannot certify either condition. Use the included contract and pending review templates, then inspect actual output frames before recording conclusions.

The additional `pipeline` package is separate from the existing `auto_video` plan format and CLI. Run it from this checkout after installing the project; the original `auto-video` command is unchanged. `auto-video-qc` is an alias for `python -m pipeline`.

```sh
python -m pipeline.editorial work/version work/version/final.mp4
python -m pipeline qc work/version work/version/final.mp4 --speech work/version/speech.json --ranges work/version/ranges.json --resolutions work/version/resolutions.json
```

These commands require a populated pipeline `plan.json` and explicit version-bound evidence. See [contract and evidence schema](docs/editorial-refinement.md) and [delivery checks](docs/unified-qc.md). They do not automatically infer texture, continuity or human listening approval. Changed video, plan or evidence invalidates the previous review. Deterministic failures block delivery; explained risks and human continuous audiovisual review remain separate.

`pipeline prepare` and `pipeline revise-audio` reuse unchanged assets and preserve edited projects. Cloud review via `python -m pipeline.review` is optional, runs only on explicit invocation, and requires an existing authorized Ark CLI configuration. Its review standards are checkout resources; installed wheels alone do not include these documents.

## Tests

```sh
python -m unittest discover -s tests -v
python tests/smoke.py
```

Synthetic smoke tests verify encoding and complete decoding, not editorial quality or voice naturalness. Actual work still requires content, cut, voice and licensing review.

## Source migration

This repository extracts reusable rough-cut, fast reviewed-render and inventory code from the owner's local workspace, adding packaging, path configuration, validation and tests. Customer footage, deliverables, machine-specific batch scripts, caches, environments and upstream source trees remain outside this public repository.

MIT license.
