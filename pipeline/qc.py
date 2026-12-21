"""Version-bound delivery QC. Risks require evidence; human AV stays independent.

The speech manifest describes complete-phrase onsets. ASR is a locator, not proof
of pronunciation or permission to cut between arbitrary Chinese characters.
"""
from pathlib import Path
import math
import numpy as np
from .io import read_json, write_json, sha256, fingerprint_matches
from .timeline import validate_plan, safe_media_path
from .media import probe, run, loudness
from .config import executable
from .motion import audit
from .verify import decode
from .arrange import cut_frame, validate_phrases, check_script, check_selection_state
from .mixcheck import MixMismatch, verify_encoding, verify_mix


def evidence_valid(items, root):
    if not items:
        return False
    for item in items:
        try:
            path = safe_media_path(root, item['path'])
            if not path.is_file() or sha256(path) != item['sha256']:
                return False
        except (KeyError, ValueError, TypeError):
            return False
    return True


def bind_speech(audio, phrases, output, method):
    """Persist onsets only with an audio identity and explicit provenance."""
    duration = float(probe(audio)['format']['duration'])
    if not isinstance(method, str) or not method.strip() or not math.isfinite(duration):
        raise ValueError('Supply finite audio duration and a timing method')
    validate_phrases(phrases, duration)
    if Path(output).exists():
        raise FileExistsError(output)
    data = {'schema': 2, 'audio_sha256': sha256(audio), 'duration': duration, 'frame_mode': 'onset_floor',
            'method': method, 'phrases': phrases,
            'limitation': 'Onsets locate complete phrases; no human listening approval is inferred.'}
    write_json(output, data)
    return data


def speech_checks(plan, audio, manifest):
    errors, risks = [], []
    if manifest.get('audio_sha256') != sha256(audio):
        return ['Speech boundaries refer to a different audio hash'], []
    phrases = manifest.get('phrases', [])
    try:
        check_selection_state(manifest)
        duration = plan.get('duration', plan.get('duration_seconds'))
        validate_phrases(phrases, duration if duration is not None else math.inf)
        mode = manifest.get('frame_mode', 'nearest')
        cut_frame(0, plan['fps'], mode)
        if plan.get('original_text'):
            check_script(manifest, plan['original_text'])
        if plan.get('rhythm', {}).get('frame_mode', mode) != mode:
            errors.append('Speech frame quantisation differs from selected plan')
        if (duration is not None and 'duration' in manifest
                and not math.isclose(manifest['duration'], duration, abs_tol=.08)):
            errors.append('Speech manifest duration differs from timeline')
    except (TypeError, ValueError) as exc:
        return ['Invalid speech manifest: ' + str(exc)], []
    for i, shot in enumerate(plan['shots']):
        anchor = shot.get('voice_anchor', {})
        if not i and not anchor:
            continue
        candidates = [p for p in phrases if p.get('text') == anchor.get('phrase')]
        if not candidates:
            risks.append({'id': 'speech-' + str(shot['id']), 'detail': 'No complete-phrase onset for this cut'})
            continue
        nearest = min(candidates, key=lambda p: abs(p['start'] - shot['at']))
        error = abs(nearest['start'] - shot['at'])
        if i and (error > 1 / plan['fps'] + 1e-6 or (mode == 'onset_floor'
                and cut_frame(nearest['start'], plan['fps'], mode) != round(shot['at']*plan['fps']))):
            detail = f"Cut {shot['id']} is {error:.3f}s away from its phrase onset"
            if nearest.get('verification') == 'verified':
                errors.append(detail)
            else:
                risks.append({'id': 'speech-' + str(shot['id']), 'detail': detail})
        for field, ref in (('speech_onset', 'start'), ('speech_end', 'end')):
            if field in anchor and not math.isclose(anchor[field], nearest[ref], abs_tol=1e-6):
                errors.append('Stale speech anchor for cut ' + str(shot['id']))
        if 'cut_frame' in anchor and anchor['cut_frame'] != round(shot['at']*plan['fps']):
            errors.append('Cut frame disagrees with shot for ' + str(shot['id']))
    for name, (left, right) in plan.get('rhythm', {}).get('evidence_windows', {}).items():
        fps = plan['fps']
        first = cut_frame(left, fps, mode)
        stop = math.ceil(right*fps-1e-8) if mode == 'onset_floor' else round(right*fps)
        if not 0 <= left < right <= duration or first >= stop:
            errors.append('Invalid evidence window: ' + name)
        for shot in plan['shots']:
            if (round(shot['end']*fps) > first and round(shot['at']*fps) < stop
                    and name not in shot.get('direction', shot).get('supports', [])):
                errors.append(f"Shot {shot['id']} lacks evidence for {name}")
    return errors, risks


