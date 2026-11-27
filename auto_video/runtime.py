"""Portable runtime discovery. Never embeds a developer machine path."""
import os
import shutil
from pathlib import Path
from PIL import ImageFont

def workspace():
    return Path(os.environ.get("AUTO_VIDEO_WORKSPACE", Path.cwd())).resolve()

def tool(name):
    override = os.environ.get("AUTO_VIDEO_" + name.upper())
    if override:
        path = Path(override).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Invalid {name} executable: {path}")
        return str(path)
    result = shutil.which(name)
    if result:
        return result
    raise FileNotFoundError(f"Install FFmpeg with {name} on PATH or set AUTO_VIDEO_{name.upper()}")

def font_path(size):
    override = os.environ.get("AUTO_VIDEO_FONT")
    candidates = [override, "DejaVuSans.ttf", "Arial.ttf"]
    for path in candidates:
        if not path:
            continue
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    return ImageFont.load_default()
