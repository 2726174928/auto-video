"""Explicit editorial contracts and boundary evidence, not automated taste scores."""
import argparse
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .io import read_json, write_json, sha256
from .media import extract_frames
from .timeline import safe_media_path


def longest_union(intervals):
    merged = []
    for a, b in sorted(intervals):
        if merged and a <= merged[-1][1] + 1e-6:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return max((b-a for a, b in merged), default=0), sum(b-a for a, b in merged)


def evaluate(plan, contract):
    """Measure declared evidence windows; declarations still need visual review."""
    errors, risks, results = [], [], []
    seen = set()
    for claim in contract.get('claims', []):
        ident = str(claim['id'])
        if ident in seen:
            raise ValueError('Duplicate claim id: ' + ident)
        seen.add(ident)
        a, b, minimum = [float(claim[k]) for k in ('start', 'end', 'min_continuous_seconds')]
        if not all(math.isfinite(n) for n in (a, b, minimum)) or not 0 <= a < b <= plan['duration'] or minimum < 0:
            raise ValueError('Invalid claim window: ' + ident)
        sources = set(map(str, claim['supporting_sources']))
        intervals = [(max(a, s['at']), min(b, s['end'])) for s in plan['shots']
                     if str(s['id']) in sources and min(b, s['end']) > max(a, s['at'])]
        longest, total = longest_union(intervals)
        row = {'id': ident, 'text': claim['text'], 'window_seconds': b-a,
               'covered_seconds': total, 'continuous_seconds': longest, 'minimum': minimum}
        results.append(row)
        if longest + 1e-6 < minimum or (claim.get('cover_full_phrase') and total + 1e-6 < b-a):
            errors.append('Insufficient declared visual evidence window: ' + ident)
    cuts = contract.get('cuts', [])
    keys = [(str(c['from']), str(c['to'])) for c in cuts]
    if len(set(keys)) != len(keys):
        errors.append('Duplicate cut record')
    actual = [(str(a['id']), str(b['id'])) for a, b in zip(plan['shots'], plan['shots'][1:])]
    if set(keys) - set(actual):
        errors.append('Cut records do not match this timeline')
    for left, right in actual:
        ident = f'{left}-{right}'
        candidates = [c for c in cuts if (str(c['from']), str(c['to'])) == (left, right)]
        if len(candidates) != 1:
            risks.append({'id': 'editorial-cut-' + ident, 'detail': 'Missing boundary-state review'})
            continue
        c = candidates[0]
        if c.get('intent') not in ('montage', 'continuous'):
            errors.append('Invalid transition intent: ' + ident)
        elif c['intent'] == 'continuous':
            fields = c.get('match_fields', [])
            if not fields or any(not c.get('outgoing', {}).get(f) or not c.get('incoming', {}).get(f) for f in fields):
                risks.append({'id': 'editorial-cut-' + ident, 'detail': 'Continuity fields need observation'})
            elif any(c['outgoing'][f] != c['incoming'][f] for f in fields):
                risks.append({'id': 'editorial-cut-' + ident, 'detail': 'Declared physical state changes across a continuity cut'})
        if not c.get('reason'):
            risks.append({'id': 'editorial-reason-' + ident, 'detail': 'Transition needs an editorial reason'})
    return {'errors': errors, 'risks': risks, 'claims': results,
            'scope': 'Checks explicit source/time/state records. Does not infer texture visibility, continuity or human audiovisual approval.'}


def inspect_contract(project, plan, video_hash):
    from .qc import evidence_valid
    config = plan.get('editorial_contract')
    if not config:
        if plan.get('previous_editorial_contract'):
            return {'errors': [], 'risks': [{'id': 'editorial-realignment',
                    'detail': 'Changed audio requires a new editorial contract and review'}],
                    'claims': [], 'scope': 'Previous audio-aligned contract cannot approve this revision'}
        return {'errors': [], 'risks': [], 'claims': [], 'scope': 'No editorial contract requested'}
    file = safe_media_path(project, config['path'])
    contract = read_json(file)
    report = evaluate(plan, contract)
    if sha256(file) != config['sha256']:
        report['errors'].append('Editorial contract identity changed')
    review_file = Path(project) / '剪辑复核.json'
    review = read_json(review_file) if review_file.is_file() else {}
    if (review.get('video_sha256') != video_hash or review.get('plan_sha256') != sha256(Path(project)/'plan.json')
            or review.get('contract_sha256') != sha256(file)):
        report['risks'].append({'id': 'editorial-evidence', 'detail': 'Missing current boundary/claim visual review'})
    else:
        subjects = ['claim-' + str(c['id']) for c in contract.get('claims', [])]
        subjects += ['cut-' + str(c['from']) + '-' + str(c['to']) for c in contract.get('cuts', [])]
        for subject in subjects:
            item = review.get('items', {}).get(subject, {})
            if (item.get('status') != 'reviewed' or not item.get('reviewer') or not item.get('observation')
                    or not evidence_valid(item.get('evidence'), project)):
                report['risks'].append({'id': 'editorial-review-' + subject, 'detail': 'Visual support not reviewed with current evidence'})
    return report


def boundary_evidence(project, video, output_name='切点证据'):
    """Decode exact output-frame positions around every cut, once per video."""
    project, video = Path(project).resolve(), Path(video).resolve()
    plan = read_json(project/'plan.json')
    root = safe_media_path(project, output_name)
    root.mkdir(parents=True, exist_ok=True)
    fps = float(plan['fps'])
    times, paths, pairs = [], [], []
    for left, right in zip(plan['shots'], plan['shots'][1:]):
        cut = round(right['at']*fps)
        numbers = [max(round(left['at']*fps), cut-n) for n in (6, 3, 1)]
        numbers += [min(round(right['end']*fps)-1, cut+n) for n in (0, 2, 5)]
        indices = []
        for number in numbers:
            indices.append(len(times))
            times.append(number/fps)
            paths.append(root/f'frame-{len(paths):03d}.jpg')
        pairs.append((left, right, indices))
    records = extract_frames(video, times, paths, 270) if times else []
    font = ImageFont.truetype(plan['evidence_font'], 15)
    result = []
    for left, right, indices in pairs:
        sheet = Image.new('RGB', (1620, 530), '#eeece8'); draw = ImageDraw.Draw(sheet)
        for col, index in enumerate(indices):
            sheet.paste(Image.open(paths[index]), (270*col, 0))
            draw.text((270*col+3, 484), f"{'OUT' if col<3 else 'IN'} {records[index]['decoded_seconds']:.3f}s", fill='black', font=font)
        name = f"cut-{left['id']}-{right['id']}.jpg"
        sheet.save(root/name, quality=93)
        result.append({'from': left['id'], 'to': right['id'], 'at': right['at'],
                       'sheet': (root/name).relative_to(project).as_posix(),
                       'frames': [records[i] for i in indices]})
    output = {'video_sha256': sha256(video), 'plan_sha256': sha256(project/'plan.json'), 'cuts': result}
    write_json(root/'index.json', output)
    return output


if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('project', type=Path); ap.add_argument('video', type=Path)
    args = ap.parse_args(); print(boundary_evidence(args.project, args.video))
