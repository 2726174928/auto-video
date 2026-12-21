"""Turn a chosen candidate path into input for the existing preparation pipeline."""
from pathlib import Path

from .arrange import arrange, check_script, check_selection_state, label
from .io import read_json, sha256


def compile_selection(config):
    cfg = config["arrangement"]
    if config.get("shots"):
        raise ValueError("Use a selection or manual shots, not both")
    approval = Path(cfg["approval_project"])
    state = read_json(approval / "项目状态.json")
    check_selection_state(state)
    script = approval / "文案待审.txt"
    mix = config["approved_audio"]
    if (state.get("copy_approved") is not True or state.get("audio_approved") is not True
            or sha256(script) != state.get("approved_script_sha256")
            or script.read_text(encoding="utf-8-sig") != config["text"]
            or state.get("locked_audio_sha256") != mix["sha256"]):
        raise ValueError("Missing or stale script/audio approval")
    for name in ("spec", "speech"):
        if sha256(cfg[name]) != cfg[name + "_sha256"]:
            raise ValueError("Selection input changed: " + name)
    spec = read_json(cfg["spec"])
    check_script(read_json(cfg["speech"]), config["text"])
    if config["fps"] != spec["fps"] or spec["audio_sha256"] != mix["sha256"]:
        raise ValueError("Mismatched output fps or approved audio")
    result = arrange(cfg["spec"], cfg["speech"], mix["source"])
    choice = next((x for x in result["choices"]
                   if [s["key"] for s in x["shots"]] == cfg["selected_keys"]), None)
    if not choice:
        raise ValueError("No such valid selection, compare the proposals again")
    shots = []
    used = set()
    for c in choice["shots"]:
        tag = read_json(c["tag"])
        master = Path(tag["color"]["master"])
        source_hash = sha256(tag["source"])
        if (str(tag["id"]) != c["source"] or source_hash != c["source_sha256"]
                or sha256(master) != c["master_sha256"] or source_hash in used):
            raise ValueError("Changed or reused candidate: " + c["key"])
        used.add(source_hash)
        shots.append({
            "tag": c["tag"], "in": c["in"], "frames": c["frames"], "speed": 1,
            "crop": c.get("crop", {"zoom": 1, "x": .5, "y": .5}),
            "shot_scale": c["scale"], "camera_angle": c["angle"],
            "source_motion": c["action"], "action_entry": label(c["entry"]),
            "purpose": c["purpose"], "landing": c["landing"],
            "previous_render_count": tag.get("usage_plan_count", 0),
            "voice_anchor": {**c["voice_anchor"], "cut_seconds": c["at"], "source": cfg["speech_sha256"]},
            "direction": {k: c[k] for k in ("key", "action", "focus", "energy", "observation",
                                           "event", "window", "usable", "supports") if k in c}})
    return {**config, "shots": shots, "rhythm": {
        "schema": 1, "intent": label(spec["intent"]), "contrast": label(spec["contrast"]),
        "selection_reason": label(cfg["reason"]), "speech_sha256": cfg["speech_sha256"],
        "spec_sha256": cfg["spec_sha256"], "review": choice["review"],
        "frame_mode": result["frame_mode"], "evidence_windows": result["evidence_windows"]}}