def range_checks(plan, ranges, root):
    errors, risks = [], []
    records = ranges.get('ranges', [])
    identities = set()
    for shot in plan['shots']:
        ident = str(shot['id'])
        asset = safe_media_path(root, 'assets/' + shot['asset'])
        digest = sha256(asset)
        if shot.get('source_fingerprint') and not fingerprint_matches(shot['source_fingerprint'], shot['source']):
            errors.append('Original source changed since preparation: ' + ident)
        expected = shot.get('color', {}).get('master_sha256')
        if expected and expected != digest:
            errors.append('Project asset changed since preparation: ' + ident)
        if digest in identities:
            errors.append('The same source bytes are used under multiple asset names: ' + ident)
        identities.add(digest)
        matches = [r for r in records if str(r.get('id')) == ident
                   and r.get('asset_sha256') == digest
                   and r.get('start', float('inf')) <= shot['in'] + 1e-6
                   and r.get('end', -1) >= shot['source_out'] - 1e-6]
        if not matches:
            risks.append({'id': 'range-' + ident, 'detail': 'No identity-matched evidence for the selected source interval'})
        elif not any(evidence_valid(r.get('evidence'), root) and r.get('reviewer') and r.get('scope') for r in matches):
            risks.append({'id': 'range-' + ident, 'detail': 'Source interval record lacks current review evidence'})
        actual = float(probe(asset)['format']['duration'])
        if shot['source_out'] > actual + 1e-6:
            errors.append('Source interval exceeds actual asset duration: ' + ident)
    return errors, risks


def close_risks(risks, resolutions, root, video_hash, plan_hash):
    valid_version = (resolutions.get('video_sha256') == video_hash and
                     resolutions.get('plan_sha256') == plan_hash)
    closed = []
    for risk in risks:
        record = resolutions.get('items', {}).get(risk['id'], {}) if valid_version else {}
        valid = (record.get('disposition') in ('resolved', 'accepted') and record.get('reason')
                 and record.get('reviewer') and evidence_valid(record.get('evidence'), root))
        closed.append({**risk, 'status': 'closed' if valid else 'open',
                       'resolution': record if valid else None})
    return closed


def pcm(path):
    raw = run([executable('ffmpeg'), '-v', 'error', '-i', path, '-vn', '-ac', '1',
               '-ar', '24000', '-f', 'f32le', '-']).stdout
    return np.frombuffer(raw, dtype='<f4')


