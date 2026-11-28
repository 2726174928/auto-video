"""Optional bridge to a separately installed upstream ffmpeg-skill checkout."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
from .runtime import tool, workspace

TOOLS = ("probe", "cut", "join", "fit", "audio", "loudness", "color", "check", "look", "proxy", "render", "batch")


def command(args):
    root = os.environ.get("AUTO_VIDEO_FFMPEG_SKILL")
    if not root:
        raise ValueError("Set AUTO_VIDEO_FFMPEG_SKILL to your trusted ffmpeg-skill checkout")
    script = Path(root).expanduser().resolve() / "scripts" / (args[0] + ".py")
    if not script.is_file():
        raise FileNotFoundError(script)
    env = os.environ.copy()
    directories = []
    for name in ("ffmpeg", "ffprobe"):
        binary = Path(tool(name))
        if binary.stem.lower() != name:
            raise ValueError(f"Upstream requires the canonical executable name {name}")
        directories.append(str(binary.parent))
    env["PATH"] = os.pathsep.join([*directories, env.get("PATH", "")])
    temp = workspace() / "cache" / "ffmpeg-skill-tmp"
    temp.mkdir(parents=True, exist_ok=True)
    env.update(TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp), PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    # Preserve upstream HDR codec selection; never force an SDR codec.
    env.setdefault("FFMPEG_SKILL_ENCODE", "quality=18,preset=veryfast,hw=0")
    options = list(args[1:])
    if not any(a in options for a in ("-h", "--help", "--json", "--json-brief")):
        options.append("--json")
    return subprocess.run([sys.executable, str(script), *options], env=env).returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tool", choices=TOOLS)
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    return command([args.tool, *args.arguments])
