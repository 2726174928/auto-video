"""Portable original-speed hard-cut review render, no service or network calls."""
import argparse
from fractions import Fraction
import json
from pathlib import Path, PureWindowsPath
import subprocess
from tempfile import TemporaryDirectory

from arrange import arrange, check_script, check_selection_state, digest, read
from framing import geometry


def script(shots):
    rows = ["# 逐镜剪辑脚本", "", "|成片秒|源与区间秒|起声|景别|机位|运动|速度|落地|下一镜实际入点|",
            "|---|---|---|---|---|---|---|---|---|"]
    for i, shot in enumerate(shots):
        cells = [f'{shot["at"]:.3f}–{shot["end"]:.3f}',
                 f'{shot["source"]} / {shot["in"]:.3f}–{shot["source_out"]:.3f}',
                 shot["phrase"], shot["scale"], shot["angle"], shot["action"], "1×", shot["landing"],
                 shots[i+1]["entry"] if i+1 < len(shots) else "结束"]
        rows.append("|" + "|".join(str(x).replace("|", "／").replace("\n"," ") for x in cells) + "|")
    return "\n".join(rows)+"\n"


def probe(path):
    return json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)]))


def run(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n", *map(str, args)], check=True)


def check_picture(v, *, encoded=False):
    w, h, rotation, _ = geometry(v, {})
    if (encoded and (rotation or (w, h) != (1080, 1920))
            or any(v.get(k) != "bt709" for k in ("color_transfer", "color_space", "color_primaries"))):
        raise ValueError("Use reviewed square-pixel BT.709 SDR footage or verified masters")


def framing(candidate, video, project):
    check_picture(video)
    crop = candidate.get("crop", {"zoom": 1, "x": .5, "y": .5})
    w, h, rotation, vf = geometry(video, crop)
    review_needed = w*16 != h*9 or crop != {"zoom": 1, "x": .5, "y": .5}
    if review_needed or candidate.get("crop_review_report"):
        reference = candidate.get("crop_review_report", "")
        if (candidate.get("crop_reviewed") is not True or not candidate.get("crop_review_note")
                or not reference or Path(reference).is_absolute() or PureWindowsPath(reference).drive
                or not candidate.get("crop_review_sha256")):
            raise ValueError("Review crop for candidate "+str(candidate.get("key"))+
                             ", bind its report hash, and record a note. "
                             f"Display {w}x{h}, rotation={rotation}, crop={crop}")
        report_path = (Path(project)/reference).resolve()
        if not report_path.is_relative_to(Path(project).resolve()) or not report_path.is_file():
            raise ValueError("Crop evidence must be inside this project")
        if digest(report_path) != candidate["crop_review_sha256"]:
            raise ValueError("Crop preview report changed")
        report = read(report_path)
        if report.get("source_sha256") != candidate["source_sha256"] or report.get("crop") != crop:
            raise ValueError("Crop proxy is for different footage or framing")
        start, end = report["window_seconds"]
        if start > candidate["in"]+1e-6 or end < candidate["source_out"]-1e-6:
            raise ValueError("Crop evidence does not cover this source interval")
        if (report.get("filter") != vf or len(report.get("frame_sha256", {})) < 2):
            raise ValueError("Repeat crop preview for this geometry")
        contact_sheet = report_path.parent/"contact-sheet.jpg"
        if digest(contact_sheet) != report.get("contact_sheet_sha256"):
            raise ValueError("Crop contact sheet changed")
        for name, expected in report.get("frame_sha256", {}).items():
            frame_path = (report_path.parent/name).resolve()
            if not frame_path.is_relative_to(report_path.parent.resolve()) or digest(frame_path) != expected:
                raise ValueError("Crop preview frame changed")
    return (vf + ",format=yuv420p,setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709")


def prepare_inputs(root, audio):
    brief = read(root/"brief.json")
    check_selection_state(brief)
    if not (brief.get("copy_locked") is True and brief.get("copy") and
            brief.get("approved_script_sha256") == digest(root/"copy.txt") and
            (root/"copy.txt").read_text(encoding="utf-8-sig") == brief["copy"]):
        raise ValueError("Verify the exact approved copy in copy.txt and brief.json")
    if not brief.get("locked_audio_sha256") or digest(audio) != brief["locked_audio_sha256"]:
        raise ValueError("Use the exact approved mix")
    if (brief.get("original_audio") != "discarded" or brief.get("subtitles") or brief.get("cards")
            or tuple(brief["format"][k] for k in ("width", "height", "fps")) != (1080, 1920, 30)):
        raise ValueError("This renderer supports only 1080x1920/30, no source sound, captions or cards")
    check_script(read(root/"speech.json"), brief["copy"])
    result = arrange(root/"candidates.json", root/"speech.json", audio)
    if result["fps"] != 30 or abs(float(probe(audio)["format"]["duration"])-result["duration"]) > .08:
        raise ValueError("Mix and timeline disagree")
    spec = read(root/"candidates.json")
    choice = next((c for c in result["choices"] if
                   [s["key"] for s in c["shots"]] == spec.get("selected_keys")), None)
    if not choice:
        raise ValueError("Choose a valid path in candidates.json first")
    inputs, identities = [], set()
    for s in choice["shots"]:
        path = (root/s["source"]).resolve()
        if (Path(s["source"]).is_absolute() or not path.is_relative_to(root)
                or not path.is_file() or digest(path) != s["source_sha256"]):
            raise ValueError("Missing or changed local source: " + s["source"])
        if s["source_sha256"] in identities:
            raise ValueError("Reused source")
        identities.add(s["source_sha256"])
        info = probe(path)
        v = next(x for x in info["streams"] if x["codec_type"] == "video")
        if v.get("disposition", {}).get("attached_pic"):
            raise ValueError("Prepare a master without a cover image as the first video stream")
        framing(s, v, root)
        if s["source_out"] > float(v.get("duration", info["format"]["duration"])) + 1e-6:
            raise ValueError("Source too short")
        inputs.append(path)
    return choice["shots"], inputs, result["duration"]


def render(root, mix, output, plan_only=False):
    root, mix, output = map(lambda f: Path(f).resolve(), (root, mix, output))
    if output.exists():
        raise FileExistsError("Choose a new review folder")
    metadata = {n: digest(root/n) for n in ("brief.json", "copy.txt", "speech.json", "candidates.json")}
    shots, inputs, duration = prepare_inputs(root, mix)
    for shot in shots:
        reference = shot.get("crop_review_report")
        if reference:
            path = (root/reference).resolve()
            for file in [path, path.parent/"contact-sheet.jpg",
                         *(path.parent/f for f in read(path)["frame_sha256"])]:
                metadata[file.resolve().relative_to(root).as_posix()] = digest(file)
    output.parent.mkdir(parents=True, exist_ok=True)
    plan = {"fps": 30, "duration": duration, "duration_seconds": duration, "shots": shots,
            "human_av": "pending", "audio_sha256": digest(mix), "inputs": metadata}
    if "fades" in read(root/"brief.json").get("music", {}):
        plan["music"] = {"fades": read(root/"brief.json")["music"]["fades"]}
    if plan_only:
        with output.open("x", encoding="utf8") as stream:
            json.dump(plan, stream, ensure_ascii=False, indent=2, allow_nan=False)
        return output
    from mixcheck import verify_encoding
    with TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp)
        listing = []
        for i, (s, media) in enumerate(zip(shots, inputs)):
            part = stage/f"{i:04d}.mp4"
            video = next(x for x in probe(media)["streams"] if x["codec_type"] == "video")
            vf = framing(s, video, root)
            run("-ss", s["in"], "-i", media, "-map", "0:v:0", "-an", "-vf",
                "setpts=PTS-STARTPTS,fps=30,"+vf,
                "-frames:v", s["frames"], "-c:v", "libx264", "-crf", 16, "-preset", "veryfast",
                "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", part)
            if int(probe(part)["streams"][0]["nb_frames"]) != s["frames"]:
                raise ValueError("Insufficient decoded source frames")
            listing.extend(["file " + part.name, f'duration {s["frames"]/30:.9f}'])
        (stage/"parts.txt").write_text("\n".join(listing)+"\n", encoding="ascii")
        folder = stage/"review"
        folder.mkdir()
        target = folder/"review.mp4"
        run("-f", "concat", "-safe", 1, "-i", stage/"parts.txt", "-i", mix, "-map", "0:v:0",
            "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
            "-af", "apad", "-t", duration, "-movflags", "+faststart", target)
        run("-i", target, "-f", "null", "-")
        streams = probe(target)["streams"]
        v, a = streams
        check_picture(v, encoded=True)
        if (int(v["nb_frames"]) != round(duration*30) or Fraction(v["avg_frame_rate"]) != 30
                or a["codec_type"] != "audio" or abs(float(a["duration"])-duration) > .08):
            raise ValueError("Review output length/streams differ from the plan")
        if (any(digest(root/n) != h for n, h in metadata.items())
                or any(digest(path) != s["source_sha256"] for s, path in zip(shots, inputs))
                or digest(mix) != read(root/"brief.json")["locked_audio_sha256"]):
            raise ValueError("Inputs changed during render")
        encoded = verify_encoding(mix, target, duration=duration, expected_hashes={"reference": plan["audio_sha256"]})
        (folder/"encoding.json").write_text(json.dumps(encoded, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")
        run("-i", target, "-vn", "-ar", 24000, "-ac", 1, folder/"actual.wav")
        plan.update(video_sha256=digest(target), actual_audio_sha256=digest(folder/"actual.wav"))
        if plan["video_sha256"] != encoded["sha256"]["mix"]:
            raise ValueError("Review media changed during audio verification")
        plan["encoding_sha256"] = digest(folder/"encoding.json")
        (folder/"五槽剪辑脚本.md").write_text(script(shots), encoding="utf8")
        (folder/"plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf8")
        folder.rename(output)
    return output/"review.mp4"


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ("project", "mix", "destination"):
        ap.add_argument(name, type=Path)
    ap.add_argument("--plan-only", action="store_true", help="Write only the selected pre-review plan JSON")
    args = ap.parse_args()
    print(render(args.project, args.mix, args.destination, args.plan_only))
