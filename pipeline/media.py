"""FFmpeg operations with explicit source/output bounds and no shell interpolation."""
import json
import math
from pathlib import Path
import re
import subprocess
from .config import executable


def run(args, **kwargs):
    result = subprocess.run([str(arg) for arg in args], capture_output=True, **kwargs)
    if result.returncode:
        message = result.stderr
        if isinstance(message, bytes):
            message = message.decode("utf8", "replace")
        raise RuntimeError(f"Command failed ({result.returncode}): {message[-4000:]}")
    return result


def probe(path, ffprobe=None):
    return json.loads(run([ffprobe or executable("ffprobe"), "-v", "error", "-show_format",
                           "-show_streams", "-of", "json", path]).stdout)


def loudness(path, ffmpeg=None):
    result = run([ffmpeg or executable("ffmpeg"), "-hide_banner", "-nostats", "-i", path,
                  "-vn", "-af", "loudnorm=I=-18:TP=-2:LRA=8:print_format=json", "-f", "null", "-"])
    found = re.search(r'\{\s*"input_i".*?\}', result.stderr.decode("utf8", "replace"), re.S)
    if not found:
        raise ValueError("FFmpeg did not return loudness measurements")
    return json.loads(found.group())


def loudness_gain(measurement, target=-18, peak_ceiling=-2):
    values = [float(measurement["input_i"]), float(measurement["input_tp"]), target, peak_ceiling]
    if not all(math.isfinite(x) for x in values):
        raise ValueError("Silent or non-finite loudness measurements cannot set gain")
    return min(target - values[0], peak_ceiling - values[1])


def extract_frame(source, time, output, width=None):
    if not math.isfinite(time) or time < 0:
        raise ValueError("Frame time must be finite and non-negative")
    args = [executable("ffmpeg"), "-y", "-v", "error", "-ss", time, "-i", source, "-frames:v", 1]
    if width:
        args += ["-vf", f"scale={int(width)}:-2"]
    Path(output).parent.mkdir(parents=True, exist_ok=True)
    run(args + [output])
    if not Path(output).is_file():
        raise ValueError("Requested frame was outside the decoded stream")


def extract_frames(source, times, outputs, width=None):
    """Decode a source once; take the first frame at/after each requested timestamp.

    Uses passthrough timestamps and no fps interpolation. Duplicate requests may
    receive the same source frame. Requests beyond the last frame are rejected.
    """
    import bisect
    import tempfile
    times = [float(t) for t in times]
    outputs = [Path(p) for p in outputs]
    if not times or len(times) != len(outputs) or any(not math.isfinite(t) or t < 0 for t in times):
        raise ValueError("Frame requests must be finite, non-negative and match outputs")
    if len(set(p.resolve() for p in outputs)) != len(outputs):
        raise ValueError("Frame outputs must be distinct")
    points = sorted(set(times))
    # prev_pts distinguishes the first frame crossing each requested time.
    # Decimal formatting must not push an exact frame boundary just beyond
    # the final source frame (e.g. 59/30 rounded to 1.966666667).
    thresholds = [max(0, t-1e-7) for t in points]
    tests = [f"gte(t,{t:.12f})*lt(prev_pts*TB,{t:.12f})" for t in thresholds]
    select = ("select='" + "+".join(tests) + "+isnan(prev_pts)*"
              + f"gte(t,{thresholds[0]:.12f})'")
    vf = select + (f",scale={int(width)}:-2" if width else "") + ",showinfo"
    with tempfile.TemporaryDirectory(prefix="frames-", dir=outputs[0].parent if outputs[0].parent.is_dir() else None) as temp:
        root = Path(temp)
        result = run([executable("ffmpeg"), "-hide_banner", "-loglevel", "info", "-i", source,
                      "-an", "-vf", vf, "-fps_mode", "vfr", "-frames:v", len(points), root/"%06d.png"])
        pts = [float(x) for x in re.findall(r"\bn:\s*\d+\s+pts:.*?pts_time:([\d.eE+-]+)",
                                            result.stderr.decode("utf8", "replace"))]
        frames = sorted(root.glob("*.png"))
        if not frames or len(frames) != len(pts):
            raise ValueError("Could not identify extracted frame timestamps")
        records = []
        for t, output in zip(times, outputs):
            index = bisect.bisect_left(pts, t - 1e-6)
            if index >= len(frames):
                raise ValueError("Requested frame was outside the decoded stream")
            output.parent.mkdir(parents=True, exist_ok=True)
            # Encode by target extension; PNG bytes must not be named .jpg.
            from PIL import Image
            with Image.open(frames[index]) as im:
                im.save(output)
            records.append({"requested_seconds": t, "decoded_seconds": pts[index]})
        return records


def render_proxy(source, start, output_frames, speed, output, fps=30, filters="scale=540:960"):
    if start < 0 or output_frames <= 0 or not math.isfinite(speed) or speed <= 0:
        raise ValueError("Invalid proxy trim or speed")
    # -frames:v bounds OUTPUT length; -t based on source length truncates slow motion.
    return run([executable("ffmpeg"), "-y", "-v", "error", "-ss", start, "-i", source,
                "-an", "-vf", f"{filters},setpts=(PTS-STARTPTS)/{speed},fps={fps}",
                "-frames:v", int(output_frames), "-c:v", "libx264", "-threads", 2,
                "-preset", "veryfast", "-crf", 20, output])


def mux(master, audio, output):
    master, audio, output = map(Path, (master, audio, output))
    if output.resolve() in (master.resolve(), audio.resolve()):
        raise ValueError("Mux output must not overwrite its inputs")
    if output.exists():
        raise FileExistsError(output)
    video_meta, audio_meta = probe(master), probe(audio)
    video_streams = [x for x in video_meta["streams"] if x["codec_type"] == "video"]
    audio_streams = [x for x in audio_meta["streams"] if x["codec_type"] == "audio"]
    if not video_streams or not audio_streams:
        raise ValueError("Mux needs a video stream and an audio stream")
    duration = float(video_streams[0].get("duration", video_meta["format"]["duration"]))
    if abs(float(audio_meta["format"]["duration"]) - duration) > 0.15:
        raise ValueError("Audio duration differs from the master; align before muxing")
    output.parent.mkdir(parents=True, exist_ok=True)
    run([executable("ffmpeg"), "-n", "-v", "error", "-i", master, "-i", audio,
         "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac",
         "-b:a", "192k", "-af", "apad", "-t", duration, "-movflags", "+faststart", output])
