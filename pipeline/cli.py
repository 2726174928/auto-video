"""Offline-first tools. No implicit model calls, deletion, publication or installation."""
import argparse
import json
from pathlib import Path
from .io import read_json, write_json


def main():
    ap = argparse.ArgumentParser(prog="auto-video")
    sub = ap.add_subparsers(dest="command", required=True)
    s = sub.add_parser("scout")
    s.add_argument("folder", type=Path)
    s.add_argument("destination", type=Path)
    s = sub.add_parser("arrange")
    for field in ("spec", "speech", "audio"):
        s.add_argument(field, type=Path)
    s.add_argument("--output", type=Path, required=True)
    s = sub.add_parser("rhythm")
    s.add_argument("plan", type=Path)
    s.add_argument("video", type=Path)
    for field in ("music", "voice", "output"):
        s.add_argument("--"+field, type=Path)
    s = sub.add_parser("cutproof")
    s.add_argument("project", type=Path)
    s.add_argument("video", type=Path)
    for name in ("validate", "timeline", "metrics"):
        s = sub.add_parser(name); s.add_argument("plan", type=Path)
        s.add_argument("--output", type=Path)
        if name == "validate": s.add_argument("--metadata-only", action="store_true")
    s = sub.add_parser("inventory"); s.add_argument("directory", type=Path)
    s.add_argument("--hash", action="store_true"); s.add_argument("--output", type=Path)
    s = sub.add_parser("lifecycle"); s.add_argument("directory", type=Path); s.add_argument("--output", type=Path)
    s = sub.add_parser("ledger"); s.add_argument("directory", type=Path); s.add_argument("--output", type=Path)
    s = sub.add_parser("verify"); s.add_argument("video", type=Path); s.add_argument("--output", type=Path)
    s = sub.add_parser("motion"); s.add_argument("video", type=Path); s.add_argument("plan", type=Path); s.add_argument("--output", type=Path, required=True)
    s = sub.add_parser("qc"); s.add_argument("project", type=Path); s.add_argument("video", type=Path)
    s.add_argument("--speech", type=Path, required=True); s.add_argument("--ranges", type=Path, required=True)
    s.add_argument("--resolutions", type=Path); s.add_argument("--output", type=Path)
    s = sub.add_parser("mux"); s.add_argument("master", type=Path); s.add_argument("audio", type=Path); s.add_argument("output", type=Path)
    s = sub.add_parser("prepare"); s.add_argument("config", type=Path); s.add_argument("--cache", type=Path)
    s = sub.add_parser("revise-audio"); s.add_argument("project", type=Path); s.add_argument("audio", type=Path); s.add_argument("destination", type=Path)
    s.add_argument("--master", type=Path)
    s = sub.add_parser("approve-copy"); s.add_argument("video", type=Path); s.add_argument("approval", type=Path); s.add_argument("destination", type=Path)
    a = ap.parse_args()
    if a.command in ("arrange", "rhythm") and a.output and a.output.exists():
        ap.error("Use a new output path to preserve existing evidence")
    if a.command == "scout":
        from .scout import scout
        result = scout(a.folder, a.destination)
    elif a.command == "cutproof":
        from .cutproof import collect
        result = collect(a.project, a.video)
        if result["black_freeze_alerts"]:
            print(json.dumps(result, ensure_ascii=False, indent=2))
            raise SystemExit(2)
    elif a.command == "arrange":
        from .arrange import arrange
        result = arrange(a.spec, a.speech, a.audio)
    elif a.command == "rhythm":
        from .rhythm import audit
        result = audit(a.plan, a.video, a.music, a.voice)
    elif a.command == "validate":
        from .timeline import validate_plan
        result = validate_plan(read_json(a.plan), a.plan.parent, not a.metadata_only)
    elif a.command == "timeline":
        from .timeline import write_timeline
        result = {"timeline": str(write_timeline(a.plan, a.output))}
    elif a.command == "metrics":
        from .metrics import diagnostics
        result = diagnostics(read_json(a.plan))
    elif a.command == "inventory":
        from .artifacts import inventory
        result = inventory(a.directory, a.hash)
    elif a.command == "lifecycle":
        from .artifacts import lifecycle_index
        result = lifecycle_index(a.directory)
    elif a.command == "ledger":
        from .ledger import summary
        result = summary(a.directory)
    elif a.command == "verify":
        from .verify import decode
        result = decode(a.video)
    elif a.command == "motion":
        from .motion import audit
        result = audit(a.video, read_json(a.plan), a.output)
    elif a.command == "qc":
        from .qc import check
        result = check(a.project, a.video, a.speech, a.ranges, a.resolutions, a.output)
    elif a.command == "mux":
        from .media import mux
        mux(a.master, a.audio, a.output); result = {"output": str(a.output)}
    elif a.command == "prepare":
        from .preparation import prepare
        result = prepare(a.config, a.cache)
    elif a.command == "revise-audio":
        from .revision import revise_audio
        result = revise_audio(a.project, a.audio, a.destination, a.master)
    else:
        from .artifacts import publish_approved
        result = {"output": str(publish_approved(a.video, a.approval, a.destination))}
    if getattr(a, "output", None) and a.command not in ("timeline", "mux"):
        write_json(a.output, result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if a.command == "qc" and not result['technical_delivery_ready']:
        raise SystemExit(2)
    if a.command == "arrange" and not result["choices"]:
        raise SystemExit(2)
    if a.command == "scout" and result["failures"]:
        raise SystemExit(2)
