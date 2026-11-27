"""Synthetic-only integration check; never touches real user footage."""
import json
import os
from pathlib import Path
import subprocess
import sys
from auto_video.runtime import tool

root = Path(__file__).resolve().parent.parent / "verification" / "smoke"
source = root / "input"
source.mkdir(parents=True, exist_ok=True)
ff, fp = tool("ffmpeg"), tool("ffprobe")


def run(args):
    subprocess.run([str(x) for x in args], check=True)


run([ff, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:duration=4", "-c:v", "libx264", source / "test.mp4"])
run([sys.executable, "-m", "auto_video", "rough", "--input", source, "--output", root / "rough", "--duration", "3", "--width", "180", "--height", "320", "--captions", "off"])
final = sorted((root / "rough").glob("*/final.mp4"))[-1]
facts = json.loads(subprocess.check_output([fp, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(final)]))
video = next(s for s in facts["streams"] if s["codec_type"] == "video")
assert (video["width"], video["height"]) == (180, 320)
assert abs(float(facts["format"]["duration"]) - 3) < .15
run([ff, "-v", "error", "-xerror", "-i", final, "-f", "null", "-"])
run([sys.executable, "-m", "auto_video", "inspect", source, root / "review"])
assert (root / "review" / "analysis" / "inventory.json").is_file()
print("PASS: synthetic rough cut, full decode and source inventory")
