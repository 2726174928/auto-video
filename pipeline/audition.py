"""Build a reversible audio audition from an approved script and completed TTS."""
import argparse
import wave
from pathlib import Path

import numpy as np

from .config import executable
from .io import read_json, write_json, sha256
from .media import run, loudness, loudness_gain, probe
from .tts import completed_job
from .audio_edit import edit_samples, map_phrases, number
from .arrange import check_script
from .rhythm import screen_audition


def _music_filter(gain, total, fades):
    filters = [f'volume={number(gain)}dB']
    if fades[0]:
        filters.append(f'afade=t=in:d={fades[0]}')
    if fades[1]:
        filters.append(f'afade=t=out:st={total-fades[1]}:d={fades[1]}')
    return ','.join(filters)


def _replay_stems(record, placed, excerpt, paths):
    """Reproduce the three 16-bit intermediates in memory, even for legacy records."""
    cfg = record['config']
    music = cfg['music']
    duration = number(cfg['duration_seconds'])
    fades = number(music['fade_in']), number(music['fade_out'])
    if min(*fades, number(music['source_in'])) < 0 or sum(fades) >= duration:
        raise ValueError('Invalid recorded music window')
    def check(path, channels, *args):
        raw = run([executable('ffmpeg'), '-nostdin', '-v', 'error', '-xerror', *args,
                   '-c:a', 'pcm_s16le', '-f', 's16le', '-']).stdout
        with wave.open(str(path), 'rb') as stream:
            if ((stream.getframerate(), stream.getnchannels(), stream.getsampwidth()) != (48000, channels, 2)
                    or len(raw) != stream.getnframes()*channels*2
                    or raw != stream.readframes(stream.getnframes())):
                raise ValueError('Source replay differs from recorded PCM: '+path.name)
    check(paths['voice'], 1, '-i', placed, '-af', f"volume={number(record['voice_gain_db'])}dB", '-ar', '48000')
    check(excerpt, 2, '-ss', music['source_in'], '-i', music['source'], '-t', duration, '-ar', '48000', '-ac', '2')
    check(paths['music'], 2, '-i', excerpt, '-af', _music_filter(record['music_gain_db'], duration, fades))


