"""Provider-neutral request identities and conservative cached-job admission."""
import hashlib
import json
from .io import read_json, sha256


def request_identity(job):
    return hashlib.sha256(json.dumps(job, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def completed_job(directory):
    from pathlib import Path
    directory = Path(directory)
    state = read_json(directory/"job.json")
    audio = directory/"audio.wav"
    if state.get("status") != "completed" or not audio.is_file() or audio.stat().st_size <= 44:
        raise ValueError("TTS job is not complete; inspect it instead of retrying")
    return audio
