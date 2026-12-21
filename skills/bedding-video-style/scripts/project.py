#!/usr/bin/env python3
"""Portable local planning/evidence helper; never calls a paid service."""
import argparse
from datetime import datetime, timezone
import hashlib
from importlib.util import find_spec
import json
import math
import os
from pathlib import Path, PureWindowsPath
import shutil
import sys
import uuid

SKILL = Path(__file__).resolve().parents[1]


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_json(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def within(root, reference):
    reference = str(reference)
    if not reference or Path(reference).is_absolute() or PureWindowsPath(reference).drive:
        raise ValueError("Use a project-relative file path")
    path = (root / reference).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError("Referenced file is missing or escapes the project: " + reference)
    return path


def reject_secrets(data):
    private_keys = {"api_key", "access_key", "secret_key", "access_token", "refresh_token", "password"}
    if isinstance(data, dict):
        for key, value in data.items():
            if str(key).lower() in private_keys and value:
                raise ValueError("Remove credentials from project JSON before packaging")
            reject_secrets(value)
    elif isinstance(data, list):
        for value in data:
            reject_secrets(value)


def init(root):
    names = ("brief.json", "storyboard.json", "acceptance.json")
    if any((root / name).exists() for name in names):
        raise FileExistsError("Existing planning files are preserved; edit them in place")
    # Check all conflicts before making directories or writing any template.
    for name in ("input", "audio", "output", "verification", "review"):
        if (root / name).exists() and not (root / name).is_dir():
            raise FileExistsError("A file occupies a planned directory: " + name)
    root.mkdir(parents=True, exist_ok=True)
    for name in ("input", "audio", "output", "verification", "review"):
        (root / name).mkdir(exist_ok=True)
    for name in names:
        shutil.copyfile(SKILL / "assets" / name, root / name)
    brief = read_json(root / "brief.json")
    brief["project_name"] = root.name
    write_json(root / "brief.json", brief)
    return {"status": "initialized", "project": str(root), "network_requests": 0}


def doctor(root):
    return {
        "project": str(root),
        "python": sys.version.split()[0],
        "tools": {name: shutil.which(name) for name in ("ffmpeg", "ffprobe", "arkcli", "node", "openfilm")},
        "python_packages": {"numpy": find_spec("numpy") is not None, "Pillow": find_spec("PIL") is not None},
        "planning_files": {name: (root / name).is_file() for name in ("brief.json", "storyboard.json", "acceptance.json")},
        "credential_environment_present": {name: bool(os.environ.get(name)) for name in ("ARK_API_KEY", "DOUBAO_TTS_API_KEY")},
        "credential_note": "Only presence is checked. An absent variable does not exclude a configured secure store.",
        "authentication_checked": False,
        "network_requests": 0,
    }


def number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(name + " must be a finite number")
    return value


def validate_plan(root, brief, plan):
    if not all(isinstance(brief.get(k), str) and brief[k].strip() for k in ("project_name", "objective", "copy")):
        raise ValueError("Fill project_name, objective and copy before creating a review packet")
    shots = plan.get("shots")
    if not isinstance(shots, list) or not shots:
        raise ValueError("Fill the shot plan before creating a review packet")
    duration = number(plan.get("duration_seconds"), "duration_seconds")
    fps = number(brief.get("format", {}).get("fps"), "fps")
    if duration <= 0 or fps <= 0:
        raise ValueError("Duration and fps must be positive")
    previous = 0.0
    identities, shot_ids, sources = set(), set(), []
    for shot in shots:
        ident = shot.get("id")
        if not ident or ident in shot_ids or not str(shot.get("purpose", "")).strip():
            raise ValueError("Each shot needs a unique id and a viewing purpose")
        shot_ids.add(ident)
        source = within(root, shot.get("source", ""))
        identity = digest(source)
        if shot.get("source_sha256") and identity != shot["source_sha256"]:
            raise ValueError("Source changed after selection")
        if brief.get("same_source_once", True) and identity in identities:
            raise ValueError("The same source content is used more than once")
        identities.add(identity)
        at, end, begin, finish, speed = [number(shot.get(k), k) for k in ("at", "end", "source_in", "source_out", "speed")]
        if abs(at - previous) > 1e-6 or end <= at or begin < 0 or finish <= begin or speed <= 0:
            raise ValueError("Invalid source bounds or a gap/overlap in shot timing")
        if abs((finish - begin) / speed - (end - at)) > 1 / fps + 1e-6:
            raise ValueError("Source duration, speed and output duration disagree")
        if abs((end-at)*fps-round((end-at)*fps)) > 1e-5:
            raise ValueError("Use whole output frames for each shot")
        previous = end
        sources.append({"shot_id": ident, "path": source.relative_to(root).as_posix(), "sha256": identity, "bytes": source.stat().st_size})
    if abs(previous-duration) > 1e-6:
        raise ValueError("Final shot end differs from plan duration")
    return sources


def packet(root, stage, media, plan_file="storyboard.json"):
    brief, plan = read_json(root / "brief.json"), read_json(within(root, plan_file))
    reject_secrets(brief)
    reject_secrets(plan)
    sources = validate_plan(root, brief, plan)
    files = [within(root, ref) for ref in media]
    if plan.get("inputs"):
        if brief.get("locked_audio_sha256") != plan.get("audio_sha256"):
            raise ValueError("Plan does not use the current audio lock")
        if stage == "post" and plan.get("encoding_sha256"):
            proof = within(root, Path(plan_file).parent / "encoding.json")
            if digest(proof) != plan["encoding_sha256"]:
                raise ValueError("Encoding check changed after export")
            encoded = read_json(proof)
            if (encoded.get("passed") is not True or encoded.get("sha256") != {
                    "mix": plan["video_sha256"], "reference": plan["audio_sha256"]}):
                raise ValueError("Encoding proof belongs to another export")
        if stage == "pre" and not any(digest(f) == plan.get("audio_sha256") for f in files):
            raise ValueError("Pre-review needs the exact approved mix")
        if stage == "post" and not (plan.get("video_sha256") and plan.get("actual_audio_sha256")):
            raise ValueError("Post-review requires a completed render plan")
        for name, expected in plan["inputs"].items():
            if digest(within(root, name)) != expected:
                raise ValueError("Render metadata changed after export")
    if stage == "post":
        video = {".mp4", ".mov", ".webm", ".mkv"}
        audio = {".wav", ".mp3", ".m4a", ".flac", ".ogg"}
        if not any(p.suffix.lower() in video for p in files) or not any(p.suffix.lower() in audio for p in files):
            raise ValueError("Post-review needs the actual video and a separate audio file")
        for key, types in (("video_sha256", video), ("actual_audio_sha256", audio)):
            if plan.get(key) and not any(p.suffix.lower() in types and digest(p) == plan[key] for p in files):
                raise ValueError("Post-review attachment differs from this render")
    sections, standards = [], []
    for name in ("style-baseline.md", "review-standard.md"):
        path = SKILL / "references" / name
        standards.append({"file": name, "sha256": digest(path)})
        sections.append(path.read_text(encoding="utf-8"))
    manifest = {
        "stage": stage,
        "status": "prepared_not_submitted",
        "network_requests": 0,
        "standards": standards,
        "source_files": sources,
        "attachments": [{"path": f.relative_to(root).as_posix(), "sha256": digest(f), "bytes": f.stat().st_size} for f in files],
        "limits": "File hashes and plan arithmetic checked; decoding, model reading and human continuous review remain separate.",
    }
    # Create the directory only after all validation, so failed attempts leave no partial packet.
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    folder = root / "review" / (stage + "_" + stamp + "_" + uuid.uuid4().hex[:6])
    folder.mkdir(parents=True)
    for record in standards:
        shutil.copyfile(SKILL / "references" / record["file"], folder / record["file"])
    write_json(folder / "brief.json", brief)
    write_json(folder / "storyboard.json", plan)
    write_json(folder / "manifest.json", manifest)
    text = "本次审查阶段：" + stage + "。先说明每个附件是否实际可读；能读音频时先转写首句。\n"
    text += "按本次用户上下文优先的原则审查，不得从文件名或抽帧猜测听感。\n\n"
    text += "\n\n".join(sections)
    text += "\n\n## 当前项目\n" + json.dumps(brief, ensure_ascii=False, indent=2)
    text += "\n\n## 当前分镜\n" + json.dumps(plan, ensure_ascii=False, indent=2)
    text += "\n\n## 附件与范围\n" + json.dumps(manifest, ensure_ascii=False, indent=2)
    (folder / "prompt.md").write_text(text, encoding="utf-8")
    return {"status": manifest["status"], "folder": str(folder), "attachment_count": len(files), "network_requests": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "doctor", "packet"))
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--stage", choices=("pre", "post"))
    parser.add_argument("--media", action="append", default=[])
    parser.add_argument("--plan", default="storyboard.json", help="Project-relative plan for a review packet")
    args = parser.parse_args()
    root = args.project.expanduser().resolve()
    if args.action == "packet" and args.stage is None:
        parser.error("packet requires --stage")
    try:
        result = init(root) if args.action == "init" else doctor(root) if args.action == "doctor" else packet(root, args.stage, args.media, args.plan)
    except (ValueError, OSError, TypeError, KeyError) as exc:
        print(json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
