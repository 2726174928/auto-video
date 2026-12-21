"""Content diagnostics from real plan annotations; unknown data stays unknown."""
import re
import statistics


def union_duration(intervals, duration):
    merged = []
    for a, b in sorted((max(0., float(a)), min(duration, float(b))) for a, b in intervals):
        if b <= a:
            continue
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(b, merged[-1][1])
        else:
            merged.append([a, b])
    return sum(b-a for a, b in merged)


def diagnostics(plan):
    duration = float(plan["duration"])
    shots = plan["shots"]
    lengths = [float(s["end"])-float(s["at"]) for s in shots]
    # Do not guess "中近景" is "中景", or infer camera angle from a crop.
    scales = [s.get("shot_size") or s.get("shot_scale") or s.get("scale") for s in shots]
    angles = [s.get("camera_angle") or s.get("angle") for s in shots]
    voice = plan.get("voice_events", [])
    intervals = [(x["at"], x.get("end", x["at"] + x.get("duration", 0))) for x in voice]
    rates = [len(re.findall(r'[\u4e00-\u9fffA-Za-z0-9]', x.get("text", ""))) / (b-a)
             for x, (a, b) in zip(voice, intervals) if b > a]
    beats = plan.get("measured_music_beats")
    cuts = [s["at"] for s in shots[1:]]
    beat_ratio = None
    if beats and cuts:
        tolerance = float(plan.get("beat_tolerance_seconds", .10))
        beat_ratio = sum(min(abs(t-b) for b in beats) <= tolerance for t in cuts) / len(cuts)
    return {"average_shot_seconds": statistics.mean(lengths), "shot_seconds": lengths,
            "medium_shot_ratio": sum(s in ("medium","中景") for s in scales)/len(shots) if all(scales) else None,
            "eye_level_ratio": sum(s in ("eye","平视") for s in angles)/len(shots) if all(s in ("eye","high","low","平视","俯拍","仰拍") for s in angles) else None,
            "speech_rate_chars_per_second": rates,
            "speech_rate_stdev": statistics.pstdev(rates) if len(rates)>1 else None,
            "non_speech_ratio": 1-union_duration(intervals, duration)/duration if voice else None,
            "beat_alignment_ratio": beat_ratio,
            "closing_intent": shots[-1].get("purpose"),
            "interpretation": "诊断参考；不猜测未标注景别/机位/拍点，不自动判创作或G3通过。语句窗内停顿不等于VAD无人声测量。"}
