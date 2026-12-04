"""Resolve workspace and runtime paths without changing system configuration."""
import os
from pathlib import Path
import shutil


def workspace():
    return Path(os.environ.get("AUTO_VIDEO_ROOT", Path(__file__).resolve().parents[1])).resolve()


def executable(name, root=None):
    override = os.environ.get("AUTO_VIDEO_" + name.upper())
    if override:
        resolved = shutil.which(override)
        if resolved:
            return Path(resolved)
        raise FileNotFoundError(f"Configured {name} not found: {override}")
    local = Path(root or workspace()) / "tools" / "bin" / (name + (".exe" if os.name == "nt" else ""))
    if local.is_file():
        return local
    found = shutil.which(name)
    if found:
        return Path(found)
    raise FileNotFoundError(f"Install {name} or set AUTO_VIDEO_{name.upper()}")


def font_path():
    candidates = [os.environ.get("AUTO_VIDEO_FONT"), "C:/Windows/Fonts/msyh.ttc",
                  "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    raise FileNotFoundError("Set AUTO_VIDEO_FONT to an installed font file")
