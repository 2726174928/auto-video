"""Conservative PCM pause edits with a sample-exact source-to-output time map.

This module also runs from the portable skill. No speech stretching or gain.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import wave

import numpy as np


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("Expected a finite number")
    return value


def level(values):
    samples = np.asarray(values, dtype=float) / 32768
    if not len(samples):
        raise ValueError("Empty quiet interval")
    return 10 * math.log10(max(1e-12, float(np.mean(samples * samples))))


def _span(pair, sr, total):
    if not isinstance(pair, (list, tuple)) or len(pair) != 2:
        raise ValueError("Expected a pair of source times")
    start, end = map(number, pair)
    a, b = round(start * sr), round(end * sr)
    if not 0 <= start < end <= total / sr or a >= b:
        raise ValueError("Invalid or empty source interval")
    return a, b


def edit_samples(data, sample_rate, *, trims=(), insertions=(), lead=0, duration=None,
                 quiet_dbfs=-40, peak_dbfs=-32, protected=()):
    """Delete only specified quiet interiors, retaining samples and time identity.

    A quiet interval is a signal observation, never proof of a semantic pause.
    The caller supplies a reason and preserves the unedited audition for review.
    """
    data = np.asarray(data)
    if data.ndim != 1 or data.dtype != np.dtype('<i2') or not len(data):
        raise ValueError("Expected nonempty mono signed 16-bit PCM")
    if type(sample_rate) is not int or sample_rate <= 0:
        raise ValueError("Invalid sample rate")
    sr = sample_rate
    if number(lead) < 0 or number(quiet_dbfs) > -35 or number(peak_dbfs) > -24:
        raise ValueError("Invalid lead or unsafe quiet thresholds")
    total = len(data)
    # Half-open intervals may touch. Inserting exactly between two phrases
    # changes the next onset without extending the preceding phrase.
    protected = [_span(span, sr, total) for span in protected]
    operations, previous = [], -1
    removed = []
    for item in trims:
        q0, q1 = _span(item['quiet_window'], sr, total)
        a, b = _span(item['remove'], sr, total)
        if not (0 <= q0 <= a < b <= q1 <= total) or a < previous:
            raise ValueError("Quiet removals must be ordered, internal and non-overlapping")
        if min(a - q0, q1 - b) < math.ceil(.07 * sr - 1e-9):
            raise ValueError("Retain at least 70 ms on each side of the observed gap")
        if b - a > .5 * sr or not isinstance(item.get('reason'), str) or not item['reason'].strip():
            raise ValueError("Use a reason and a conservative removal of at most 500 ms")
        for p0, p1 in protected:
            if max(a, p0) < min(b, p1):
                raise ValueError("Pause removal overlaps protected speech")
        checked = data[max(q0, a - round(.012 * sr)):min(q1, b + round(.012 * sr))]
        block = max(1, round(.02 * sr))
        maximum_rms = max(level(checked[i:i + block]) for i in range(0, len(checked), block))
        peak = 20 * math.log10(max(1e-12, float(np.max(np.abs(checked.astype(float)))) / 32768))
        join = 20 * math.log10(max(1e-12, abs(float(data[a - 1]) - float(data[b])) / 32768))
        if maximum_rms > quiet_dbfs or peak > peak_dbfs or join > -35:
            raise ValueError("Removal contains audible signal or an unsafe join")
        operations.append((a, b, 0, 'remove'))
        removed.append({**item, 'removed_samples': b - a,
                        'max_20ms_rms_dbfs': round(maximum_rms, 3),
                        'peak_dbfs': round(peak, 3), 'join_step_dbfs': round(join, 3)})
        previous = b
    previous = -1
    for item in insertions:
        a = round(number(item['source_seconds']) * sr)
        extra = number(item['extra_seconds'])
        count = round(extra * sr)
        if not 0 < a < total or a <= previous or extra < 0:
            raise ValueError("Pause insertions must be ordered, internal and nonnegative")
        if not count:
            continue
        if any(p0 < a < p1 for p0, p1 in protected):
            raise ValueError("Pause insertion splits protected speech")
        radius = max(1, round(.012 * sr))
        vicinity = data[max(0, a - radius):min(total, a + radius)]
        if level(vicinity) > -38 or np.max(np.abs(vicinity.astype(float))) > 32768 * 10**(peak_dbfs/20):
            raise ValueError("Pause insertion is outside measured quiet audio")
        if any(x <= a <= y for x, y, _, _ in operations if x != y):
            raise ValueError("Insertion overlaps a removed interval")
        operations.append((a, a, count, 'insert'))
        previous = a
    operations.sort()
    parts = [np.zeros(round(lead * sr), dtype='<i2')]
    cursor, placed = 0, len(parts[0])
    mapping, inserted = [], []
    for a, b, silence, kind in operations + [(total, total, 0, 'end')]:
        if a < cursor:
            raise ValueError("Overlapping operations")
        if a > cursor:
            parts.append(data[cursor:a])
            mapping.append({'source': [cursor, a], 'output': [placed, placed + a - cursor]})
            placed += a - cursor
        if kind == 'insert' and silence:
            parts.append(np.zeros(silence, dtype='<i2'))
            inserted.append({'source_sample': a, 'output': [placed, placed + silence]})
            placed += silence
        cursor = b
    edited = np.concatenate(parts)
    tail = 0
    if duration is not None:
        target = round(number(duration) * sr)
        if target < len(edited):
            raise ValueError("Requested duration would truncate preserved speech")
        tail = target - len(edited)
        edited = np.pad(edited, (0, tail))
    for segment in mapping:
        a, b = segment['source']
        x, y = segment['output']
        if not np.array_equal(data[a:b], edited[x:y]):
            raise AssertionError("Source PCM changed during pause editing")
    report = {'schema': 1, 'sample_rate': sr, 'source_samples': total,
              'output_samples': len(edited), 'source_pcm_sha256': hashlib.sha256(data.tobytes()).hexdigest(),
              'edited_pcm_sha256': hashlib.sha256(edited.tobytes()).hexdigest(),
              'lead_samples': round(lead * sr), 'tail_samples': tail,
              'removed': removed, 'inserted': inserted, 'segments': mapping,
              'preserved_pcm_verified': True, 'speech_speed_changed': False,
              'human_listening': 'pending',
              'limits': 'Quiet signal checks cannot identify breaths, consonants or natural prosody.'}
    return edited, report


def _segments(report):
    """Validate a persisted sample map, including the head and tail padding."""
    sr, total, size = (report[k] for k in ('sample_rate', 'source_samples', 'output_samples'))
    lead, tail = report['lead_samples'], report['tail_samples']
    if (any(type(x) is not int for x in (sr, total, size, lead, tail))
            or min(sr, total, size) <= 0 or min(lead, tail) < 0):
        raise ValueError("Invalid sample counts in time map")
    segments = []
    prev, placed = 0, lead
    for row in report['segments']:
        a, b = row['source']
        x, y = row['output']
        if (any(type(t) is not int for t in (a, b, x, y))
                or not prev <= a < b <= total or not placed <= x < y <= size
                or b-a != y-x or (a > prev and x > placed)
                or (not segments and (a or x != lead))):
            raise ValueError("Inconsistent source/output spans in time map")
        if segments and a == prev and x == placed:
            # Old maps may contain harmless zero-length pause operations.
            a, _, x, _ = segments.pop()
        segments.append((a, b, x, y))
        prev, placed = b, y
    if prev != total or placed+tail != size:
        raise ValueError("Incomplete time map")
    inserts, deletes = [], []
    for left, right in zip(segments, segments[1:]):
        if left[1] == right[0]:
            inserts.append({'source_sample': left[1], 'output': [left[3], right[2]]})
        else:
            deletes.append((left[1], right[0]))
    if report.get('inserted') != inserts:
        raise ValueError("Insertion ledger disagrees with preserved time spans")
    actual = []
    for item in report.get('removed', []):
        a, b = _span(item['remove'], sr, total)
        if item.get('removed_samples') != b-a:
            raise ValueError("Removal count disagrees with source interval")
        if actual and actual[-1][1] == a:
            a = actual.pop()[0]
        actual.append((a, b))
    if actual != deletes:
        raise ValueError("Removal ledger disagrees with preserved time spans")
    return sr, total, segments


def map_time(seconds, report, boundary='start'):
    """Map an onset after a pause or an exclusive ending before the pause."""
    if boundary not in ('start', 'end'):
        raise ValueError("Boundary must be start or end")
    sr, total, segments = _segments(report)
    if 0 <= number(seconds) <= total / sr:
        sample = round(seconds * sr)
        for a, b, x, _ in (reversed(segments) if boundary == 'start' else segments):
            if a <= sample <= b:
                return (x + sample - a) / sr
    raise ValueError("Timestamp is outside preserved source samples")


def map_interval(start, end, report):
    """A complete phrase must fit in one contiguous preserved source span."""
    sr, total, segments = _segments(report)
    left, right = _span([start, end], sr, total)
    for a, b, x, _ in segments:
        if a <= left < right <= b:
            return (x + left - a) / sr, (x + right - a) / sr
    raise ValueError("Phrase includes deleted audio or crosses a pause edit")


def map_phrases(phrases, report):
    """Preserve source labels and uncertainty. Allow intentional nested anchors."""
    if not isinstance(phrases, list) or not phrases:
        raise ValueError("Supply complete source phrases")
    result, previous = [], -1
    for p in phrases:
        if (not isinstance(p, dict) or not isinstance(p.get('text'), str) or not p['text'].strip()
                or number(p.get('start')) < previous or 'end' not in p):
            raise ValueError("Invalid or unordered complete phrase")
        start, end = map_interval(p['start'], p['end'], report)
        result.append({**p, 'source_start': p['start'], 'source_end': p['end'],
                       'start': start, 'end': end})
        previous = p['start']
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('spec', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    spec = json.loads(args.spec.read_text(encoding='utf-8-sig'))
    if args.output.exists() or args.output.with_suffix('.map.json').exists():
        raise FileExistsError('Preserve previous audio and time maps')
    source_hash = hashlib.sha256(args.source.read_bytes()).hexdigest()
    if source_hash != spec['source_sha256']:
        raise ValueError('The pause specification belongs to another source')
    with wave.open(str(args.source), 'rb') as wav:
        if (wav.getnchannels(), wav.getsampwidth()) != (1, 2):
            raise ValueError('Expected mono 16-bit PCM WAV')
        sr = wav.getframerate()
        data = np.frombuffer(wav.readframes(wav.getnframes()), dtype='<i2')
    edits = dict(spec.get('edits', {}))
    if 'source_phrases' in spec:
        edits['protected'] = [*edits.get('protected', []),
                              *([p['start'], p['end']] for p in spec['source_phrases'])]
    result, report = edit_samples(data, sr, **edits)
    if 'source_phrases' in spec:
        report['phrases'] = map_phrases(spec['source_phrases'], report)
    if source_hash != hashlib.sha256(args.source.read_bytes()).hexdigest():
        raise ValueError('Source changed during processing')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('xb') as stream:
        with wave.open(stream, 'wb') as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(sr)
            wav.writeframes(result.tobytes())
    report.update(source_sha256=source_hash,
                  output_sha256=hashlib.sha256(args.output.read_bytes()).hexdigest())
    with args.output.with_suffix('.map.json').open('x', encoding='utf8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
    print(json.dumps({'output': str(args.output), 'seconds': len(result) / sr,
                      'preserved_pcm_verified': True, 'human_listening': 'pending'}))


if __name__ == '__main__':
    main()
