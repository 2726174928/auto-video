"""Supply the same display-space crop geometry to preview and final render."""
import math


def geometry(stream, crop):
    rotation = float(next((x["rotation"] for x in stream.get("side_data_list", [])
                           if "rotation" in x), stream.get("tags", {}).get("rotate", 0))) % 360
    if rotation not in (0, 90, 180, 270):
        raise ValueError("Unsupported display rotation")
    w, h = stream["width"], stream["height"]
    if rotation in (90, 270):
        w, h = h, w
    if w <= 0 or h <= 0 or stream.get("sample_aspect_ratio", "1:1") not in ("1:1", "N/A"):
        raise ValueError("Use a square-pixel source or a reviewed master")
    zoom, x, y = (float(crop.get(k, default)) for k, default in (("zoom", 1), ("x", .5), ("y", .5)))
    if not all(map(math.isfinite, (zoom, x, y))) or not 1 <= zoom <= 8:
        raise ValueError("Invalid crop")
    scale = max(1080/w, 1920/h)*zoom
    sw, sh = round(w*scale/2)*2, round(h*scale/2)*2
    if not 540/sw-1e-9 <= x <= 1-540/sw+1e-9 or not 960/sh-1e-9 <= y <= 1-960/sh+1e-9:
        raise ValueError("Crop leaves the frame")
    # Crop before enlarging, avoiding huge intermediate rasters on wide sources.
    # FFmpeg's exact=1 avoids inward chroma rounding. Round only at source pixels.
    cw, ch = round(1080/scale), round(1920/scale)
    left, top = round(w*x-cw/2), round(h*y-ch/2)
    left, top = min(w-cw, max(0, left)), min(h-ch, max(0, top))
    if min(cw, ch) < 2:
        raise ValueError("Crop is too small")
    vf = f"crop={cw}:{ch}:{left}:{top}:exact=1,scale=1080:1920:flags=lanczos,setsar=1"
    return w, h, rotation, vf