def audit_existing(directory):
    """Read an existing mapped audition without modifying it or project state.

    Legacy records do not pin every intermediate. Explicitly distinguish
    recorded hash matches from fresh measurements and waveform comparisons.
    """
    directory = Path(directory).resolve()
    record_path = directory/'声音制作记录.json'
    map_path = directory/'配音时间映射.json'
    profile_path = directory/'声音节奏复核.json'
    record, mapping, profile = map(read_json, (record_path, map_path, profile_path))
    config = record['config']
    project = Path(config['project'])
    if (project/config['output_directory']).resolve() != directory:
        raise ValueError('Record refers to a different audition folder')
    state_path, script = project/'项目状态.json', project/'文案待审.txt'
    state = read_json(state_path)
    if (state.get('copy_approved') is not True or sha256(script) != record['script_sha256']
            or state.get('approved_script_sha256') != record['script_sha256']):
        raise ValueError('Approval or script identity differs from the audition')
    tts = Path(config['tts_directory'])
    source = completed_job(tts, text=script.read_text(encoding='utf-8-sig'))
    music = config['music']
    raw_music = Path(music['source'])
    work = directory/'work'
    placed = work/'voice-placed.wav'
    paths = dict(voice=directory/'纯配音.wav', music=work/'music-shaped.wav',
                 mix=directory/(config['name']+'.mp3'), master=directory/(config['name']+'.wav'),
                 premix=work/'premix.wav', dry=directory/'纯配音.mp3')
    support = dict(tts=source, request=tts/'request.json', job=tts/'job.json', music_source=raw_music,
                   script=script, state=state_path, record=record_path, profile=profile_path,
                   time_map=map_path, placed=placed, excerpt=work/'music-excerpt.wav')
    if (tts/'audio.pcm').exists():
        support['raw_pcm'] = tts/'audio.pcm'
    known = dict(tts=record['source_tts_sha256'], music_source=music['source_sha256'],
                 script=record['script_sha256'], time_map=record['time_map_sha256'])
    for role, key in (('request', 'source_request_sha256'), ('job', 'source_job_sha256'),
                      ('excerpt', 'music_excerpt_sha256'), ('check', 'mix_check_sha256')):
        if key in record:
            known[role] = record[key]
    if 'check' in known:
        support['check'] = directory/'混音校验.json'
    hashes = {key: sha256(path) for key, path in support.items()}
    if any(hashes[k] != h for k, h in known.items()):
        raise ValueError('Audition source or mapping hash mismatch')
    if (mapping.get('source_sha256', hashes['tts']) != hashes['tts']
            or mapping.get('output_sha256', hashes['placed']) != hashes['placed']
            or config.get('source_tts_sha256', hashes['tts']) != hashes['tts']):
        raise ValueError('Time map is bound to a different source or placed voice')
    expected = {key: profile[key+'_sha256'] for key in ('voice', 'music', 'mix')}
    if (expected['mix'] != record['mp3_sha256']
            or any(record.get('audio_sha256', {}).get(k, h) != h for k, h in expected.items())):
        raise ValueError('Conflicting mix or stem hashes')
    expected.update(record.get('audio_sha256', {}))
    selected = [item for item in state.get('audition_candidates', [])
                if isinstance(item, dict) and item.get('path') and Path(item['path']).resolve() == paths['mix']]
    if any(item.get('sha256') != expected['mix'] for item in selected):
        raise ValueError('Candidate hash differs from project state')
    if state.get('audition') and Path(state['audition']).resolve() == paths['mix']:
        if state.get('audition_sha256') != expected['mix']:
            raise ValueError('Project audition identity has changed')
    with wave.open(str(source), 'rb') as stream:
        sr = stream.getframerate()
        pcm = np.frombuffer(stream.readframes(stream.getnframes()), dtype='<i2')
    duration = number(config['duration_seconds'])
    protected = [*config.get('protected_speech', []),
                 *([p['start'], p['end']] for p in config.get('source_phrases', []))]
    rebuilt, replay = edit_samples(pcm, sr, lead=config.get('lead_seconds', 0), duration=duration,
                                   protected=protected, trims=config.get('pause_trims', []),
                                   insertions=config.get('pause_insertions', []))
    with wave.open(str(placed), 'rb') as stream:
        if ((stream.getframerate(), stream.getnchannels(), stream.getsampwidth()) != (sr, 1, 2)
                or stream.readframes(stream.getnframes()) != rebuilt.tobytes()):
            raise ValueError('Placed voice does not replay from its source PCM')
    for key in ('source_pcm_sha256', 'edited_pcm_sha256', 'sample_rate', 'source_samples',
                'output_samples', 'lead_samples', 'tail_samples', 'segments', 'inserted', 'removed'):
        if replay[key] != mapping.get(key):
            raise ValueError('Time map replay mismatch: '+key)
    if 'source_phrases' in config:
        check_script({'phrases': config['source_phrases']}, script.read_text(encoding='utf-8-sig'))
        if map_phrases(config['source_phrases'], replay) != mapping.get('phrases'):
            raise ValueError('Incorrect edited phrase mapping')
        speech_path = directory/'试听词组.json'
        support['speech'] = speech_path
        hashes['speech'] = sha256(speech_path)
        speech = read_json(speech_path)
        if (speech['phrases'] != mapping['phrases'] or speech['audio_sha256'] != expected['mix']
                or speech['time_map_sha256'] != hashes['time_map'] or speech['duration'] != duration
                or hashes['speech'] != record.get('speech_sha256', hashes['speech'])):
            raise ValueError('Audition phrase file differs from the mapped source')
        if 'speech_sha256' in record:
            known['speech'] = record['speech_sha256']
    _replay_stems(record, placed, support['excerpt'], paths)
    report = screen_audition(**paths, fades=(music['fade_in'], music['fade_out']),
                             phrases=mapping.get('phrases'), gain_db=record['mix_gain_db'],
                             expected_hashes=expected, duration=duration)
    verified = report['mix_check']
    for k in ('dry', 'mix'):
        if verified['streams'][k]['codec'] != 'mp3':
            raise ValueError('Expected actual MP3 encoding: '+k)
    measurements = {k: loudness(p) for k, p in paths.items()}
    for key, field in (('voice', 'voice_measurements'), ('music', 'music_measurements'),
                       ('mix', 'mp3_measurements'), ('master', 'wav_measurements'), ('dry', 'dry_mp3_measurements')):
        if field in record and any(abs(float(measurements[key][m])-float(record[field][m])) > .1
                                   for m in ('input_i', 'input_tp', 'input_lra')):
            raise ValueError('Loudness differs from recorded measurement: '+key)
    if (any(sha256(p) != hashes[k] for k,p in support.items())
            or any(sha256(p) != verified['sha256'][k] for k,p in paths.items())):
        raise ValueError('Inputs changed during audition audit')
    return {'checks': verified, 'sources': hashes, 'matched_recorded_hashes': sorted([*known, *expected]),
            'candidate_in_state': bool(selected), 'pcm_replay': True, 'measurements': measurements,
            'stem_pcm_replay': ['voice', 'excerpt', 'music'],
            'rhythm': {k: v for k,v in report.items() if k != 'mix_check'}, 'human_listening': 'pending'}


