"""Time-localised rhythm diagnostics for a finished film, never an aesthetic grade."""
import argparse
import json
import math
from pathlib import Path
import shutil
import subprocess

import numpy as np

if __package__:
    from .arrange import validate_phrases
    from .config import executable
    from .io import read_json, sha256
    from .mixcheck import verify_mix
else:
    from arrange import digest as sha256, read as read_json, validate_phrases
    from mixcheck import verify_mix

    def executable(name):
        return shutil.which(name) or name


def decode(path, kind, fps=30):
    params = (["-map", "0:v:0", "-vf", f"fps={fps},scale=90:160:flags=area,format=gray",
               "-f", "rawvideo"] if kind == "video" else
              ["-map", "0:a:0", "-ac", "1", "-ar", "16000", "-f", "f32le"])
    raw = subprocess.check_output([str(executable("ffmpeg")), "-v", "error", "-xerror",
                                   "-i", str(path), *params, "-"])
    if kind == "video":
        return np.frombuffer(raw, dtype=np.uint8).reshape(-1, 160, 90)
    return np.frombuffer(raw, dtype="<f4")


def db(samples):
    if not len(samples) or not np.isfinite(samples).all():
        raise ValueError("Missing or invalid audio samples")
    return round(10*math.log10(max(1e-12, float(np.mean(np.square(samples, dtype=float))))), 2)


def levels(samples, start, end):
    return db(samples[round(start*16000):round(end*16000)])


def sound_profile(samples, duration, exclude=(0, 0)):
    """Half-second levels. Exclude fades from the music contrast measurement."""
    if (not math.isfinite(duration) or duration <= 0 or not len(samples)
            or not np.isfinite(samples).all() or abs(len(samples)/16000-duration) > .08):
        raise ValueError("Missing, invalid or misaligned audio on the timeline")
    lead, tail = exclude
    if not math.isfinite(lead+tail) or min(lead, tail) < 0 or lead+tail >= duration:
        raise ValueError("Invalid fades")
    curve = [levels(samples, t/2, (t+1)/2) for t in range(math.floor(duration*2))]
    interior = [v for i, v in enumerate(curve) if i/2 >= lead and (i+1)/2 <= duration-tail]
    spread = None
    if len(interior) >= 6:
        low, high = np.percentile(interior, [10, 90])
        spread = round(float(high-low), 2)
    return {"rms_dbfs_500ms": curve, "interior_p90_p10_db": spread, "excluded_seconds": list(exclude)}


def _pitch(samples):
    """Approximate voiced F0 landmark only. Reject weak and aperiodic frames."""
    x = np.asarray(samples, dtype=float)
    x = x - x.mean()
    if len(x) < 480 or np.mean(x*x) < 1e-5:
        return None
    corr = np.correlate(x, x, "full")[len(x)-1:len(x)+200]
    peaks = np.flatnonzero((corr[1:-1] > corr[:-2]) & (corr[1:-1] >= corr[2:]))+1
    peaks = peaks[(peaks >= 32) & (corr[peaks] >= .5*corr[0])]
    if not len(peaks):
        return None
    return round(16000 / int(peaks[np.argmax(corr[peaks])]), 1)


