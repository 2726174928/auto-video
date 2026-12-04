"""Read-only inventory and gated copies; historical links and media stay intact."""
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
import shutil
from .io import read_json, sha256, write_json
from .verify import require_release


def inventory(root, hash_files=False):
    root = Path(root)
    records, groups = [], defaultdict(list)
    for path in sorted(root.rglob("*.mp4")):
        if path.is_symlink():
            continue
        row = {"file": str(path), "bytes": path.stat().st_size}
        if hash_files:
            row["sha256"] = sha256(path)
            groups[row["sha256"]].append(str(path))
        records.append(row)
    return {"generated_at": datetime.now(timezone.utc).isoformat(), "count": len(records),
            "bytes": sum(r["bytes"] for r in records), "hashes_computed": hash_files,
            "exact_duplicates": [v for v in groups.values() if len(v)>1], "files": records,
            "policy": "相同大小不是重复证明；仅完整SHA256相同才计精确副本。只盘点，不删除、不移动。"}


def publish_approved(media, approval_file, destination):
    media, destination = Path(media), Path(destination)
    approval = read_json(approval_file)
    require_release(approval, media, plan=True)
    destination.mkdir(parents=True, exist_ok=True)
    target = destination/media.name
    if target.exists():
        if sha256(target) != sha256(media):
            raise FileExistsError("Destination has a different file with the same name")
        return target
    shutil.copy2(media, target)
    if sha256(target) != approval["target_sha256"]:
        raise IOError("Delivery copy hash mismatch")
    return target


def lifecycle_index(output):
    rows = []
    for file in Path(output).rglob("plan.json"):
        try:
            plan = read_json(file)
        except (ValueError, OSError):
            continue
        media = file.parent/(plan.get("name", file.parent.name)+".mp4")
        state = "draft"
        approval = file.parent/"approval.json"
        if media.is_file() and approval.is_file():
            try:
                require_release(read_json(approval), media, plan=True)
                state = "approved"
            except (ValueError, KeyError):
                state = "review_required"
        rows.append({"project": str(file.parent), "state": state, "media_exists": media.is_file(),
                     "approval_file": str(approval) if approval.exists() else None})
    return {"projects": rows, "policy": "逻辑分级，保留历史路径；没有G3记录不追溯批准。"}
