"""Prepare or explicitly submit an immutable audio listening review once."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import uuid

from .io import read_json, write_json, sha256
from .ledger import record_workspace_call
from .media import probe
from .mixcheck import verify_mix


def _packet_hashes(packet):
    files = ["spec.json", "附件.json", "审查请求.txt"]
    if (packet/"混音校验.json").exists():
        files.append("混音校验.json")
    return {name: sha256(packet/name) for name in files}


def prepare(spec_path, destination):
    spec_path = Path(spec_path).resolve()
    digest_before = sha256(spec_path)
    spec = read_json(spec_path)
    entries = spec.get("attachments")
    if (not isinstance(entries, list) or not entries or not isinstance(spec.get("question"), str)
            or not spec["question"].strip()):
        raise ValueError("Supply audio attachments and the actual listening question")
    records, labels = [], set()
    for entry in entries:
        label = entry.get("label")
        if not isinstance(label, str) or not label.strip() or label != label.strip() or label in labels:
            raise ValueError("Audio labels must be nonempty and unique")
        labels.add(label)
        file = (spec_path.parent / entry["path"]).resolve()
        digest = sha256(file)
        if digest != entry.get("sha256"):
            raise ValueError("An audio attachment changed after selection")
        metadata = probe(file)
        if sum(s["codec_type"] == "audio" for s in metadata["streams"]) != 1:
            raise ValueError("Every listening attachment must contain one audio stream")
        records.append({"label": label, "file": str(file), "sha256": digest,
                        "seconds": float(metadata["format"]["duration"])})
    # Local stems are evidence, not necessarily authorised review attachments.
    # Never append them to --input without explicit attachment entries.
    checks, local = {}, {}
    for item in spec.get("mix_checks", []):
        label = item.get("label")
        if label not in labels or label in checks:
            raise ValueError("Mix checks must refer to unique selected attachments")
        record = next(r for r in records if r["label"] == label)
        paths, expected = {}, {"mix": record["sha256"]}
        for role in ("voice", "music", "premix", "master", "dry"):
            if role not in item and role not in ("voice", "music"):
                continue
            source = item.get(role, {})
            if not source.get("path") or not source.get("sha256"):
                raise ValueError("Supply bound local evidence for "+role)
            file = (spec_path.parent/source["path"]).resolve()
            paths[role] = file
            local[str(file)] = expected[role] = source["sha256"]
        checks[label] = verify_mix(mix=record["file"], expected_hashes=expected,
                                   gain_db=item.get("gain_db"), duration=item.get("duration"), **paths)
    if (sha256(spec_path) != digest_before or any(sha256(r["file"]) != r["sha256"] for r in records)
            or any(sha256(path) != digest for path, digest in local.items())):
        raise ValueError("Listening inputs changed during preparation")
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=False)
    question = ("逐附件说明实际读取范围。先根据声音转写，不从文件名或文案猜内容。"
                "发音、自然度、语气、旋律与遮蔽分别记录。时间点限于该附件时长。"
                "模型意见不构成人类连续听审批准。看不到的画面和未知声音保持未知。\n\n"
                + spec["question"] + "\n\n"
                + json.dumps([{k: r[k] for k in ("label", "seconds")} for r in records],
                             ensure_ascii=False))
    if spec.get("include_project_standards"):
        from tools.doubao_review_standards import standard_prompt
        project = (spec_path.parent / spec["project"]).resolve()
        question += "\n\n" + standard_prompt(project, destination)
    (destination / "审查请求.txt").write_text(question, encoding="utf8")
    write_json(destination / "附件.json", records)
    write_json(destination / "spec.json", spec)
    if checks:
        write_json(destination / "混音校验.json", checks)
    state = {"status": "prepared_not_submitted", "spec_sha256": digest_before,
             "packet_sha256": _packet_hashes(destination), "local_evidence": local,
             "human_listening": "pending", "network_requests": 0}
    write_json(destination / "状态.json", state)
    return destination


def submit(packet, routing_file):
    """One capture. A failed/unknown request is never automatically retried."""
    from tools.doubao_review_standards import arkcli_command
    packet = Path(packet).resolve()
    state = read_json(packet / "状态.json")
    if state["status"] != "prepared_not_submitted":
        raise ValueError("Inspect the existing review rather than resubmitting it")
    if (state.get("packet_sha256") != _packet_hashes(packet)
            or any(sha256(p) != h for p, h in state.get("local_evidence", {}).items())):
        raise ValueError("Listening packet or supporting stems changed before submission")
    records = read_json(packet / "附件.json")
    if any(sha256(r["file"]) != r["sha256"] for r in records):
        raise ValueError("Review audio changed before submission")
    endpoint = read_json(routing_file)["endpoint"]
    env = {**os.environ, "ARKCLI_NO_UPDATE_NOTIFIER": "1", "ARKCLI_CALLER_TYPE": "ai_agent",
           "ARKCLI_CALLER_NAME": "codex", "ARKCLI_SKILL_NAME": "arkcli-chat"}
    auth = subprocess.run(arkcli_command() + ["auth", "status"], env=env, capture_output=True)
    if auth.returncode or not json.loads(auth.stdout).get("logged_in"):
        raise RuntimeError("No authenticated review was submitted")
    state.update(status="started", endpoint=endpoint, network_requests=1,
                 started_at=datetime.now(timezone.utc).isoformat())
    write_json(packet / "状态.json", state)
    event = str(packet)
    record_workspace_call("arkcli", "audio-review-start", model=endpoint, status="started", event_id=event+"-start")
    command = arkcli_command()+["+chat", "--model", endpoint,
                               "--max-output-tokens", "5000", "--format", "json"]
    for record in records:
        command += ["--input", "@"+record["file"]]
    command.append((packet / "审查请求.txt").read_text(encoding="utf8"))
    try:
        with (packet / "原始返回.json").open("xb") as stdout, (packet / "stderr.log").open("xb") as stderr:
            result = subprocess.run(command, env=env, stdout=stdout, stderr=stderr, timeout=420)
        state["exit_code"] = result.returncode
        if result.returncode:
            state["status"] = "failed_or_result_unknown"
        else:
            data = read_json(packet / "原始返回.json")
            content = data.get("content")
            state.update(response_id=data.get("id"), status=data.get("status", "unspecified"), usage=data.get("usage"))
            if isinstance(content, str) and content.strip():
                (packet / "豆包听审原文.md").write_text(content, encoding="utf8")
                state["content_saved"] = True
            else:
                state["status"] = "missing_review_content"
        if (any(sha256(r["file"]) != r["sha256"] for r in records)
                or state["packet_sha256"] != _packet_hashes(packet)
                or any(sha256(p) != h for p,h in state["local_evidence"].items())):
            state["status"] = "inputs_changed_during_request"
    except BaseException:
        state["status"] = "failed_or_result_unknown"
        raise
    finally:
        state["finished_at"] = datetime.now(timezone.utc).isoformat()
        write_json(packet / "状态.json", state)
        record_workspace_call("arkcli", "audio-review", model=endpoint, status=state["status"],
                              usage=state.get("usage"), event_id=event+"-result")
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--submit", action="store_true")
    parser.add_argument("--routing", type=Path)
    args = parser.parse_args()
    if args.submit and not args.routing:
        parser.error("Explicit submission requires the existing routing file")
    packet = prepare(args.spec, args.destination)
    result = submit(packet, args.routing) if args.submit else read_json(packet / "状态.json")
    print(json.dumps({"packet": str(packet), **result}, ensure_ascii=False))


if __name__ == "__main__":
    main()