def phrase_profile(voice, music, phrases, duration):
    """Localise emphasis and changes of register. Never grade diction or tone."""
    validate_phrases(phrases, duration)
    rows = []
    for i, p in enumerate(phrases):
        a, b = p["start"], p["end"]
        start, end = round(a*16000), round(b*16000)
        v, m = voice[start:end], music[start:end]
        if not len(v) or len(v) != len(m):
            raise ValueError("Unmeasurable speech interval")
        frames = [v[j:j+640] for j in range(0, len(v)-639, 320)]
        pitches = [f for f in map(_pitch, frames) if f is not None]
        peak = int(np.argmax([db(frame) for frame in frames])) if frames else 0
        row = {"text": p["text"], "start": a, "end": b, "voice_dbfs": db(v),
               "music_dbfs": db(m), "margin_db": round(db(v)-db(m), 2),
               "energy_peak_seconds": round(a+peak*.02+min(.02, (b-a)/2), 4),
               "voiced_windows": len(pitches), "pitch_p10_p50_p90_hz": None,
               "gap_to_next_seconds": None, "verification": p.get("verification", "estimated")}
        if len(pitches) >= 4:
            row["pitch_p10_p50_p90_hz"] = np.percentile(pitches, [10, 50, 90]).round(1).tolist()
            quarter = max(1, len(pitches)//4)
            row["pitch_head_tail_hz"] = [round(float(np.median(x)), 1)
                                         for x in (pitches[:quarter], pitches[-quarter:])]
        if i+1 < len(phrases) and phrases[i+1]["start"] >= b:
            row["gap_to_next_seconds"] = round(phrases[i+1]["start"]-b, 4)
        rows.append(row)
    return rows


def music_changes(music, duration, fades):
    """Spectral change and attack locations, excluding fades and level-only changes."""
    head, tail = fades
    start, stop = round(head*16000), min(len(music), round((duration-tail)*16000))
    data = music[start:stop]
    if len(data) < 1600:
        return []
    frames = np.lib.stride_tricks.sliding_window_view(data, 800)[::400]
    spectrum = abs(np.fft.rfft(frames*np.hanning(800), axis=1))[:, 3:301]
    spectrum /= np.maximum(1e-9, spectrum.sum(axis=1, keepdims=True))
    flux = np.maximum(0., np.diff(spectrum, axis=0)).sum(axis=1)
    result = []
    for index in np.argsort(-flux):
        at = round((start+400*(int(index)+2))/16000, 4)
        if flux[index] < .08:
            break
        if all(abs(row["at"]-at) >= .6 for row in result):
            result.append({"at": at, "spectral_flux": round(float(flux[index]), 4)})
        if len(result) == 8:
            break
    return sorted(result, key=lambda row: row["at"])


def audition_profile(voice, music, duration, fades, phrases=None):
    """Find monotonous gaps, weak contrast and masking candidates before lock."""
    result = {"voice": sound_profile(voice, duration), "music": sound_profile(music, duration, fades),
              "review": [], "human_listening": "pending",
              "scope": "单声道20ms低电平含弱音。40ms基频估算可能倍频或漏检，能量峰不等于重音。"
                       "频谱变化可来自配器、旋律或噪声，须回听原段。"}
    count = min(len(voice), len(music), round(duration*16000)) // 320
    if not count:
        raise ValueError("Missing audio")
    def envelope(x):
        samples = x[:count*320].reshape(count, 320)
        return 10*np.log10(np.maximum(1e-12, (samples.astype(float)**2).mean(axis=1)))
    dry, bed = envelope(voice), envelope(music)
    if max(dry) < -65 or max(bed) < -85:
        raise ValueError("Silent voice or music stem")
    threshold = max(-55, float(np.percentile(dry, 95))-26)
    result["quiet_dbfs"] = round(threshold, 2)
    gaps = []
    for a, b in np.flatnonzero(np.diff(np.r_[False, dry < threshold, False])).reshape(-1, 2):
        if 0 < a and b < count and b-a >= 9:
            gaps.append([a/50, b/50])
    result["internal_quiet"] = gaps
    active = np.flatnonzero(dry >= threshold)
    if len(active):
        result["active_span_seconds"] = [int(active[0])/50, (int(active[-1])+1)/50]
        result["music_after_voice_seconds"] = round(duration-(int(active[-1])+1)/50, 3)
    result["music"]["spectral_changes"] = music_changes(music, duration, fades)
    if phrases is not None:
        result["phrases"] = phrase_profile(voice, music, phrases, duration)
    for i in range(2, len(gaps)):
        group = gaps[i-2:i+1]
        if np.ptp([b-a for a, b in group]) <= .06 + 1e-6:
            result["review"].append([group[0][0], group[-1][1], "三次低电平间隔近等长，试听是否机械停顿"])
    # Compare active-window energy rather than medians of weak consonants.
    margins = []
    for i in range(0, count-24, 25):
        spoken = dry[i:i+25] >= threshold
        if spoken.sum() >= 10:
            v = voice[320*i:320*(i+25)].reshape(-1, 320)[spoken]
            m = music[320*i:320*(i+25)].reshape(-1, 320)[spoken]
            margin = round(db(v)-db(m), 2)
            margins.append([i/50, margin])
            if margin < 3:
                result["review"].append([i/50, (i+25)/50, "人声与伴奏电平接近，试听是否遮字"])
    result["active_margin_db"] = margins
    spread = result["music"]["interior_p90_p10_db"]
    if spread is not None and spread < 2:
        result["review"].append([fades[0], duration-fades[1], "去淡入淡出后伴奏电平变化小，试听旋律与配器"])
    return result


def screen_audition(voice, music, mix, fades, *, phrases=None, **checks):
    """Use the same native-channel verification in the studio and portable tool."""
    verified = verify_mix(voice, music, mix, **checks)
    seconds = verified["streams"]["voice"]["seconds"]
    result = audition_profile(decode(voice, "audio"), decode(music, "audio"), seconds, fades, phrases)
    for name, path in (("voice", voice), ("music", music), ("mix", mix),
                       *((k, checks.get(k)) for k in ("premix", "master", "dry"))):
        if path is not None and sha256(path) != verified["sha256"][name]:
            raise ValueError("Audio changed during listening analysis")
    result.update({k+"_sha256": h for k, h in verified["sha256"].items()})
    result["mix_check"] = verified
    return result


def internal_motion(frames):
    # Exclude hard cuts by passing only a single shot. Subtract mean exposure
    # delta per pair. Keep a second channel for local hand/fabric movement.
    if len(frames) < 2:
        raise ValueError("At least two frames needed per shot")
    diff = np.diff(frames.astype(np.float32), axis=0)
    diff -= diff.mean(axis=(1, 2), keepdims=True)
    tiles = np.abs(diff).reshape(len(diff), 16, 10, 9, 10).mean(axis=(2, 4))
    return tiles.mean(axis=(1, 2)), np.percentile(tiles, 95, axis=(1, 2))


def layout(frames):
    # Multiple samples protect against a single matching pose at a cut.
    samples = frames[[int((len(frames)-1)*t) for t in (.2, .5, .8)]]
    return samples.astype(float).reshape(3, 16, 10, 9, 10).mean(axis=(2, 4)).reshape(3, -1)


def similar(a, b):
    dif = np.abs(a-b).mean(axis=1)
    x, y = a-a.mean(axis=1, keepdims=True), b-b.mean(axis=1, keepdims=True)
    corr = (x*y).sum(axis=1) / np.maximum(1e-8, np.linalg.norm(x, axis=1)*np.linalg.norm(y, axis=1))
    return int(np.sum((dif <= 3) | ((dif < 19) & (corr > .91)))) >= 2


def analyse(plan, frames, mix, music=None, voice=None):
    fps = plan["fps"]
    duration = plan.get("duration", plan.get("duration_seconds"))
    if not math.isfinite(fps) or fps <= 0 or not math.isfinite(duration) or duration <= 0:
        raise ValueError("Invalid fps/duration")
    if len(frames) != round(duration*fps) or abs(duration*fps-len(frames)) > 1e-5:
        raise ValueError("Decoded frame count disagrees with timeline")
    shots = plan["shots"]
    rows, signals, layouts, issues, floor = [], [], [], [], 0
    sound = {"mix": sound_profile(mix, duration)}
    if voice is not None:
        sound["voice"] = sound_profile(voice, duration)
    if music is not None:
        f = plan.get("music", {}).get("fades", {})
        fades = (f.get("in_seconds", 0), f.get("out_seconds", 0)+f.get("tail_silence_seconds", 0))
        sound["music"] = sound_profile(music, duration, fades)
        if voice is not None:
            sound["audition"] = audition_profile(voice, music, duration, fades)

    def risk(code, a, b, message):
        issues.append({"id": f"rhythm-{code}-{a}-{b}", "at": round(a/fps, 3),
                       "end": round(b/fps, 3), "detail": message})

    for i, s in enumerate(shots):
        a, b = round(s["at"]*fps), round(s["end"]*fps)
        if a != floor or b > len(frames) or b <= a or max(abs(a-s["at"]*fps), abs(b-s["end"]*fps)) > 1e-5:
            raise ValueError("Shot boundaries must be continuous whole frames")
        floor = b
        motion, local = internal_motion(frames[a:b])
        signals.append(motion)
        layouts.append(layout(frames[a:b]))
        window = min(len(motion), max(1, round(fps*.4)))
        smooth = np.convolve(motion, np.ones(window)/window, "valid")
        peak = int(smooth.argmax())
        direction = s.get("direction", s)
        row = {"id": str(s["id"]), "first": a, "stop": b,
               "scale": s.get("shot_scale") or s.get("scale") or s.get("shot_size"),
               "action": direction.get("action"), "focus": direction.get("focus"),
               "energy": direction.get("energy"), "phrase": s.get("voice_anchor", {}).get("phrase") or s.get("phrase"),
               "motion": round(float(motion.mean()), 3), "local_motion": round(float(local.mean()), 3),
               "peak_window": [round((a+peak)/fps, 3), round((a+peak+window)/fps, 3)],
               "peak_motion": round(float(smooth[peak]), 3),
               "mix_dbfs": levels(mix, a/fps, b/fps)}
        if "event" in direction:
            row["observed_source_event_mapped"] = [
                round(s["at"]+(t-s["in"])/s.get("speed", 1), 4) for t in direction["event"]]
            row["target"] = direction["window"]
            left, right = row["observed_source_event_mapped"]
            u, v = row["target"]
            if not (s["at"]-1e-4 <= left < right <= s["end"]+1e-4
                    and u-1e-4 <= left and right <= v+1e-4):
                raise ValueError("Observed action misses its source trim or speech window: "+row["id"])
            row["motion_peak_overlaps_event"] = row["peak_window"][0] < right and row["peak_window"][1] > left
        if i and "speech_onset" in s.get("voice_anchor", {}):
            row["cut_minus_onset_ms"] = round(1000*(s["at"]-s["voice_anchor"]["speech_onset"]), 3)
        if voice is not None and music is not None:
            row["voice_dbfs"] = levels(voice, a/fps, b/fps)
            row["music_dbfs"] = levels(music, a/fps, b/fps)
        rows.append(row)
        if i and similar(layouts[i-1], layouts[i]):
            risk("layout", rows[i-1]["first"], b, "相邻构图接近，核对是否重复同一观看信息或有意动作匹配")
        if i >= 2:
            trio = rows[-3:]
            spans = [x["stop"]-x["first"] for x in trio]
            if max(spans) <= min(spans)*1.12:
                risk("pulse", trio[0]["first"], b, "连续三镜近等长，回看是否与口播形成机械重复")
            for key, note in (("scale", "景别"), ("energy", "标注动作强度")):
                if row[key] and len({x[key] for x in trio}) == 1:
                    risk(key, trio[0]["first"], b, "连续三镜相同"+note+"，核实是否仍有信息递进")
        if row["action"] and row["focus"]:
            prev = next((r for r in rows[:-1] if (r["action"], r["focus"]) ==
                         (row["action"], row["focus"])), None)
            if prev:
                risk("repeat", prev["first"], b, "同动作同对象再次出现，核实是否有意呼应")
    if not rows or floor != len(frames):
        raise ValueError("Missing shots or incomplete timeline")
    # Relative to this film, not to other products or shooting conditions.
    baseline = float(np.percentile(np.concatenate(signals), 75))
    threshold = max(.15, .25*baseline)
    for row, signal in zip(rows, signals):
        smooth_width = min(len(signal), max(1, round(.2*fps)))
        quiet = np.convolve(signal, np.ones(smooth_width)/smooth_width, "valid") < threshold
        boundaries = np.flatnonzero(np.diff(np.r_[False, quiet, False]))
        for start, end in boundaries.reshape(-1, 2):
            a = int(row["first"]+start)
            b = int(row["first"]+end+smooth_width-1)
            if b-a >= round(1.2*fps):
                risk("quiet", a, b, "持续弱变化，核对局部触感、受光变化或片尾微动")
    strengths = [r["motion"] for r in rows]
    # Merge overlapping runs without repeatedly flagging the same plateau.
    start = 0
    spans = []
    for stop in range(len(rows)):
        while start < stop:
            part = strengths[start:stop+1]
            if max(part) <= max(.2, 1.35*min(part)):
                break
            start += 1
        a, b = rows[start]["first"], rows[stop]["stop"]
        if stop-start >= 2 and b-a >= 4*fps:
            if spans and a == spans[-1][0]:
                spans[-1][1] = b
            else:
                spans.append([a, b])
    for a, b in spans:
        if any(c <= a and d >= b and (c, d) != (a, b) for c, d in spans):
            continue
        risk("uniform", a, b, "连续多镜平均运动量接近，核对局部高点、辨认时间和动作递进")
    spread = sound.get("music", {}).get("interior_p90_p10_db")
    if spread is not None and spread < 2:
        risk("music", 0, floor, "排除淡入淡出后伴奏电平变化小，听辨旋律和配器是否仍在推进")
    return {"schema": 1, "rows": rows, "risks": issues, "sound": sound,
            "weak_motion_threshold": round(threshold, 4), "g3_human_continuous_av": "pending",
            "scope": "90×160 灰度，按计划帧率，镜内差分扣除整体亮度位移。局部为分块 P95。"
                     "机位、光影、动作语义和听感需回看。分轨读自另附文件，混音读自成片。RMS 不是响度或节拍。"}


def audit(plan_path, video, music=None, voice=None):
    paths = {key: path for key, path in (("video", video), ("plan", plan_path),
             ("music", music), ("voice", voice)) if path}
    hashes = {key: sha256(path) for key, path in paths.items()}
    plan = read_json(plan_path)
    if plan.get("video_sha256") and plan["video_sha256"] != hashes["video"]:
        raise ValueError("Video hash differs from the selected review render")
    verified = (verify_mix(voice, music, video, duration=plan.get("duration", plan.get("duration_seconds")))
                if voice and music else None)
    report = analyse(plan, decode(video, "video", plan["fps"]), decode(video, "audio"),
                     decode(music, "audio") if music else None, decode(voice, "audio") if voice else None)
    if hashes != {key: sha256(path) for key, path in paths.items()}:
        raise ValueError("Rhythm inputs changed during analysis")
    report["hashes"] = hashes
    report["mix_check"] = verified
    report["mix_check_status"] = "verified" if verified else "unverified_missing_stems"
    return report


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ("plan", "video", "output"):
        ap.add_argument(name, type=Path)
    ap.add_argument("--music", type=Path)
    ap.add_argument("--voice", type=Path)
    args = ap.parse_args()
    report = audit(args.plan, args.video, args.music, args.voice)
    with args.output.open("x", encoding="utf8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2, allow_nan=False)
    print(json.dumps(report["risks"], ensure_ascii=False))
