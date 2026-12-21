"""Create a local, self-contained A/B player from two verified listen reports."""
import argparse
import base64
import hashlib
import json
import math
from pathlib import Path

from arrange import digest, read, validate_phrases


def label(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Supply a nonempty label")
    return value.strip()


def build(spec_file, output):
    spec_file, output = Path(spec_file).resolve(), Path(output)
    if output.exists():
        raise FileExistsError(output)
    spec = read(spec_file)
    if len(spec["candidates"]) != 2:
        raise ValueError("Supply two labelled audition reports")
    data = {"title": label(spec["title"]), "candidates": [], "cues": []}
    reports = []
    for entry in spec["candidates"]:
        profile = spec_file.parent / entry["report"]
        if digest(profile) != entry["report_sha256"]:
            raise ValueError("Listening report changed")
        report = read(profile)
        check = report["mix_check"]
        if check["passed"] is not True or check["errors"] or "voice_to_dry" not in check["comparisons"]:
            raise ValueError("Verify mixed and dry encodes before packaging")
        track = {"name": label(entry["label"]), "audio": {}, "hashes": {}}
        for key in ("mix", "dry"):
            media = (spec_file.parent / entry[key]).read_bytes()
            sha = hashlib.sha256(media).hexdigest()
            if (sha != check["sha256"][key] or sha != report[key+"_sha256"]
                    or check["streams"][key]["codec"] != "mp3"):
                raise ValueError("Expected the verified MP3 for "+key)
            track["audio"][key] = "data:audio/mpeg;base64,"+base64.b64encode(media).decode("ascii")
            track["hashes"][key] = sha
        duration = check["streams"]["mix"]["seconds"]
        if not math.isfinite(duration) or duration <= 0 or check["streams"]["dry"]["seconds"] != duration:
            raise ValueError("Dry and mix durations differ")
        validate_phrases(report["phrases"], duration)
        track.update(duration=duration, tail=report.get("music_after_voice_seconds"),
                     review=report.get("review", []))
        data["candidates"].append(track)
        reports.append(report)
        if digest(profile) != entry["report_sha256"]:
            raise ValueError("Listening report changed during packaging")
    if data["candidates"][0]["name"] == data["candidates"][1]["name"]:
        raise ValueError("Candidates must have different labels")
    if reports[0]["mix_sha256"] == reports[1]["mix_sha256"]:
        raise ValueError("Two different auditions required")
    data["same_music"] = reports[0]["music_sha256"] == reports[1]["music_sha256"]
    data["cues"].append({"title": "完整试听", "note": "先听整段，再按相同文意对照。",
                         "text": "", "windows": [[0, x["duration"]] for x in data["candidates"]]})
    for cue in spec["cues"]:
        windows, words = [], []
        if not isinstance(cue["ranges"], list) or len(cue["ranges"]) != 2:
            raise ValueError("Each listening cue needs two ranges")
        for i, report in enumerate(reports):
            a, b = cue["ranges"][i]
            phrases = report["phrases"]
            if not (type(a) is int and type(b) is int and 0 <= a < b <= len(phrases)):
                raise ValueError("Use a half-open phrase range for each candidate")
            group = phrases[a:b]
            words.append([p["text"] for p in group])
            start = max(group[0]["start"]-.2, 0)
            duration = data["candidates"][i]["duration"]
            end = duration if cue.get("through_tail") else min(duration, max(p["end"] for p in group)+.3)
            windows.append([round(start, 5), round(end, 5)])
        if "".join(words[0]) != "".join(words[1]):
            raise ValueError("A/B ranges must refer to the same words")
        data["cues"].append({"title": label(cue["title"]), "text": "，".join(words[0]),
                             "note": label(cue["note"]), "windows": windows})
    if len(data["cues"]) < 2:
        raise ValueError("Supply at least one phrase comparison")
    template = (Path(__file__).resolve().parents[1]/"assets/compare.html").read_text(encoding="utf8")
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    html = template.replace("__AUDITION_DATA__", encoded.replace("<", "\\u003c").replace(">", "\\u003e"))
    output.parent.mkdir(exist_ok=True, parents=True)
    with output.open("x", encoding="utf8") as stream:
        stream.write(html)
    return {"file": str(output), "sha256": digest(output), "cues": len(data["cues"]),
            "embedded_mp3": 4, "network_requests": 0, "human_listening": "pending"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.spec, args.output), ensure_ascii=False))