def build(config_path):
    config_hash = sha256(config_path)
    config = read_json(config_path)
    project = Path(config['project'])
    script = project/'文案待审.txt'
    state_path = project/'项目状态.json'
    state_hash = sha256(state_path)
    state = read_json(state_path)
    if state.get('copy_approved') is not True or state.get('approved_script_sha256') != sha256(script):
        raise ValueError('This exact script must be approved before building an audition')
    text = script.read_text(encoding='utf-8-sig')
    tts = Path(config['tts_directory'])
    source = completed_job(tts, text=text)
    music_config = config['music']
    music_source = Path(music_config['source'])
    sources = [script, source, tts/'job.json', tts/'request.json', music_source]
    if (tts/'audio.pcm').exists():
        sources.append(tts/'audio.pcm')
    fingerprints = {p: sha256(p) for p in sources}
    if (fingerprints[script] != state['approved_script_sha256']
            or fingerprints[music_source] != music_config['source_sha256']
            or config.get('source_tts_sha256', fingerprints[source]) != fingerprints[source]):
        raise ValueError('Script, music or TTS source identity changed')
    total = number(config['duration_seconds'])
    fades = (number(music_config['fade_in']), number(music_config['fade_out']))
    if min(*fades, number(music_config['source_in'])) < 0 or sum(fades) >= total:
        raise ValueError('Use nonnegative music times and leave an interior listening interval')
    if music_config['source_in']+total > float(probe(music_source)['format']['duration']):
        raise ValueError('Music excerpt exceeds source duration')
    output = project/config['output_directory']
    if not output.resolve().is_relative_to(project.resolve()) or output.resolve() == project.resolve():
        raise ValueError('Keep audition outputs inside a new project subdirectory')
    if (Path(config['name']).name != config['name'] or not config['name'].strip()
            or config['name'] in ('.', '..', '纯配音')):
        raise ValueError('Use a plain audition file name')
    ffmpeg = executable('ffmpeg')
    with wave.open(str(source),'rb') as wav:
        if (wav.getnchannels(),wav.getsampwidth()) != (1,2):
            raise ValueError('Expected mono 16-bit PCM source')
        sr=wav.getframerate()
        data=np.frombuffer(wav.readframes(wav.getnframes()),dtype='<i2')
    edits=config.get('pause_insertions',[])
    protected = list(config.get('protected_speech', []))
    if 'source_phrases' in config:
        check_script({'phrases': config['source_phrases']}, text)
        protected.extend([p['start'], p['end']] for p in config['source_phrases'])
    placed, time_map = edit_samples(data, sr, trims=config.get('pause_trims', []),
        insertions=edits, lead=config.get('lead_seconds', 0), duration=total,
        protected=protected)
    phrases = None
    if 'source_phrases' in config:
        phrases = map_phrases(config['source_phrases'], time_map)
        time_map['phrases'] = phrases
    output.mkdir(exist_ok=False)
    work = output/'work'
    work.mkdir()
    placed_path=work/'voice-placed.wav'
    with wave.open(str(placed_path),'wb') as wav:
        wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(sr);wav.writeframes(placed.tobytes())
    time_map.update(source_sha256=fingerprints[source], output_sha256=sha256(placed_path))
    write_json(output/'配音时间映射.json',time_map)
    vgain=loudness_gain(loudness(placed_path),target=config['voice_lufs'],peak_ceiling=-3)
    voice=output/'纯配音.wav'
    run([ffmpeg,'-n','-v','error','-i',placed_path,'-af',f'volume={vgain}dB','-ar','48000',voice])
    raw=work/'music-excerpt.wav'
    run([ffmpeg,'-n','-v','error','-ss',music_config['source_in'],'-i',music_source,
         '-t',total,'-ar','48000','-ac','2',raw])
    mgain=loudness_gain(loudness(raw),target=music_config['lufs'],peak_ceiling=-6)
    music=work/'music-shaped.wav'
    run([ffmpeg,'-n','-v','error','-i',raw,'-af',_music_filter(mgain,total,fades),music])
    premix=work/'premix.wav'
    run([ffmpeg,'-n','-v','error','-i',voice,'-i',music,'-filter_complex',
         '[0:a]pan=stereo|c0=c0|c1=c0[v];[v][1:a]amix=inputs=2:normalize=0:duration=longest[a]',
         '-map','[a]','-c:a','pcm_s24le',premix])
    gain=loudness_gain(loudness(premix),target=config['mix_lufs'],peak_ceiling=-1.5)
    final=output/(config['name']+'.wav')
    run([ffmpeg,'-n','-v','error','-i',premix,'-af',f'volume={gain}dB','-c:a','pcm_s24le',final])
    mp3=final.with_suffix('.mp3');dry=voice.with_suffix('.mp3')
    for src,dest in [(final,mp3),(voice,dry)]:
        run([ffmpeg,'-n','-v','error','-i',src,'-c:a','libmp3lame','-b:a','192k',dest])
    screening = screen_audition(voice, music, mp3, fades, phrases=phrases, master=final,
                                 premix=premix, dry=dry, gain_db=gain, duration=total)
    check = screening['mix_check']
    for key in ('mix', 'dry'):
        if check['streams'][key]['codec'] != 'mp3':
            raise ValueError('Expected MP3 audition and dry encode')
    write_json(output/'混音校验.json', check)
    write_json(output/'声音节奏复核.json', screening)
    if phrases is not None:
        write_json(output/'试听词组.json', {
            'schema': 2, 'audio_sha256': check['sha256']['mix'], 'duration': total,
            'time_map_sha256': sha256(output/'配音时间映射.json'), 'frame_mode': 'onset_floor',
            'method': config.get('phrase_method', 'Source phrase timings mapped through preserved PCM'),
            'phrases': phrases, 'human_listening': 'pending', 'audio_approved': False})
    record={'config':config,'script_sha256':sha256(script),'raw_tts_seconds':len(data)/sr,
      'duration_seconds':float(probe(mp3)['format']['duration']),
      'pause_insertions':edits,'pause_trims':config.get('pause_trims', []),
      'voice_speed_changed':False,'preserved_pcm_verified':time_map['preserved_pcm_verified'],
      'source_tts_sha256':sha256(source),'time_map_sha256':sha256(output/'配音时间映射.json'),
      'source_request_sha256':fingerprints[tts/'request.json'],'source_job_sha256':fingerprints[tts/'job.json'],
      'config_sha256':config_hash, 'mix_check_sha256':sha256(output/'混音校验.json'),
      'audio_sha256':check['sha256'], 'music_excerpt_sha256':sha256(raw),
      'voice_gain_db':vgain,'music_gain_db':mgain,'mix_gain_db':gain,
      'mp3_measurements':loudness(mp3),'mp3_sha256':sha256(mp3),
      'wav_measurements':loudness(final),'dry_mp3_measurements':loudness(dry),
      'human_listening':'pending','technical_decode':'passed',
      'voice_measurements':loudness(voice),'music_measurements':loudness(music),
      'music_loop_status':'Continuous excerpt for this audition; loop seam not assessed or used'}
    if phrases is not None:
        record['speech_sha256'] = sha256(output/'试听词组.json')
    if (sha256(config_path) != config_hash or sha256(state_path) != state_hash
            or any(sha256(p) != digest for p, digest in fingerprints.items())
            or any(sha256(p) != check['sha256'][k] for k,p in
                   dict(voice=voice, music=music, master=final, premix=premix, mix=mp3, dry=dry).items())):
        raise ValueError('Inputs or approval changed while building audition')
    write_json(output/'声音制作记录.json',record)
    if state.get('locked_audio_sha256'):
        state.setdefault('prior_audio_locks', []).append(state.pop('locked_audio_sha256'))
    state.setdefault('audition_candidates', []).append({
        'label': config.get('label', config['name']), 'path': str(mp3.resolve()),
        'sha256': record['mp3_sha256'], 'duration': total})
    state.update(stage='等待用户审核声音',audio_generated=True,audio_approved=False,
        audition=str(mp3),audition_sha256=sha256(mp3),tts_requested=True,rendered=False,selection_pending=True)
    write_json(project/'项目状态.json',state)
    return {'audio':str(mp3),'dry':str(dry),'duration':record['duration_seconds'],'review':screening['review'],
            'measurements':record['mp3_measurements']}


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('config')
    parser.add_argument('--audit-existing', type=Path, metavar='NEW_REPORT',
                        help='Treat the argument as an existing audition directory and only write a new report')
    args=parser.parse_args()
    if args.audit_existing:
        import json
        if args.audit_existing.exists() or args.audit_existing.resolve().is_relative_to(Path(args.config).resolve()):
            parser.error('Save the report at a new path outside the audition directory')
        result = audit_existing(args.config)
        with args.audit_existing.open('x', encoding='utf8') as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
        print({'verified': result['checks']['passed'], 'report': str(args.audit_existing)})
    else:
        print(build(args.config))
