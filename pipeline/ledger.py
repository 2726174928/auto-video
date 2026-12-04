"""Append-only per-event files avoid concurrent ledger overwrites and redact payloads."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import uuid
from .io import write_json


def record_call(root, provider, operation, model=None, usage=None, status="unknown",
                event_id=None, price=None):
    # Never accept prompt/audio/path/credential bodies. Unknown prices are not zero cost.
    usage = usage or {}
    if isinstance(usage.get("usage"), dict):
        usage = usage["usage"]
    allowed = ("prompt_tokens", "completion_tokens", "total_tokens", "text_words", "input_tokens", "output_tokens")
    clean = {k: v for k, v in usage.items() if k in allowed and isinstance(v, (int, float)) and v >= 0}
    identity = str(event_id or uuid.uuid4())
    name = hashlib.sha256(identity.encode()).hexdigest() + ".json"
    path = Path(root) / "events" / name
    if path.exists():
        return path
    amount = None
    if price is not None:
        unit, rate = price["unit"], float(price["cny_per_unit"])
        if unit in clean:
            amount = clean[unit] * rate
    data = {"event_id": identity, "recorded_at": datetime.now(timezone.utc).isoformat(),
            "provider": provider, "operation": operation, "model": model, "status": status,
            "usage": clean, "amount_cny": amount, "price_source": price.get("source") if price else None}
    write_json(path, data)
    return path


def summary(root):
    events = [json.loads(p.read_text(encoding="utf8")) for p in (Path(root)/"events").glob("*.json")]
    totals = {}
    for e in events:
        for k, v in e["usage"].items():
            totals[k] = totals.get(k, 0) + v
    starts = [e for e in events if e["operation"].endswith("-start")]
    results = [e for e in events if not e["operation"].endswith("-start")]
    result_ids = {e["event_id"].removesuffix("-result") for e in results}
    return {"calls": len(results), "started_events": len(starts),
            "pending_or_interrupted": sum(e["event_id"].removesuffix("-start") not in result_ids for e in starts), "usage": totals,
            "known_amount_cny": sum(e["amount_cny"] for e in events if e["amount_cny"] is not None),
            "unpriced_calls": sum(e["amount_cny"] is None for e in results),
            "warning": "text_words与tokens独立统计；unknown不是免费，账单需官方对账。"}


def record_workspace_call(provider, operation, **kwargs):
    from .config import workspace
    import os
    root = Path(os.environ.get("AUTO_VIDEO_LEDGER", workspace()/"cache/cost-ledger"))
    return record_call(root, provider, operation, **kwargs)