def rhythm_evidence(project, video_hash, plan_hash, timeline_hash):
    """A rhythm run needs its own stem hashes and actual render inspection."""
    errors, risks = [], []
    manifest = Path(project) / 'preparation-manifest.json'
    prepared = read_json(manifest) if manifest.is_file() else {}
    if prepared.get('status') != 'completed' or prepared.get('managed_files', {}).get('plan.json') != plan_hash:
        errors.append('Missing or stale rhythm preparation manifest')
    for name in ('assets/旁白.wav', 'assets/伴奏.wav'):
        f = safe_media_path(project, name)
        if (name not in prepared.get('active_files', []) or not f.is_file()
                or sha256(f) != prepared.get('managed_files', {}).get(name)):
            errors.append('Missing or changed analysis stem: ' + name)
    inspection = Path(project) / '交付检查.json'
    proof = read_json(inspection) if inspection.is_file() else {}
    if (proof.get('video_sha256') != video_hash or proof.get('plan_sha256') != plan_hash
            or proof.get('timeline_sha256') != timeline_hash or not isinstance(proof.get('black_freeze_alerts'), list)):
        errors.append('Run cutproof for this exact video, plan and timeline')
    elif proof['black_freeze_alerts']:
        risks.append({'id': 'black-freeze-' + sha256(inspection)[:16],
                      'detail': 'Check the detected black/frozen frames against the render',
                      'alerts': proof['black_freeze_alerts']})
    return errors, risks


