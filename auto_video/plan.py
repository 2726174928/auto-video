"""Validate and resolve reviewed plans before creating output files."""
import json
import math
from pathlib import Path

def safe_name(value):
    if not isinstance(value, str) or not value.strip() or value in (".", "..") or any(c in value for c in '<>:"/\\|?*'):
        raise ValueError("product/name must be a plain folder name")
    if value.endswith((" ", ".")) or value.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1,10)), *(f"LPT{i}" for i in range(1,10))}:
        raise ValueError("Reserved folder name")
    return value

def number(value, name, positive=False):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or (value <= 0 if positive else value < 0):
        raise ValueError(f"Invalid {name}")
    return value

def load_plan(path):
    path=Path(path).resolve()
    data=json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data,dict): raise ValueError("Plan must be an object")
    safe_name(data.get("name")); safe_name(data.get("product"))
    if (data.get("width"),data.get("height"),data.get("fps")) != (1080,1920,30): raise ValueError("Reviewed render supports 1080x1920 at 30fps")
    if data.get("source_audio") != "discard_all" or data.get("subtitles") or data.get("cards"): raise ValueError("Reviewed render requires discarded source audio and no text overlays")
    voice=data.get("voice",{})
    if not all(isinstance(voice.get(k),str) for k in ("name","rate","pitch")): raise ValueError("Missing voice configuration")
    def resolve(value):
        p=Path(value).expanduser()
        return str((path.parent/p).resolve() if not p.is_absolute() else p.resolve())
    data["workspace"]=resolve(data.get("workspace","."))
    data["music"]=resolve(data["music"])
    if not Path(data["music"]).is_file(): raise ValueError("Music file does not exist")
    if not data.get("music_source"): raise ValueError("Record music source and license")
    sections=data.get("sections")
    if not isinstance(sections,list) or not sections: raise ValueError("Plan needs sections")
    ids={}
    for section in sections:
        if not isinstance(section.get("text"),str) or not section["text"].strip(): raise ValueError("Section needs narration text")
        number(section.get("pause",0),"pause")
        section.setdefault("pause",0)
        if section.get("voice_file"):
            section["voice_file"]=resolve(section["voice_file"])
        if "voice_duration" in section: number(section["voice_duration"],"voice_duration",True)
        if not section.get("shots"): raise ValueError("Section needs reviewed shots")
        for shot in section["shots"]:
            safe_name(shot["id"])
            shot["source"]=resolve(shot["source"])
            if not Path(shot["source"]).is_file(): raise ValueError("Source file does not exist")
            if shot["id"] in ids and ids[shot["id"]] != shot["source"]: raise ValueError("Shot id maps to multiple sources")
            ids[shot["id"]]=shot["source"]
            number(shot["in"],"in");number(shot["available"],"available",True)
            if not isinstance(shot.get("hdr"),bool) or not shot.get("reason"): raise ValueError("Shots need hdr boolean and review reason")
    return data
