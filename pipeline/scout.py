"""Sample every clip in one source folder for editorial review, including unused media."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import shutil
import subprocess

import numpy as np
from PIL import Image, ImageDraw

if __package__:
    from .config import executable
    from .io import sha256
else:
    from arrange import digest as sha256

    def executable(name):
        return shutil.which(name) or name


EXTENSIONS = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm", ".mts", ".mxf"}
RATE = 4


def sample(path):
    # Decode a low-rate stream without retaining every frame in RAM.
    duration = float(json.loads(subprocess.check_output([
        str(executable("ffprobe")), "-v", "error", "-show_entries", "format=duration",
        "-of", "json", str(path)])).get("format", {}).get("duration", "nan"))
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Invalid source duration")
    last = max(0, math.floor(duration*RATE)-1)
    grid = set(np.linspace(0, last, 7, dtype=int).tolist())
    command = [
        str(executable("ffmpeg")), "-v", "error", "-xerror", "-threads", "3",
        "-i", str(path), "-an", "-map", "0:v:0", "-vf",
        f"fps={RATE},scale=108:192:force_original_aspect_ratio=decrease:flags=area,"
        "pad=108:192:(ow-iw)/2:(oh-ih)/2,format=rgb24", "-f", "rawvideo", "-"]
    size = 192*108*3
    selected, changes = {}, []
    previous_rgb, previous_y, peak = None, None, None
    index = 0
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        while True:
            raw = process.stdout.read(size)
            if not raw:
                break
            if len(raw) != size:
                process.kill()
                raise ValueError("Incomplete decoded frame")
            rgb = np.frombuffer(raw, np.uint8).reshape(192, 108, 3)
            if index in grid:
                selected[index] = rgb
            y = rgb.astype(np.float32) @ np.array([.2126, .7152, .0722], np.float32)
            if previous_rgb is not None:
                delta = y-previous_y
                delta -= delta.mean()
                change = float(np.abs(delta).mean())
                changes.append(change)
                if peak is None or change > peak[0]:
                    peak = (change, index-1, previous_rgb, rgb)
            previous_rgb, previous_y = rgb, y
            index += 1
        status = process.wait()
        if status:
            raise subprocess.CalledProcessError(status, command)
    if not index:
        raise ValueError("No sample at four frames per second")
    selected[index-1] = previous_rgb
    if peak is not None:
        _, at, before, after = peak
        selected[at], selected[at+1] = before, after
    return selected, np.asarray(changes)


def describe(path, root, number, out):
    relative = path.relative_to(root).as_posix()
    before = path.stat()
    digest = sha256(path)
    frames, movement = sample(path)
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("Source changed during sampling")
    indices = set(frames)
    peak = [int(movement.argmax())/RATE, (int(movement.argmax())+1)/RATE] if len(movement) else None
    sheet = Image.new("RGB", (108*len(indices), 215), "#16191c")
    draw = ImageDraw.Draw(sheet)
    for j, i in enumerate(sorted(indices)):
        sheet.paste(Image.fromarray(frames[i]), (j*108, 0))
        draw.text((j*108+4, 195), f"{number:03d} ~{i/RATE:.2f}s", fill="white")
    name = f"{number:04d}.jpg"
    sheet.save(out/name, quality=91)
    return {"source": relative, "source_sha256": digest, "bytes": after.st_size,
            "mtime_ns": after.st_mtime_ns, "sheet": name, "sheet_sha256": sha256(out/name),
            "sample_count": len(movement)+1, "sample_times": [i/RATE for i in sorted(indices)],
            "largest_change_approx": peak, "change": movement.round(3).tolist()}


def scout(folder, output, workers=2):
    root, out = Path(folder).resolve(), Path(output).resolve()
    if not root.is_dir() or out.is_relative_to(root):
        raise ValueError("Use an existing source folder and a separate output area")
    files = sorted(p for p in root.rglob("*") if p.suffix.lower() in EXTENSIONS
                   and p.is_file() and p.resolve().is_relative_to(root))
    if not files:
        raise ValueError("No supported footage in this directory")
    out.mkdir(parents=True, exist_ok=False)

    def process(pair):
        n, path = pair
        try:
            return describe(path, root, n, out)
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            return {"source": path.relative_to(root).as_posix(), "error": str(exc)}

    with ThreadPoolExecutor(max_workers=workers) as pool:
        rows = list(pool.map(process, enumerate(files, 1)))
    result = {"sources": rows, "count": len(rows), "failures": sum("error" in r for r in rows),
              "fps": RATE, "scope": "4fps approximate sample grid. Confirm actions, colour, camera movement and trims separately."}
    (out/"index.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    return {k: result[k] for k in ("count", "failures", "scope")}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("folder", type=Path)
    ap.add_argument("output", type=Path)
    args = ap.parse_args()
    summary = scout(args.folder, args.output)
    print(summary)
    if summary["failures"]:
        raise SystemExit(2)