def check(project, video, speech_file, ranges_file, resolutions_file=None, output=None):
    project, video = Path(project), Path(video)
    plan_file = project / 'plan.json'
    plan = read_json(plan_file)
    video_hash, plan_hash = sha256(video), sha256(plan_file)
    errors, risks = [], []
    report = {'schema': 1, 'video_sha256': video_hash, 'plan_sha256': plan_hash,
              'g3_human_continuous_av': 'pending', 'publication_approved': False}
    try:
        validate_plan(plan, project)
    except (ValueError, KeyError, FileNotFoundError) as exc:
        errors.append(str(exc))
    try:
        report['decode'] = decode(video)
    except (ValueError, RuntimeError) as exc:
        errors.append(str(exc))
    metadata = probe(video)
    streams = metadata['streams']
    vs = [s for s in streams if s['codec_type'] == 'video']
    aus = [s for s in streams if s['codec_type'] == 'audio']
    if len(vs) != 1 or len(aus) != 1 or any(s['codec_type'] == 'subtitle' for s in streams):
        errors.append('Expected one video, one audio, and no subtitle stream')
    if vs:
        v = vs[0]
        from fractions import Fraction
        if (v['width'], v['height']) != (plan['width'], plan['height']) or abs(float(Fraction(v['avg_frame_rate'])) - plan['fps']) > 1e-6:
            errors.append('Rendered dimensions or frame rate differs from the plan')
        if abs(float(v.get('duration', metadata['format']['duration'])) - plan['duration']) > 1 / plan['fps']:
            errors.append('Rendered duration differs from the plan')
        if v.get('nb_frames') and int(v['nb_frames']) != round(plan['duration'] * plan['fps']):
            errors.append('Rendered frame count differs from the plan')
    audio_tracks = [t for t in plan.get('audio_tracks', []) if t.get('volume', 1) > 0]
    if len(audio_tracks) != 1:
        errors.append('QC requires one frozen final mix as the audible master')
    else:
        master = safe_media_path(project, audio_tracks[0]['src'])
        if plan.get('approved_audio') and sha256(master) != plan['approved_audio']['sha256']:
            errors.append('Audible master differs from approved audio')
        es, rs = speech_checks(plan, master, read_json(speech_file)); errors += es; risks += rs
        if aus:
            try:
                report['encoding_check'] = verify_encoding(master, video, duration=plan['duration'],
                    expected_hashes={'mix': video_hash, 'reference': sha256(master)})
                if (plan.get('rhythm') or all(plan.get('approved_audio', {}).get(k)
                                             for k in ('voice_stem', 'music_stem'))):
                    report['mix_check'] = verify_mix(
                        safe_media_path(project, 'assets/旁白.wav'), safe_media_path(project, 'assets/伴奏.wav'),
                        master, duration=plan['duration'], expected_hashes={'mix': sha256(master)})
            except (ValueError, OSError) as exc:
                errors.append('Audio identity check failed: ' + str(exc))
                if isinstance(exc, MixMismatch):
                    report['failed_audio_check'] = exc.report
            a, b = pcm(master), pcm(video)
            if abs(len(a)-len(b))/24000 > .08:
                errors.append('Decoded audio length differs from frozen mix')
            n = min(len(a), len(b))
            if n and np.std(a[:n]) > 1e-8 and np.std(b[:n]) > 1e-8:
                correlation = float(np.corrcoef(a[:n], b[:n])[0, 1])
                gain = 20 * math.log10(float(np.linalg.norm(b[:n]) / np.linalg.norm(a[:n])))
                report['audio_comparison'] = {'correlation': correlation, 'gain_db': gain, 'alignment': 'same origin, mono 24kHz'}
                if correlation < .98 or abs(gain) > .3:
                    risks.append({'id': 'audio-master', 'detail': 'Decoded output differs from frozen mix; investigate codec, gain or alignment'})
            else:
                errors.append('Silent or empty audio')
            report['loudness'] = loudness(video)
    es, rs = range_checks(plan, read_json(ranges_file), project); errors += es; risks += rs
    from .editorial import inspect_contract
    editorial = inspect_contract(project, plan, video_hash)
    report['editorial'] = editorial
    errors += editorial['errors']; risks += editorial['risks']
    if plan.get('rhythm'):
        from .rhythm import audit as rhythm_audit
        if sha256(speech_file) != plan['rhythm']['speech_sha256']:
            errors.append('Speech timing changed after candidate selection')
        es, rs = rhythm_evidence(project, video_hash, plan_hash, sha256(project / 'film.html'))
        errors.extend(es)
        risks.extend(rs)
        if not errors:
            try:
                rhythm = rhythm_audit(plan_file, video, safe_media_path(project, 'assets/伴奏.wav'),
                                      safe_media_path(project, 'assets/旁白.wav'))
                report['rhythm'] = rhythm
                risks.extend(rhythm['risks'])
            except ValueError as exc:
                errors.append('Rhythm analysis failed: ' + str(exc))
    elif plan.get('previous_rhythm'):
        risks.append({'id': 'rhythm-realignment', 'detail': 'Recheck rhythm against the changed audio'})
    if not errors:
        motion_file = (Path(output).with_suffix('.motion.json') if output
                       else project / '质检运动数据.json')
        motion = audit(video, plan, motion_file)
        for index in motion['review_required']:
            row = motion['rows'][index - 1]
            risks.append({'id': 'motion-' + str(row['id']), 'detail': 'Low-motion candidate in head, middle, tail or continuous interval',
                          'source_id': row['id']})
        for join in motion['joins']:
            if join['both_sides_low_motion']:
                risks.append({'id': f"join-{join['a']}-{join['b']}", 'detail': 'Both sides of this cut have near-static frames'})
        report['motion_file'] = str(motion_file)
    # A render record prevents a changed timeline from inheriting old checks.
    record_path = project / '渲染身份.json'
    record = read_json(record_path) if record_path.is_file() else {}
    if (record.get('video_sha256') != video_hash or record.get('plan_sha256') != plan_hash
            or record.get('timeline_sha256') != sha256(project / 'film.html')):
        errors.append('Missing or stale render identity (video, plan and timeline hashes)')
    resolutions = read_json(resolutions_file) if resolutions_file and Path(resolutions_file).is_file() else {}
    if sha256(video) != video_hash or sha256(plan_file) != plan_hash:
        errors.append('Video or plan changed during QC')
    report['errors'] = errors
    report['risks'] = close_risks(risks, resolutions, project, video_hash, plan_hash)
    report['technical_delivery_ready'] = not errors and all(r['status'] == 'closed' for r in report['risks'])
    report['scope'] = 'File/plan/phrase/asset identity, decode, stream specs, decoded audio and motion diagnostics. No human audiovisual approval.'
    write_json(output or project / '统一质检报告.json', report)
    return report
