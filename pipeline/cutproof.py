"""Collect actual render evidence without approving the film or changing source media."""
from pathlib import Path
import re

from PIL import Image, ImageDraw, ImageFont

from .config import executable
from .editorial import boundary_evidence
from .io import read_json, write_json, sha256
from .media import extract_frames, probe, run
from .timeline import render_html, safe_media_path


def collect(project, video):
    project, video = Path(project).resolve(), Path(video).resolve()
    plan = read_json(project / "plan.json")
    fps = plan["fps"]
    timeline = project / "film.html"
    if timeline.read_text(encoding="utf8") != render_html(plan, project):
        raise ValueError("Timeline edits must be reconciled with the plan")
    identity = {"plan_sha256": sha256(project/"plan.json"), "timeline_sha256": sha256(timeline),
                "video_sha256": sha256(video)}
    if any(s.get("incoming", {}).get("kind", "cut") != "cut" for s in plan["shots"]):
        raise ValueError("Boundary proof requires hard cuts")
    meta = probe(video)
    stream = next(s for s in meta["streams"] if s["codec_type"] == "video")
    if int(stream.get("nb_frames", -1)) != round(fps*plan["duration"]):
        raise ValueError("Unexpected number of frames")
    out = safe_media_path(project, "最终帧检查")
    for name in ("切点证据", "渲染身份.json", "交付检查.json", "五槽剪辑脚本.md", "最终帧检查"):
        if safe_media_path(project, name).exists():
            raise FileExistsError("Preserve existing evidence, use a fresh version: " + name)
    out.mkdir()
    frames, subjects = [], []
    script = ["# " + project.name, "", "|成片秒|源与区间秒|起声|景别|机位|运动|速度|落地|下一镜实际入点|",
              "|---|---|---|---|---|---|---|---|---|"]
    for index, s in enumerate(plan["shots"]):
        a, b = round(s["at"]*fps), round(s["end"]*fps)
        if b-a < 3:
            raise ValueError("Need at least three frames per shot")
        # Include all first three frames, plus the observed event if present.
        numbers = [a, a+1, a+2, (a+b-1)//2, b-3, b-1]
        for t in s.get("direction", {}).get("event", []):
            numbers.append(max(a, min(b-1, round((s["at"]+(t-s["in"])/s["speed"])*fps))))
        subjects.append({"id": s["id"], "start": len(frames), "numbers": sorted(numbers)})
        frames.extend(sorted(numbers))
        cells = [f'{s["at"]:.3f}–{s["end"]:.3f}', f'{s["id"]} / {s["in"]:.3f}–{s["source_out"]:.3f}',
                 s.get("voice_anchor", {}).get("phrase"), s.get("shot_scale"), s.get("camera_angle"),
                 s.get("source_motion"), f'{s["speed"]:g}×', s.get("landing"),
                 plan["shots"][index+1].get("action_entry") if index+1 < len(plan["shots"]) else "结束"]
        script.append("|" + "|".join(str(x or "待核").replace("|", "／") for x in cells) + "|")
    paths = [out/f"sample-{i:03d}.jpg" for i in range(len(frames))]
    decoded = extract_frames(video, [n/fps for n in frames], paths, 216)
    font = ImageFont.truetype(plan["evidence_font"], 15)
    for j, subject in enumerate(subjects):
        sheet = Image.new("RGB", (216*len(subject["numbers"]), 414), "#f4efe6")
        draw = ImageDraw.Draw(sheet)
        for k, number in enumerate(subject["numbers"]):
            i = subject["start"]+k
            if abs(decoded[i]["decoded_seconds"] - number/fps) > .1/fps:
                raise ValueError("Unexpected sample time")
            with Image.open(paths[i]) as im:
                im.thumbnail((216, 384))
                sheet.paste(im, (k*216, 0))
            draw.text((k*216+3, 387), f'{subject["id"]}  F{number}  {number/fps:.3f}s', font=font, fill="#212529")
        subject["sheet"] = f"最终帧检查/shot-{j+1:02d}.jpg"
        sheet.save(project/subject["sheet"], quality=94)
    write_json(out/"index.json", {**identity, "subjects": subjects, "samples": decoded})
    cuts = boundary_evidence(project, video)
    check = run([executable("ffmpeg"), "-hide_banner", "-xerror", "-i", video, "-vf",
                 "blackdetect=d=0.07:pix_th=0.03,freezedetect=n=-50dB:d=0.8", "-f", "null", "-"])
    alerts = [s for s in check.stderr.decode("utf8", "replace").splitlines()
              if re.search("black_start:|freeze_(start|duration|end)", s)]
    for key, file in (("video", video), ("plan", project/"plan.json"), ("timeline", timeline)):
        if identity[key+"_sha256"] != sha256(file):
            raise ValueError("Input changed during review")
    (project/"五槽剪辑脚本.md").write_text("\n".join(script)+"\n", encoding="utf8")
    result = {**identity, "sha256": identity["video_sha256"], "black_freeze_alerts": alerts,
              "sampled_frames": len(frames), "cut_frames": len(cuts["cuts"])*6, "g3": "pending",
              "scope": "Binds the supplied render to the current plan for review, not proof of content match."}
    write_json(project/"交付检查.json", result)
    write_json(project/"渲染身份.json", identity)
    return result
