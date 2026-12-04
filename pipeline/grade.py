"""Colour master admission and cache identity; never infer visual quality from a hash."""
from .io import fingerprint, sha256


def cache_identity(source, parameters, lut=None):
    import hashlib
    import json
    data = {"source": fingerprint(source), "parameters": parameters,
            "lut_sha256": sha256(lut) if lut else None}
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def require_master_review(record, media):
    if record.get("target_sha256") != sha256(media):
        raise ValueError("Master changed after colour review")
    if record.get("cross_shot_tone") != "通过" or record.get("within_shot_stability") != "通过":
        raise ValueError("Master needs consistent shot colour and no visible within-shot shifts")
    if not record.get("evidence") or not record.get("reviewer"):
        raise ValueError("Colour review needs evidence and a reviewer")
    return True
