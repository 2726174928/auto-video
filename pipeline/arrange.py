"""Find diverse cuts on a phrase graph, using only observed candidate windows.

Portable script. A proposal is neither a visual observation nor approval.
"""
import argparse
import hashlib
import json
import math
import unicodedata
from pathlib import Path


def digest(path):
    with Path(path).open("rb") as f:
        h = hashlib.sha256()
        for block in iter(lambda: f.read(1024*1024), b""):
            h.update(block)
        return h.hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def num(x):
    if isinstance(x, bool) or not isinstance(x, (float, int)) or not math.isfinite(x):
        raise ValueError("Expected a finite number")
    return x


def label(x):
    if not isinstance(x, str) or not x.strip():
        raise ValueError("Missing editorial observation")
    return x.strip()


def interval(pair):
    a, b = map(num, pair)
    if not 0 <= a < b:
        raise ValueError("Invalid time span")
    return a, b


def signature(c):
    return tuple(c[x] for x in ("action", "focus", "scale", "angle"))


def validate_phrases(phrases, duration):
    """Validate full intervals, including the optional mapped source boundaries."""
    if not isinstance(phrases, list) or not phrases:
        raise ValueError("No speech boundaries")
    previous = -1
    for p in phrases:
        if not isinstance(p, dict):
            raise ValueError("Invalid speech boundary")
        label(p.get("text"))
        a, b = interval([p.get("start"), p.get("end")])
        if b > duration + 1e-6 or a < previous:
            raise ValueError("Unordered or out-of-range phrase")
        if "source_start" in p or "source_end" in p:
            u, v = interval([p.get("source_start"), p.get("source_end")])
            if abs((b-a)-(v-u)) > .00025:
                raise ValueError("Mapped phrase crosses a pause edit or changed duration")
        previous = a


def cut_frame(seconds, fps, mode="nearest"):
    if mode == "onset_floor":
        return math.floor(seconds*fps + 1e-8)
    if mode == "nearest":
        return round(seconds*fps)
    raise ValueError("Unknown speech frame quantisation")


def check_selection_state(*records):
    """Legacy projects store approval elsewhere. Never ignore an explicit hold."""
    for record in records:
        if (record.get("selection_pending", False) is not False
                or any(record.get(k, True) is not True for k in ("audio_approved", "copy_approved"))):
            raise ValueError("Pending copy or audition cannot be used for selection")


def check_script(speech, script):
    """Anchors may omit words and include nested phrases with later onsets."""
    def clean(value):
        text = unicodedata.normalize("NFKC", label(value)).casefold()
        return "".join(x for x in text if x.isalnum())

    text = clean(script)
    cursor, previous_end, last_pos = 0, 0, -1
    for phrase in speech["phrases"]:
        words = clean(phrase["text"])
        start = last_pos+1 if num(phrase["start"]) < previous_end else cursor
        pos = text.find(words, start)
        if not words or pos < 0:
            raise ValueError("Phrase missing or out of order in approved copy: " + phrase["text"])
        last_pos = pos
        previous_end = max(previous_end, num(phrase["end"]))
        cursor = max(cursor, pos+len(words))


def cost(previous, current):
    """Prefer new information. Do not reward cutting more often or louder motion."""
    a = signature(current)
    penalties = []
    if previous:
        b = signature(previous[-1])
        if a[:2] == b[:2]:
            penalties.append((5, "相邻动作和注意力重复"))
        if a[2:] == b[2:]:
            penalties.append((2, "相邻景别和机位重复"))
        if any(signature(s)[:2] == a[:2] for s in previous[:-1]):
            penalties.append((3, "回到已出现的动作与对象"))
    if len(previous) >= 2:
        trio = previous[-2:] + [current]
        if len({s["energy"] for s in trio}) == 1:
            penalties.append((2, "连续三镜动作强度相同"))
        if len({s["scale"] for s in trio}) == 1:
            penalties.append((1, "连续三镜同景别"))
        spans = [s["frames"] for s in trio]
        if max(spans) <= 1.12 * min(spans):
            penalties.append((1, "连续三镜近等长"))
    return penalties


