"""Verify aligned, fixed-gain audio stems and their actual lossless/encoded mixes.

Mono stems are duplicated into stereo. Never downmix, slide, stretch, optimise
independent stem gains or normalise windows to make an incorrect mix pass.
Also copied verbatim into the standalone bedding skill (NumPy + FFmpeg).
"""
import argparse
import json
import math
from numbers import Real
from pathlib import Path
import shutil
import subprocess

import numpy as np

if __package__:
    from .config import executable
    from .io import sha256
else:
    from arrange import digest as sha256

    def executable(name):
        return shutil.which(name) or name


class MixMismatch(ValueError):
    """Keep actual measurements available for a failed regression or QC run."""

    def __init__(self, report):
        self.report = report
        super().__init__("; ".join(report["errors"]))


def _read(path):
    def run(tool, *args):
        proc = subprocess.run([str(executable(tool)), "-v", "error", *map(str, args)],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if proc.returncode or proc.stderr.strip():
            raise ValueError(f"{tool} failed for {path.name}: " +
                             proc.stderr.decode("utf8", "replace")[-500:])
        return proc.stdout

    data = json.loads(run("ffprobe", "-show_streams", "-of", "json", path))
    streams = [s for s in data["streams"] if s["codec_type"] == "audio"]
    if len(streams) != 1:
        raise ValueError(f"{path.name}: expected exactly one audio stream")
    stream = streams[0]
    rate, channels = int(stream["sample_rate"]), stream["channels"]
    if channels not in (1, 2) or rate <= 0:
        raise ValueError("Expected mono or stereo audio")
    codec = stream["codec_name"]
    lossless = codec.startswith(("pcm_s", "pcm_u", "pcm_f")) or codec in ("flac", "alac")
    video = [s for s in data["streams"] if s["codec_type"] == "video"
             and not s.get("disposition", {}).get("attached_pic")]
    # MP3 priming in the container is intentionally handled by the decoder.
    # In a film, raw PCM alone would not expose an offset stream timestamp.
    offset = (float(stream.get("start_time", 0))-float(video[0].get("start_time", 0))) if video else None
    if offset is not None and (not math.isfinite(offset) or abs(offset) > 1/rate):
        raise ValueError(f"{path.name}: audio/video stream start offset {offset:.6f}s")
    raw = run("ffmpeg", "-nostdin", "-xerror", "-i", path, "-map", "0:a:0",
              "-vn", "-f", "f32le", "-")
    samples = np.frombuffer(raw, dtype="<f4").reshape(-1, channels).astype(np.float64)
    if not len(samples) or not np.isfinite(samples).all() or np.max(np.abs(samples)) < 1e-6:
        raise ValueError(f"{path.name}: missing, silent or non-finite samples")
    return samples, {"codec": codec, "lossless": lossless, "sample_rate": rate,
                     "channels": channels, "samples": len(samples), "seconds": len(samples)/rate,
                     "av_start_delta_seconds": offset,
                     "bits": int(stream.get("bits_per_raw_sample") or stream.get("bits_per_sample") or 0),
                     "peak_dbfs": _db(np.max(np.abs(samples)))}


def _db(value):
    return round(20*math.log10(max(float(value), 1e-12)), 4)


def _rms(samples):
    return float(np.sqrt(np.mean(samples*samples)))


def _lag(x, y, rate):
    """Estimate shift on a suspect window, positive = observed signal is late.

    Normalised overlap, favour the nearest peak on quasiperiodic passages.
    Diagnostic only. No correction is applied to the tested audio.
    """
    n = len(x)
    radius = min(round(.04*rate), n//3)
    if radius < 2:
        return 0, 0.0
    fft_size = 1 << (2*n-1).bit_length()
    corr = np.fft.irfft(np.fft.rfft(y, fft_size)*np.fft.rfft(x, fft_size).conj(), fft_size)
    offsets = np.arange(-radius, radius+1)
    a, b = np.maximum(-offsets, 0), np.maximum(offsets, 0)
    ex, ey = np.r_[0., np.cumsum(x*x)], np.r_[0., np.cumsum(y*y)]
    norm = np.sqrt(np.maximum(1e-24, (ex[n-b]-ex[a])*(ey[n-a]-ey[b])))
    scores = np.clip(corr[offsets]/norm, -1., 1.)
    best = int(np.argmax(scores - np.abs(offsets)*1e-5))
    return int(offsets[best]), round(float(scores[best]-scores[radius]), 5)


def _windows(reference, actual, rate, floor):
    """Overlapping 100 ms tests, including partial files and the very last sample."""
    n = len(reference)
    width = min(n, max(1, round(rate*.1)))
    starts = np.unique(np.r_[np.arange(0, n-width+1, max(1, width//2)), n-width])

    def rms(x):
        power = np.r_[0., np.cumsum(x*x)]
        return np.sqrt(np.maximum(0., power[starts+width]-power[starts])/width)

    residual = rms(actual-reference)
    levels = rms(reference)
    # Near digital silence use an absolute noise allowance, never divide by zero.
    ratios = np.maximum(0, residual-floor) / np.maximum(levels, floor)
    worst = int(np.argmax(ratios))
    offset, improvement, suspect = 0, 0., None
    for i in np.flatnonzero((ratios > .045) & (levels > 3*floor)):
        a = int(starts[i])
        # A loud unchanged neighbour can dominate both full windows straddling
        # a displaced soft passage. Also inspect the central half-window.
        for inset in (0, width//4):
            first, stop = a+inset, a+width-inset
            x, y = reference[first:stop], actual[first:stop]
            if inset and (_rms(x) <= 3*floor or _rms(y) <= 3*floor):
                continue
            lag, diff = _lag(x, y, rate)
            if diff > improvement:
                offset, improvement, suspect = lag, diff, first / rate
    return {"windows": len(starts), "worst_at": round(float(starts[worst])/rate, 6),
            "worst_error_ratio": round(float(ratios[worst]), 7),
            "worst_residual_dbfs": _db(residual[worst]), "lag_samples": offset,
            "lag_at": suspect, "correlation_improvement": improvement}


def _compare(reference, actual, info, *, expected_db=None, codec_chain=False, stems=None):
    """Fit one common scale to all samples/channels, then test without any time fit."""
    errors, review = [], []
    rate = info["sample_rate"]
    if reference.shape[1] != actual.shape[1]:
        raise ValueError("Channel count differs from reference")
    delta = len(actual)-len(reference)
    # AAC muxers may expose up to one padded final frame. Never discard a
    # missing tail, a shifted beginning or audible extra content.
    if delta:
        if not (info["codec"] == "aac" and 0 < delta <= 1024 and _rms(actual[-delta:]) < .001):
            raise ValueError(f"Decoded audio length differs by {delta} samples")
        actual = actual[:len(reference)]
    if _rms(reference) < 1e-6:
        raise ValueError("Empty or cancelling reference")
    gain = float(np.sum(reference*actual)/np.sum(reference**2))
    if not math.isfinite(gain) or gain <= 1e-6:
        raise ValueError("Wrong audio, reversed polarity or zero gain")
    lossless = info["lossless"] and not codec_chain
    if lossless:
        # Allow quantisation of 16/24 bit masters, never a codec-sized error.
        tolerance = max(3e-7, 2.1*2**(1-min(24, info["bits"] or 16)))
        limits = (.002, .01, .01)
    elif info["codec"] == "aac":
        tolerance, limits = 2e-4, (.095, .47, .45)
    else:
        tolerance, limits = 1.2e-4, (.07, .22, .55)
    gain_db = _db(gain)
    if expected_db is not None and abs(gain_db-expected_db) > limits[2]:
        errors.append(f"Gain {gain_db} dB differs from expected {expected_db:.4f} dB")
    scaled = reference*gain
    diff = actual-scaled
    if lossless and np.max(np.abs(diff)) > tolerance:
        errors.append("Lossless mix differs beyond PCM quantisation")
    if stems is not None:
        # A quiet missing bed must not be hidden by a much louder voice.
        for name, stem in zip(("voice", "music"), stems):
            if _rms(diff) > max(tolerance, .28 * gain * _rms(stem)):
                errors.append(f"Residual too high relative to {name} stem")
    rows = []
    pairs = [("mono" if actual.shape[1] == 1 else "LR"[i], scaled[:, i], actual[:, i])
             for i in range(actual.shape[1])]
    if actual.shape[1] == 2:
        # Check stereo detail separately to catch swaps and collapsed ambience.
        pairs.append(("side", (scaled[:, 0]-scaled[:, 1])*.5, (actual[:, 0]-actual[:, 1])*.5))
    for name, x, y in pairs:
        strength, residual = _rms(x), _rms(y-x)
        corr = float(np.mean(x*y)/max(1e-24, strength*_rms(y)))
        side = name == "side"
        # Lossy codecs may allocate fewer bits to the stereo difference.
        rel = 2.25 if side and not lossless else 1
        local = _windows(x, y, rate, tolerance*rel)
        rows.append({"channel": name, "correlation": round(corr, 9) if strength else None,
                     "snr_db": _db(strength/max(1e-15, residual)) if strength else None,
                     "residual_dbfs": _db(residual), **local})
        if residual > max(tolerance*rel, strength*limits[0]*rel):
            errors.append(f"{name}: channel residual too high")
        if info["codec"] == "aac" and local["worst_error_ratio"] > .22:
            # AAC joint stereo may alter upper-band detail during transients.
            # Test timing separately on a smoothed signal, without changing
            # the full-band global, channel or delay checks.
            kernel = np.ones(max(1, round(rate/6000)))
            kernel /= len(kernel)
            smooth = _windows(np.convolve(x, kernel, "same"), np.convolve(y, kernel, "same"),
                              rate, tolerance*rel)
            rows[-1]["smoothed"] = smooth
            review.append({"channel": name, "at": local["worst_at"],
                           "reason": "Check AAC transient and stereo detail against the locked audio"})
            if (local["worst_error_ratio"] >= .98 or smooth["worst_error_ratio"] > .22*rel
                    or abs(smooth["lag_samples"]) >= 2 and smooth["correlation_improvement"] > .12):
                errors.append(f"{name}: AAC local mismatch at {local['worst_at']}s")
        elif local["worst_error_ratio"] > min(.8, limits[1]*rel):
            errors.append(f"{name}: local mismatch at {local['worst_at']}s")
        if abs(local["lag_samples"]) >= 2 and local["correlation_improvement"] > .12:
            errors.append(f"{name}: local shift {local['lag_samples']} samples at {local['lag_at']}s")
    return {"gain_db": gain_db, "expected_gain_db": expected_db, "padding_samples": delta,
            "mode": "lossless" if lossless else "codec", "channels": rows,
            "max_error_dbfs": _db(np.max(np.abs(diff))), "review": review, "errors": errors}


def _verify(paths, *, gain_db=None, expected_hashes=None, duration=None):
    if gain_db is not None and (isinstance(gain_db, bool) or not isinstance(gain_db, Real) or not math.isfinite(gain_db)):
        raise ValueError("Supply a finite gain")
    if gain_db is not None:
        gain_db = float(gain_db)
    if duration is not None and (isinstance(duration, bool) or not isinstance(duration, Real)
                                 or not math.isfinite(duration) or duration <= 0):
        raise ValueError("Supply a positive duration")
    paths = {k: Path(v).resolve() for k, v in paths.items() if v is not None}
    hashes = {k: sha256(p) for k, p in paths.items()}
    if expected_hashes is not None:
        for k, h in expected_hashes.items():
            if k not in hashes or h != hashes[k]:
                raise ValueError("Audio hash mismatch: " + k)
    samples, meta, comparisons, errors = {}, {}, {}, []
    for k, path in paths.items():
        samples[k], meta[k] = _read(path)
        if k in ("master", "premix") and not meta[k]["lossless"]:
            raise ValueError(f"{k}: supply a lossless master")
    if len({s["sample_rate"] for s in meta.values()}) != 1:
        raise ValueError("Sample rates differ. Supply stems at the actual mix rate")
    rate = meta["mix"]["sample_rate"]
    if duration is not None:
        for k, row in meta.items():
            delta = row["samples"]-round(duration*rate)
            if delta and not (row["codec"] == "aac" and 0 < delta <= 1024):
                raise ValueError(f"{k}: decoded length differs from specified duration")

    def compare(name, ref, key, **kwargs):
        try:
            result = _compare(ref, samples[key], meta[key], **kwargs)
        except ValueError as exc:
            # A later bad dry encode must not hide an earlier stem mismatch.
            result = {"errors": [str(exc)]}
        comparisons[name] = result
        errors.extend(name + ": " + msg for msg in result["errors"])

    if "voice" in samples:
        voice, music = samples["voice"], samples["music"]
        if len(voice) != len(music):
            raise ValueError("Voice and backing must be aligned to identical sample counts")
        target = "master" if "master" in samples else "mix"
        shape = (len(voice), max(voice.shape[1], music.shape[1], meta[target]["channels"]))
        voice, music = (np.broadcast_to(x, shape) for x in (voice, music))
        coherence = abs(float(np.mean(voice*music)))/max(1e-20, _rms(voice)*_rms(music))
        if coherence > .999:
            raise ValueError("Cannot verify duplicate or collinear voice/music stems")
        summed = voice+music
        if "premix" in samples:
            compare("stems_to_premix", summed, "premix", expected_db=0., stems=(voice, music))
        compare("stems_to_"+target, summed, target, expected_db=gain_db, stems=(voice, music))
        if "dry" in samples:
            compare("voice_to_dry", samples["voice"], "dry", expected_db=0.)
    if "master" in samples or "reference" in samples:
        key = "master" if "master" in samples else "reference"
        compare(key+"_to_mix", samples[key], "mix", expected_db=0., codec_chain=not meta[key]["lossless"])
    if hashes != {k: sha256(p) for k, p in paths.items()}:
        raise ValueError("Audio changed during mix verification")
    report = {"schema": 1, "passed": not errors, "errors": errors, "sha256": hashes,
              "streams": meta, "comparisons": comparisons, "human_listening": "pending",
              "scope": "Fixed common gain, native channels, same sample origin, 100 ms overlapping windows. "
                       "Waveform agreement cannot certify performance, provenance or approval."}
    if errors:
        raise MixMismatch(report)
    return report


def verify_mix(voice, music, mix, *, master=None, premix=None, dry=None, gain_db=None,
               expected_hashes=None, duration=None):
    """Check actual sum, optional raw premix, lossless master and dry encode."""
    if voice is None or music is None or mix is None:
        raise ValueError("Supply voice, music and actual mix")
    return _verify(dict(voice=voice, music=music, mix=mix, master=master, premix=premix, dry=dry),
                   gain_db=gain_db, expected_hashes=expected_hashes, duration=duration)


def verify_encoding(reference, mix, *, expected_hashes=None, duration=None):
    """Compare the locked audio to the actual encoded stream (including video)."""
    if reference is None or mix is None:
        raise ValueError("Supply reference and encoded audio")
    return _verify(dict(reference=reference, mix=mix), expected_hashes=expected_hashes, duration=duration)


def add_options(parser):
    for name in ("master", "premix", "dry"):
        parser.add_argument("--"+name, type=Path)
    parser.add_argument("--gain-db", type=float)
    parser.add_argument("--duration", type=float)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("voice", "music", "mix", "output"):
        parser.add_argument(name, type=Path)
    add_options(parser)
    options = vars(parser.parse_args())
    output = options.pop("output")
    if output.exists():
        raise FileExistsError(output)
    report = verify_mix(**options)
    with output.open("x", encoding="utf8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
    print(json.dumps({"passed": True, "checks": list(report["comparisons"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
