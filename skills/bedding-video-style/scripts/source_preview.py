"""Build a hash-bound contact sheet around one reviewed source window."""
import argparse
from fractions import Fraction
import json
import math
import re
import subprocess
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from arrange import digest
from framing import geometry


def probe(source):
    data = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(source)]))
    stream = next((s for s in data["streams"] if s.get("codec_type") == "video"
                   and s.get("disposition", {}).get("attached_pic") != 1), None)
    if not stream or float(data["format"]["duration"]) <= 0:
        raise ValueError("The input needs a decodable video stream")
    rate = Fraction(stream.get("avg_frame_rate", "0/1"))
    if rate <= 0:
        rate = Fraction(30, 1)
    return stream, float(data["format"]["duration"]), float(rate)


def frame_at(source, time_seconds, width, stream_index, vf):
    height = round(width*16/9)
    filters = vf + f",scale={width}:{height}:flags=area,showinfo"
    command = [
        "ffmpeg", "-nostdin", "-hide_banner", "-v", "info", "-xerror", "-copyts",
        "-ss", f"{time_seconds:.9f}", "-i", str(source), "-map", f"0:{stream_index}", "-an",
        "-frames:v", "1", "-vf", filters,
        "-f", "image2pipe", "-vcodec", "mjpeg", "-",
    ]
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
    match = re.search(rb"pts_time:\s*(-?[0-9.]+)", result.stderr)
    if not match or not result.stdout:
        raise ValueError(f"No frame could be decoded at {time_seconds:.3f}s")
    with Image.open(BytesIO(result.stdout)) as image:
        return image.convert("RGB"), float(match.group(1))


def preview(source, destination, start=0.0, end=None, count=10, width=216,
            crop_zoom=1.0, crop_x=.5, crop_y=.5):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if not source.is_file() or source == destination or destination.exists():
        raise ValueError("Choose an existing video and a new, separate destination folder")
    if type(count) is not int or not 2 <= count <= 40 or type(width) is not int or not 108 <= width <= 720:
        raise ValueError("Choose 2–40 frames and a width of 108–720 pixels")
    if not math.isfinite(start) or start < 0:
        raise ValueError("Start time must be finite and nonnegative")
    crop = tuple(float(x) for x in (crop_zoom, crop_x, crop_y))
    zoom, x, y = crop
    stream, duration, fps = probe(source)
    _, _, _, vf = geometry(stream, {"zoom": zoom, "x": x, "y": y})
    end = duration if end is None else float(end)
    if not math.isfinite(end) or not start < end <= duration + 1e-6:
        raise ValueError("Choose a source window within the video")
    stop = min(end, duration) - 1/fps
    if stop < start:
        stop = start
    requested = [round(t, 6) for t in np.linspace(start, stop, count)]
    stat_before = source.stat()
    source_hash = digest(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    font = ImageFont.load_default()
    columns, cell_height, caption_height = 5, round(width*16/9), 29
    cells, rows = [], []
    with TemporaryDirectory(prefix=".preview-", dir=destination.parent) as temp:
        temp = Path(temp)
        for index, timestamp in enumerate(requested, 1):
            image, decoded = frame_at(source, timestamp, width, stream["index"], vf)
            frame_name = f"frame-{index:02d}.jpg"
            image.save(temp/frame_name, quality=94)
            cells.append((frame_name, image, timestamp, decoded))
            rows.append({"frame": frame_name, "requested_seconds": timestamp,
                         "decoded_seconds": round(decoded, 6),
                         "size": list(image.size)})
        sheet = Image.new("RGB", (width*columns, (cell_height+caption_height)*((count+columns-1)//columns)), "#1b1e20")
        draw = ImageDraw.Draw(sheet)
        for i, (name, image, asked, actual) in enumerate(cells):
            col, row = i % columns, i // columns
            cell_x, cell_y = col*width, row*(cell_height+caption_height)
            image.thumbnail((width, cell_height))
            sheet.paste(image, (cell_x+(width-image.width)//2, cell_y+(cell_height-image.height)//2))
            draw.text((cell_x+4, cell_y+cell_height+6),
                      f"{i+1:02d}  src {actual:.3f}s  ask {asked:.3f}s",
                      fill="#f4f1ec", font=font)
        identity = {"schema": 1, "source_name": source.name, "source_sha256": source_hash,
                    "source_duration_seconds": duration, "window_seconds": [start, end],
                    "sample_count": count, "filter": vf, "crop": {"zoom": zoom, "x": x, "y": y}, "frames": rows,
                    "display_matrix": next((x.get("rotation") for x in stream.get("side_data_list", [])
                                             if x.get("rotation") is not None),
                                           stream.get("tags", {}).get("rotate", 0)),
                    "scope": "Sparse locator frames. Verify action, crop, colour and trim in full-rate playback."}
        sheet.save(temp/"contact-sheet.jpg", quality=94)
        identity["contact_sheet_sha256"] = digest(temp/"contact-sheet.jpg")
        identity["frame_sha256"] = {name: digest(temp/name) for name, _, _, _ in cells}
        (temp/"preview.json").write_text(json.dumps(identity, ensure_ascii=False, indent=2)+"\n", encoding="utf8")
        stat_after = source.stat()
        if ((stat_before.st_size, stat_before.st_mtime_ns) !=
                (stat_after.st_size, stat_after.st_mtime_ns) or digest(source) != source_hash):
            raise ValueError("Source changed during preview; discard this destination")
        if destination.exists():
            raise FileExistsError("Choose a new preview destination")
        temp.rename(destination)
    return {"destination": str(destination), "source_sha256": source_hash,
            "frames": count, "contact_sheet": str(destination/"contact-sheet.jpg")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--start", type=float, default=0)
    parser.add_argument("--end", type=float)
    parser.add_argument("--count", type=int, default=10)
    parser.add_argument("--width", type=int, default=216)
    parser.add_argument("--crop-zoom", type=float, default=1)
    parser.add_argument("--crop-x", type=float, default=.5)
    parser.add_argument("--crop-y", type=float, default=.5)
    args = parser.parse_args()
    print(json.dumps(preview(args.source, args.destination, args.start, args.end, args.count, args.width,
                             args.crop_zoom, args.crop_x, args.crop_y),
                     ensure_ascii=False, indent=2))
