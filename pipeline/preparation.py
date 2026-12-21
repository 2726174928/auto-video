"""Prepare a reviewed, project-local timeline from an explicit production config.

No generation, network requests or rendering occurs on import.
"""
import json
from pathlib import Path
import re
import shutil
import wave
import tempfile

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .config import executable
from .io import fingerprint, sha256
from .media import extract_frames, run
from .timeline import write_timeline, crop_parameters, safe_media_path
from .cache import LocalCache, copy_atomic, key_for
from .io import read_json, write_json
from .performance import Timings


def write(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def normalise(source, destination, target=-16, peak=-3):
    ff = executable('ffmpeg')
    result = run([ff, '-hide_banner', '-nostats', '-i', source, '-af',
                  f'loudnorm=I={target}:TP={peak}:LRA=8:print_format=json', '-f', 'null', '-'])
    m = json.loads(re.search(rb'\{\s*"input_i".*?\}', result.stderr, re.S).group())
    af = (f'loudnorm=I={target}:TP={peak}:LRA=8:linear=true:'
          f'measured_I={m["input_i"]}:measured_TP={m["input_tp"]}:'
          f'measured_LRA={m["input_lra"]}:measured_thresh={m["input_thresh"]}:offset={m["target_offset"]}')
    run([ff, '-n', '-v', 'error', '-i', source, '-af', af, '-ar', '48000', '-c:a', 'pcm_s16le', destination])


def volume_envelope(points):
    """Explicit continuous gain in dB; no speed/pitch change or automatic pumping."""
    import math
    points = [(float(t), float(db)) for t, db in points]
    if not points or any(not math.isfinite(v) for row in points for v in row):
        raise ValueError('Gain envelope needs finite points')
    if points[0][0] != 0 or any(b[0] <= a[0] for a,b in zip(points,points[1:])):
        raise ValueError('Gain points must start at zero and have increasing times')
    expr = str(points[-1][1])
    for (t0,d0),(t1,d1) in reversed(list(zip(points,points[1:]))):
        ramp=f'({d0}+({d1-d0})*(t-{t0})/{t1-t0})'
        expr=f'if(lt(t,{t1}),{ramp},{expr})'
    return f"volume='pow(10,({expr})/20)':eval=frame"


def evidence(project, plan, cache=None, final_project=None):
    cache = cache or LocalCache()
    final_project = final_project or project
    pre = project/'制作前资料'
    font = ImageFont.truetype(plan['evidence_font'], 15)
    records=[]
    for start in range(0,len(plan['shots']),4):
        group=plan['shots'][start:start+4]
        sheet=Image.new('RGB',(840,len(group)*530),'#eae7e2');draw=ImageDraw.Draw(sheet)
        for i,s in enumerate(group):
            moving=s['hold']-s.get('freeze_tail_seconds',0)
            times=[s['in']+min(s['hold']*fraction,moving-1/plan['fps'])*s['speed']
                   for fraction in [.05,.5,.95]]
            files={f'frame-{j}.jpg':pre/f'shot-{start+i+1:02d}-{j}.jpg' for j in range(3)}
            def create_frames(folder):
                return extract_frames(project/'assets'/s['asset'],times,
                                      [folder/name for name in files],450)
            actual=cache.run('evidence-frames',[project/'assets'/s['asset'],executable('ffmpeg')],
                            {'times':times,'width':450,'version':2},files,create_frames)
            for j,fraction in enumerate([.05,.5,.95]):
                t=times[j]
                f=pre/f'shot-{start+i+1:02d}-{j}.jpg'
                im=Image.open(f);w,h=im.size;c=s['crop'];z=c['zoom'];x=c['x'];y=c['y']
                im=im.crop(((x-.5/z)*w,(y-.5/z)*h,(x+.5/z)*w,(y+.5/z)*h));im.thumbnail((270,480))
                sheet.paste(im,(j*280,i*530))
                pt=s['at']+(s['end']-s['at'])*fraction
                draw.text((j*280,i*530+480),f'{start+i+1:02d}/{s["id"]} src {t:.3f}\nfilm {pt:.3f} {s["shot_scale"]}',font=font,fill='black')
                records.append({'source_id':s['id'],'requested_source_seconds':t,'decoded_source_seconds':actual[j]['decoded_seconds'],'timeline_seconds':pt,'crop':c,'file':str(final_project/'制作前资料'/f.name),'precision':'first decoded frame at or after requested time; crop applied in contact sheet'})
        sheet.save(pre/f'选段分组_{start+1:02d}-{start+len(group):02d}.jpg',quality=91)
    write(pre/'选段证据.json',records)


def _prepare(config, project, final_project, cache, timing):
    pre=project/'制作前资料';pre.mkdir(exist_ok=True)
    (project/'work').mkdir(exist_ok=True)
    # Validate crop geometry before creating assets or encoding any audio.
    for spec in config['shots']:
        crop_parameters(spec['crop'],config['width'],config['height'])
    assets=project/'assets';assets.mkdir(exist_ok=False)
    shots=[];cursor=0;source_records=[]
    for spec in config['shots']:
        tag=json.loads(Path(spec['tag']).read_text(encoding='utf-8'))
        source=Path(tag['source']);fp=fingerprint(source)
        old=tag['color']['source_fingerprint']
        if [fp['source_size'],fp['source_mtime_ns']] != old:
            raise ValueError('Source changed: '+tag['id'])
        master=Path(tag['color']['master']);asset=tag['id']+'_SDR母版.mp4'
        shutil.copy2(master,assets/asset)
        length=spec['frames']/config['fps']
        freeze=float(spec.get('freeze_tail_seconds',0))
        if freeze < 0 or freeze >= length:raise ValueError('Invalid terminal freeze length')
        src_end=spec['in']+(length-freeze)*spec['speed']
        duration=float(cache.probe(master)['format']['duration'])
        if src_end>duration+1e-7:raise ValueError('Trim exceeds source: '+tag['id'])
        shot={**spec,'id':tag['id'],'source':str(source),'source_fingerprint':fp,'asset':asset,
              'master':str(final_project/'assets'/asset),'source_duration':duration,'at':cursor/config['fps'],
              'end':cursor/config['fps']+length,'source_out':src_end,'hold':length,
              'incoming':{'kind':'cut','seconds':0},'color':{'master_sha256':cache.identity(master)['sha256'],
              'lut_sha256':cache.identity(Path(tag['color']['lut']))['sha256'] if tag['color'].get('lut') else None,
              'basis':tag['color'].get('basis','unchanged fixed LUT SDR master; selected interval rechecked')}}
        shots.append(shot);cursor+=spec['frames']
        if freeze:
            frame_time=src_end-spec['speed']/config['fps']
            still=f'{tag["id"]}_hold.png'
            cache.run('freeze-frame',[master,executable('ffmpeg')],{'time':frame_time,'version':2},
                      {still:assets/still},
                      lambda folder:extract_frames(master,[frame_time],[folder/still]))
            shot['freeze_asset']=still;shot['freeze_source_time']=frame_time
        source_records.append({'id':tag['id'],'source':str(source),'sha256':cache.identity(source)['sha256'],'fingerprint':fp,
                               'previous_render_count':spec['previous_render_count']})
    total=cursor/config['fps']
    raw=Path(config['voice_raw'])
    with wave.open(str(raw),'rb') as wav:
        rate=wav.getframerate();assert wav.getnchannels()==1 and wav.getsampwidth()==2
        data=np.frombuffer(wav.readframes(wav.getnframes()),dtype='<i2').copy()
    from .audio_edit import edit_samples, map_interval, number
    trim=number(config['voice_trim_head'])
    head=round(trim*rate)
    if trim < 0 or head >= len(data):
        raise ValueError('Invalid voice trim')
    edits, insertions = [], []
    for e in config['pause_edits']:
        a,b=map(number,e['silence'])
        if not trim <= a < b <= len(data)/rate or number(e['target']) < 0:
            raise ValueError('Invalid pause window')
        cut=round((a+b)/2*rate);extra=max(0,round((e['target']-(b-a))*rate))
        insertions.append({'source_seconds': (cut-head)/rate, 'extra_seconds': extra/rate})
        edits.append({'at':cut/rate,'inserted_seconds':extra/rate,'silence':[a,b],'target':e['target']})
    def relative(t):
        return (round(number(t)*rate)-head)/rate
    protected = [[relative(a),relative(b)] for a,b in config.get('protected_speech', [])]
    data, mapping = edit_samples(data[head:],rate,duration=total,insertions=insertions,protected=protected)
    placed=project/'work/voice-with-pauses.wav'
    with wave.open(str(placed),'wb') as wav:
        wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(rate);wav.writeframes(data.tobytes())
    events = []
    for e in config['voice_sentences']:
        start, end = map_interval(relative(e['start']), relative(e['end']), mapping)
        events.append({'text':e['text'],'at':start,'end':end,
                       'source':'ASR plus measured quiet boundaries; approximate'})
    voice=assets/'旁白.wav'
    with timing.stage('voice_normalise'):
        cache.run('normalise',[placed,executable('ffmpeg')],{'target':-16,'peak':-3,'version':1},
                  {'voice.wav':voice},lambda folder:normalise(placed,folder/'voice.wav'))
    ff=executable('ffmpeg')
    if config.get('voice_gain_points'):
        original=project/'work/voice-normalised.wav';shutil.copy2(voice,original)
        # Output is still staged, so replace only this generated intermediate.
        voice.unlink()
        run([ff,'-n','-v','error','-i',original,'-af',volume_envelope(config['voice_gain_points']),voice])
    with timing.stage('voice_preview'):
        run([ff,'-n','-v','error','-i',voice,'-af','volume=-5dB','-c:a','libmp3lame','-b:a','192k',pre/'纯配音试听.mp3'])
        shutil.copy2(voice,pre/'纯配音.wav')
    raw_music=project/'work/music-raw.wav';music_source=Path(config['music']['source'])
    with timing.stage('music_prepare'):
        run([ff,'-n','-v','error','-ss',config['music']['in'],'-i',music_source,'-t',total,'-ac','2','-ar','48000',raw_music])
        gain=float(config.get('music_target_lufs',-30))-float(cache.loudness(raw_music)['input_i'])
        music=assets/'伴奏.wav'
        dynamics=','+volume_envelope(config['music_gain_points']) if config.get('music_gain_points') else ''
        fade_in=float(config.get('music_fade_in_seconds',0.3))
        fade_out=float(config.get('music_fade_out_seconds',1.0))
        tail_silence=float(config.get('music_tail_silence_seconds',0.2))
        if not (0 < fade_in <= total and 0 < fade_out <= total and 0 <= tail_silence <= total-fade_out):
            raise ValueError('Music fades must fit the timeline')
        run([ff,'-n','-v','error','-i',raw_music,'-af',f'volume={gain}dB{dynamics},afade=t=in:d={fade_in},afade=t=out:st={total-tail_silence-fade_out}:d={fade_out}',music])
    mix=pre/'配音伴奏试听.wav'
    with timing.stage('mix'):
        run([ff,'-n','-v','error','-i',voice,'-i',music,'-filter_complex',
             '[0:a]pan=stereo|c0=c0|c1=c0[v];[v][1:a]amix=inputs=2:normalize=0:duration=longest,volume=0.7071067811865476[a]',
             '-map','[a]',mix])
    shutil.copy2(music,pre/'独立伴奏_本片取段.wav')
    # An approved audition is the sound master; preparation must not remix it.
    approved=config.get('approved_audio')
    if approved:
        source=Path(approved['source'])
        if sha256(source)!=approved['sha256']:
            raise ValueError('Approved audio hash changed')
        audio_duration=float(cache.probe(source)['format']['duration'])
        if abs(audio_duration-total)>0.08:
            raise ValueError('Approved audio duration differs from the timeline')
        locked_name='已确认混音'+source.suffix
        shutil.copy2(source,assets/locked_name)
        run([ff,'-y','-v','error','-i',source,'-c:a','pcm_s16le',mix])
        for key,target in [('voice_stem',voice),('music_stem',music)]:
            if approved.get(key):shutil.copy2(approved[key],target)
        if config.get('rhythm') or (approved.get('voice_stem') and approved.get('music_stem')):
            from .mixcheck import verify_mix
            check = verify_mix(voice, music, assets/locked_name, duration=total,
                               expected_hashes={'mix': approved['sha256']})
            write(pre/'混音校验.json', check)
        shutil.copy2(voice,pre/'纯配音.wav')
        shutil.copy2(music,pre/'独立伴奏_本片取段.wav')
        run([ff,'-y','-v','error','-i',voice,'-c:a','libmp3lame','-b:a','192k',pre/'纯配音试听.mp3'])
    plan={'name':final_project.name,'product':config.get('product'),'duration':total,'width':config['width'],'height':config['height'],
          'fps':config['fps'],'original_audio':'discarded','subtitles':False,'cards':False,
          'original_text':config['text'],'sent_text':config['text'],'shots':shots,'voice_events':events,
          'audio_tracks':[{'src':'assets/旁白.wav','volume':.7071067811865476},{'src':'assets/伴奏.wav','volume':.7071067811865476}],
          'voice_processing':{'speaker':config['speaker'],'speech_rate':config.get('speech_rate',0),'pause_edits':edits,'trim_head_seconds':trim,
                              'post_speed_change':False,'new_synthesis':True,'raw_sha256':sha256(raw)},
          'music':{**config['music'],'sha256':cache.identity(music_source)['sha256']},'evidence_font':config['evidence_font'],
          'g3_full_av':'待用户完整连续视听'}
    plan['voice_processing']['new_synthesis']=config.get('new_synthesis',True)
    if config.get('rhythm'):
        plan['rhythm']=config['rhythm']
    if config.get('editorial_contract'):
        plan['editorial_contract']=config['editorial_contract']
        from .editorial import evaluate
        editorial=evaluate(plan,read_json(safe_media_path(final_project,config['editorial_contract']['path'])))
        if editorial['errors']:
            raise ValueError('; '.join(editorial['errors']))
    if approved:
        plan['audio_tracks']=[{'src':'assets/'+locked_name,'volume':1},
                              {'src':'assets/旁白.wav','volume':0},
                              {'src':'assets/伴奏.wav','volume':0}]
        plan['approved_audio']={**approved,'render_track':'assets/'+locked_name,
                                'editing_note':'Approved mix plays; separate stems are muted. To edit stems, mute approved mix and set both stems to volume 1.'}
    plan['voice_processing']['gain_points']=config.get('voice_gain_points',[])
    plan['music']['gain_points']=config.get('music_gain_points',[])
    plan['music']['fades']={'in_seconds':fade_in,'out_seconds':fade_out,'tail_silence_seconds':tail_silence}
    write(project/'plan.json',plan);write_timeline(project/'plan.json')
    write(pre/'本版用源记录.json',source_records)
    measured=cache.loudness(mix)
    write(pre/'声音测量.json',{'mixed':measured,'voice_events':events,'post_speed_change':False,
         'sentence_span_coverage':sum(e['end']-e['at'] for e in events)/total,'coverage_definition':'sentence spans include internal gaps, not VAD fraction'})
    for name in ['原稿.txt','送读稿.txt']:(pre/name).write_text(config['text'],encoding='utf-8')
    with timing.stage('evidence'):
        evidence(project,plan,cache,final_project)
    return {'project':str(final_project),'duration':total,'voice_events':events,'mixed':measured}


def prepare(config_file, cache_root=None):
    config=read_json(config_file)
    if config.get('arrangement'):
        from .direction import compile_selection
        config=compile_selection(config)
    project=Path(config['project']).resolve();project.mkdir(parents=True,exist_ok=True)
    timing=Timings(project/'performance','prepare');cache=LocalCache(cache_root)
    manifest_file=project/'preparation-manifest.json'
    try:
        with timing.stage('validate_and_identity'):
            for spec in config['shots']:
                crop_parameters(spec['crop'],config['width'],config['height'])
            prior=read_json(manifest_file) if manifest_file.is_file() else {}
            # Never absorb or overwrite a pre-existing hand-edited project.
            if not prior and ((project/'plan.json').exists() or (project/'film.html').exists()):
                raise ValueError('Existing project has no preparation manifest; use a new project directory')
            for name,digest in prior.get('managed_files',{}).items():
                file=project/name
                if file.exists() and sha256(file)!=digest:
                    raise ValueError('User edits detected; preserve them and prepare a new version: '+name)
            deps=[Path(config['voice_raw']),Path(config['music']['source']),Path(config['evidence_font']),
                  executable('ffmpeg'),executable('ffprobe'),Path(__file__),
                  Path(__file__).with_name('media.py'),Path(__file__).with_name('timeline.py'),
                  Path(__file__).with_name('cache.py'),Path(__file__).with_name('audio_edit.py'),
                  Path(__file__).with_name('mixcheck.py')]
            if config.get('editorial_contract'):
                contract=config['editorial_contract']
                contract_path=safe_media_path(project,contract['path'])
                if sha256(contract_path)!=contract['sha256']:
                    raise ValueError('Editorial contract identity changed')
                deps.extend([contract_path,Path(__file__).with_name('editorial.py')])
            if config.get('approved_audio'):
                deps.extend(Path(config['approved_audio'][key]) for key in ('source','voice_stem','music_stem') if config['approved_audio'].get(key))
            for spec in config['shots']:
                tag=read_json(spec['tag'])
                deps.extend([Path(spec['tag']),Path(tag['source']),Path(tag['color']['master'])])
                if tag['color'].get('lut'):deps.append(Path(tag['color']['lut']))
            identity=key_for({'config':config,'dependencies':[cache.identity(d) for d in dict.fromkeys(deps)]})
            if prior.get('identity')==identity and all((project/n).is_file() for n in prior.get('active_files',[])):
                result={**prior['result'],'cache_status':'complete_hit'}
                result['performance_file']=timing.finish(cache_hits=cache.hits+1,cache_misses=cache.misses)
                return result
        with tempfile.TemporaryDirectory(prefix='.prepare-',dir=project) as temp:
            staging=Path(temp).resolve()
            if staging.parent!=project:raise ValueError('Invalid staging directory')
            with timing.stage('prepare_artifacts'):
                result=_prepare(config,staging,project,cache,timing)
            files=sorted(f.relative_to(staging).as_posix() for f in staging.rglob('*') if f.is_file())
            managed=prior.get('managed_files',{}).copy()
            with timing.stage('commit_artifacts'):
                # Preflight every destination before writing any of them.
                for name in files:
                    if (project/name).exists() and name not in managed:
                        raise FileExistsError('Refusing to overwrite unmanaged file: '+name)
                for name in files:
                    digest=sha256(staging/name)
                    if not (project/name).is_file() or sha256(project/name)!=digest:
                        copy_atomic(staging/name,project/name)
                    managed[name]=digest
                    write_json(manifest_file,{'status':'committing','managed_files':managed})
                write_json(manifest_file,{'status':'completed','identity':identity,'managed_files':managed,
                                         'active_files':files,'result':result})
        result['cache_status']='rebuilt'
        result['performance_file']=timing.finish(cache_hits=cache.hits,cache_misses=cache.misses)
        return result
    except BaseException:
        timing.finish(status='failed',cache_hits=cache.hits,cache_misses=cache.misses)
        raise


if __name__=='__main__':
    import sys
    print(json.dumps(prepare(sys.argv[1]),ensure_ascii=False,indent=2))
