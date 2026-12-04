"""Technical checks and explicit human release gates are independent."""
from .config import executable
from .io import sha256
from .media import probe, run


def decode(path):
    run([executable("ffmpeg"), "-v", "error", "-i", path, "-f", "null", "-"])
    metadata = probe(path)
    return {"sha256": sha256(path), "full_decode": "passed", "metadata": metadata,
            "continuous_human_av": "待验"}


def require_release(record, media, plan=None):
    if record.get("target_sha256") != sha256(media):
        raise ValueError("Approval is for a different video hash")
    gates = {g["id"]: g for g in record.get("gates", [])}
    if any(gates.get(f"G{i}", {}).get("status") != "通过" for i in range(5)):
        raise ValueError("G0–G4 must all pass; metrics cannot replace gates")
    if not all(gates[f"G{i}"].get("reviewer") and gates[f"G{i}"].get("evidence") for i in range(5)):
        raise ValueError("Each gate needs reviewer and evidence")
    g3 = gates["G3"]
    if g3.get("reviewer_type") not in ("human", "user") or not g3.get("continuous_av"):
        raise ValueError("G3 requires actual human continuous viewing and listening")
    if any(x.get("status") not in ("closed", "关闭", "已关闭") and x.get("severity") in ("P0", "P1")
           for x in record.get("issues", [])):
        raise ValueError("Unresolved P0/P1 issue")
    if plan is not None:
        color = record.get("master_color", {})
        from .grade import require_master_review
        require_master_review(color, media)
    return True