def solve(spec, speech, limit=3, beam=256):
    """Each edge may span multiple phrases. Reject illegal edges before ranking."""
    check_selection_state(spec, speech)
    fps, duration = num(spec["fps"]), num(spec["duration"])
    if fps <= 0 or duration <= 0 or abs(duration*fps-round(duration*fps)) > 1e-5:
        raise ValueError("Use a positive whole-frame duration")
    if type(limit) is not int or not 1 <= limit <= beam:
        raise ValueError("Invalid search limit")
    if not speech.get("audio_sha256") or speech["audio_sha256"] != spec["audio_sha256"]:
        raise ValueError("Phrase times belong to another mix")
    if "duration" in speech and abs(num(speech["duration"])-duration) > .08:
        raise ValueError("Mix duration differs from the edit")
    phrases = speech["phrases"]
    validate_phrases(phrases, duration)
    onsets = [p["start"] for p in phrases]
    mode = speech.get("frame_mode", "nearest")
    cut_frame(0, fps, mode)
    # Phrase 0 owns the head room; the final sentinel owns the end of the mix.
    bounds = [0] + [cut_frame(t, fps, mode) for t in onsets[1:]] + [round(duration*fps)]
    required = set(spec.get("required", []))
    if any(type(i) is not int or not 0 <= i < len(phrases) for i in required):
        raise ValueError("Unknown required phrase")
    evidence = spec.get("required_evidence", {})
    phrase_evidence = spec.get("evidence_phrases", {})
    if not isinstance(evidence, dict) or not isinstance(phrase_evidence, dict):
        raise ValueError("Evidence must map claim ids to output windows")
    evidence = dict(evidence)
    for ident, index in phrase_evidence.items():
        if type(index) is not int or not 0 <= index < len(phrases) or ident in evidence:
            raise ValueError("Use one unambiguous evidence window per claim")
        evidence[ident] = [phrases[index]["start"], phrases[index]["end"]]
    for ident, window in evidence.items():
        label(ident)
        left, right = interval(window)
        if right > duration+1e-6 or round(right*fps) <= round(left*fps):
            raise ValueError("Claim outside the mix or shorter than one visible frame")
    edges, exclusions, seen = {}, [], set()
    trim_options = []
    for c in spec["candidates"]:
        key = label(c["key"])
        if key in seen:
            raise ValueError("Duplicate candidate key")
        seen.add(key)
        i, j = c["span"]
        if not (type(i) is type(j) is int and 0 <= i < j <= len(phrases)):
            raise ValueError("Invalid phrase span")
        for field in ("source", "action", "focus", "angle", "scale", "purpose", "entry", "landing", "observation"):
            label(c[field])
        if c.get("speed", 1) != 1 or c.get("freeze_tail_seconds"):
            raise ValueError("Automatic arrangement only supports original speed and no freezes")
        if c["energy"] not in ("quiet", "active", "accent"):
            raise ValueError("Specify observed action intensity")
        start, stop = interval(c["usable"])
        begin = num(c["in"])
        n = bounds[j] - bounds[i]
        end = begin + n/fps
        earliest, latest = start, stop-n/fps
        reason = None
        if n < 3 or begin < start or end > stop + 1e-6:
            reason = "实际可用区间不足"
        elif any(i < k < j for k in required):
            reason = "跨过指定切点"
        # The recorded visual event must occur inside the selected source trim
        # and the requested speech window. The latter can span several phrases.
        if ("event" in c) != ("window" in c):
            raise ValueError("An action event and its target window must be paired")
        claims = c.get("supports", [])
        if not isinstance(claims, list) or any(k not in evidence for k in claims):
            raise ValueError("Unknown evidence label")
        # Only explicitly reviewed shots can occupy a required demonstration.
        # New onset-floor projects cover every frame intersecting the claim.
        for ident, (left, right) in evidence.items():
            start_frame = cut_frame(left, fps, mode)
            end_frame = math.ceil(right*fps-1e-8) if mode == "onset_floor" else round(right*fps)
            if bounds[i] < end_frame and bounds[j] > start_frame and ident not in claims:
                reason = "缺少该时段的画面依据 " + ident
        if "event" in c:
            a, b = interval(c["event"])
            u, v = interval(c["window"])
            at = bounds[i]/fps
            boundary_tolerance = (.5 if mode == "nearest" else 1)/fps + 1e-6
            earliest = max(earliest, b-n/fps, at+b-v)
            latest = min(latest, a, at+a-u)
            if not (at-boundary_tolerance <= u < v <= bounds[j]/fps+boundary_tolerance and v <= duration+1e-6):
                reason = "目标声音窗口超出本镜"
            elif not reason and (a < begin or b > end+1e-6 or at+a-begin < u-1e-6 or at+b-begin > v+1e-6):
                reason = "动作落点未命中声音窗口"
        if (n >= 3 and earliest <= latest+1e-6 and not any(i < k < j for k in required)
                and reason in (None, "实际可用区间不足", "动作落点未命中声音窗口")):
            # Only offer times within the observed interval. No plan is changed.
            suggestions = sorted({round(t, 6) for t in (earliest, (earliest+latest)/2, latest,
                                  begin+6/fps, begin+12/fps)
                                  if earliest-1e-6 <= t <= latest+1e-6 and abs(t-begin) > .5/fps})
            trim_options.append({"key": key, "valid_in_range": [round(earliest, 6), round(latest, 6)],
                                 "preview_in_seconds": suggestions, "frames": n})
        if reason:
            exclusions.append({"key": key, "reason": reason})
            continue
        edge = {**c, "id": key, "source_in": begin, "speed": 1, "action_entry": c["entry"],
                "source_motion": c["action"], "at": bounds[i]/fps, "end": bounds[j]/fps, "frames": n,
                "voice_anchor": {"phrase": phrases[i]["text"], "cut_frame": bounds[i],
                                 "speech_onset": onsets[i], "speech_end": phrases[i]["end"],
                                 "offset_ms": round((bounds[i]/fps-onsets[i])*1000, 3),
                                 "frame_mode": mode, "source": speech.get("method")},
                "source_out": end, "phrase": phrases[i]["text"], "cut_frame": bounds[i]}
        edges.setdefault(i, []).append(edge)
    # Keep multiple histories per boundary. A locally appealing choice can
    # consume the only source that covers a later claim.
    states = {0: [(0, [], frozenset(), [])]}
    pruned = False
    blocked = set()
    for i in range(len(phrases)):
        paths = sorted(states.get(i, []), key=lambda x: x[0])
        pruned |= len(paths) > beam
        for penalty, path, used, notes in paths[:beam]:
            for edge in edges.get(i, []):
                identities = {edge.get("source_sha256") or edge["source"]}
                if edge.get("original_sha256"):
                    identities.add(label(edge["original_sha256"]))
                if identities & used or any(s["source"] == edge["source"] for s in path):
                    blocked.add((edge["key"], "本片已使用该源"))
                    continue
                if edge.get("match_in") and (not path or path[-1].get("match_out") != edge["match_in"]):
                    blocked.add((edge["key"], "接续状态不匹配"))
                    continue
                extra = cost(path, edge)
                detail = [{"key": edge["key"], "risk": why} for _, why in extra]
                states.setdefault(edge["span"][1], []).append(
                    (penalty + sum(x for x, _ in extra), path+[edge], used | identities, notes+detail))
    choices = []
    seen_orders = set()
    for _, path, _, notes in sorted(states.get(len(phrases), []), key=lambda x: x[0]):
        order = tuple((s["source"], s["in"], s["frames"]) for s in path)
        if order in seen_orders:
            continue
        seen_orders.add(order)
        choices.append({"shots": path, "review": notes})
        if len(choices) == limit:
            break
    return {"status": "proposed" if choices else "needs_candidates", "choices": choices,
            "trim_options": trim_options,
            "excluded": exclusions, "blocked_transitions": sorted(blocked), "pruned": pruned,
            "furthest_boundary": max(states), "audio_sha256": spec["audio_sha256"],
            "fps": fps, "duration": duration, "frame_mode": mode,
            "evidence_windows": evidence, "human_av": "pending"}


def arrange(spec_path, speech_path, audio_path, limit=None):
    hashes = [digest(path) for path in (spec_path, speech_path, audio_path)]
    spec = read(spec_path)
    if hashes[2] != spec["audio_sha256"]:
        raise ValueError("Audio hash mismatch")
    speech = read(speech_path)
    if spec.get("script"):
        check_script(speech, spec["script"])
    result = solve(spec, speech, spec.get("alternatives", 3) if limit is None else limit)
    if hashes != [digest(path) for path in (spec_path, speech_path, audio_path)]:
        raise ValueError("Arrangement inputs changed during selection")
    result.update(spec_sha256=hashes[0], speech_sha256=hashes[1])
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    for item in ("spec", "speech", "audio", "output"):
        ap.add_argument(item, type=Path)
    args = ap.parse_args()
    data = arrange(args.spec, args.speech, args.audio)
    with args.output.open("x", encoding="utf8") as out:
        json.dump(data, out, ensure_ascii=False, indent=2, allow_nan=False)
    print(data["status"])
    if not data["choices"]:
        raise SystemExit(2)
