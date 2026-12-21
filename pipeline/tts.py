"""Provider-neutral request identities and conservative cached-job admission."""
import hashlib
import json
import math
from pathlib import Path
import wave
from .io import read_json, sha256


def request_identity(job):
    return hashlib.sha256(json.dumps(job, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def completed_job(directory, *, text=None):
    """Verify provider PCM, its WAV header and (for auditions) the exact request."""
    directory = Path(directory)
    state = read_json(directory/"job.json")
    audio = directory/"audio.wav"
    if state.get("status") != "completed" or not audio.is_file() or audio.stat().st_size <= 44:
        raise ValueError("TTS job is not complete; inspect it instead of retrying")
    try:
        with wave.open(str(audio), 'rb') as stream:
            sr, frames = stream.getframerate(), stream.getnframes()
            if (stream.getnchannels(), stream.getsampwidth()) != (1, 2) or sr <= 0:
                raise ValueError("Expected mono signed 16-bit PCM speech")
            pcm = stream.readframes(frames)
    except (wave.Error, EOFError) as exc:
        raise ValueError("Invalid TTS WAV") from exc
    digest = hashlib.sha256(pcm).hexdigest()
    if (not frames or len(pcm) != frames * 2 or state.get("audio_bytes", len(pcm)) != len(pcm)
            or digest != state.get("audio_sha256")):
        raise ValueError("Completed TTS PCM is unbound, truncated or changed")
    raw = directory/"audio.pcm"
    if raw.exists() and sha256(raw) != digest:
        raise ValueError("Provider PCM differs from the completed WAV")
    seconds = state.get("audio_seconds", frames / sr)
    if (isinstance(seconds, bool) or not isinstance(seconds, (int, float))
            or not math.isclose(seconds, frames / sr, abs_tol=1 / sr)):
        raise ValueError("TTS duration disagrees with the WAV header")
    request_path = directory/"request.json"
    if text is not None and not request_path.is_file():
        raise ValueError("Missing TTS request for the approved script")
    if request_path.is_file():
        request = read_json(request_path)
        if text is not None and request.get('text') != text:
            raise ValueError("The completed voice belongs to another script")
        params = request.get("req_params", {})
        if (params.get("audio_params", {}).get("sample_rate", sr) != sr
                or (state.get("speaker") and params.get("speaker") != state["speaker"])):
            raise ValueError("TTS request and result disagree on speaker or sample rate")
    return audio
