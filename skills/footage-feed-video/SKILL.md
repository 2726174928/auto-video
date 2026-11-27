---
name: footage-feed-video
description: Review local footage and create Chinese-narrated vertical feed videos with auto-video, preserving editable timelines.
---

# Reviewed footage workflow

1. Read current user constraints. Default to 9:16, 30–90 seconds, discarded source audio, new Chinese narration and no text overlays. Explicit user preferences take priority.
2. Run `auto-video doctor`, then `auto-video inspect INPUT REVIEW_DIR`. Review actual frames and motion ranges. Contact sheets alone do not prove whole-clip quality.
3. Create a plan following `examples/plan.json`. Record visible facts, reviewed ranges, selection reasons, narration, authorized music and its license source. Do not invent product claims.
4. Run `auto-video validate PLAN`, then `auto-video render PLAN --phase voice`. Review the voice; don't stretch it to fill time.
5. Run `auto-video render PLAN --phase render`. Check technical results, shot/cut contact sheets, speech ending and soundtrack. Use `auto-video batch PLAN... --output OUTPUT` for batches.
6. Preserve final MP4, silent version, plan, review evidence and `openfilm/film.html`. Use a new version for changed plans; resume only unchanged plans.

Configure tools through AUTO_VIDEO_FFMPEG and AUTO_VIDEO_FFPROBE. Use project environments. Edge TTS sends narration text online; supplied WAV allows offline rendering. Do not upload footage or enable paid generation without authorization.

This skill executes reviewed plans. It does not automatically understand footage or certify voice naturalness.
