"""Build a reversible audio audition from an approved script and completed TTS."""
import argparse
import math
import wave
from pathlib import Path

import numpy as np

from .config import executable
from .io import read_json, write_json, sha256
from .media import run, loudness, loudness_gain, probe
from .tts import completed_job


def build(config_path):
    config = read_json(config_path)
    project = Path(config['project'])
    script = project/'文案待审.txt'
    state = read_json(project/'项目状态.json')
    if not state.get('copy_approved') or state.get('approved_script_sha256') != sha256(script):
        raise ValueError('This exact script must be approved before building an audition')
    source = completed_job(config['tts_directory'])
    output = project/config['output_directory']
    output.mkdir(exist_ok=False)
    work = output/'work';work.mkdir()
    ffmpeg = executable('ffmpeg')
    with wave.open(str(source),'rb') as wav:
        if (wav.getnchannels(),wav.getsampwidth()) != (1,2):
            raise ValueError('Expected mono 16-bit PCM source')
        sr=wav.getframerate()
        data=np.frombuffer(wav.readframes(wav.getnframes()),dtype='<i2')
    pieces=[np.zeros(round(config.get('lead_seconds',0)*sr),dtype='<i2')]
    last=0
    edits=config.get('pause_insertions',[])
    for edit in edits:
        cut=round(edit['source_seconds']*sr)
        if not last < cut < len(data) or edit['extra_seconds'] < 0:
            raise ValueError('Pause insertions must be ordered, internal and nonnegative')
        vicinity=data[max(0,cut-round(.012*sr)):cut+round(.012*sr)].astype(float)/32768
        db=20*math.log10(max(float(np.sqrt(np.mean(vicinity**2))),1e-12))
        if db > -38:
            raise ValueError(f'Insertion at {cut/sr} is not in measured quiet audio ({db:.1f} dBFS)')
        pieces.extend([data[last:cut],np.zeros(round(edit['extra_seconds']*sr),dtype='<i2')])
        last=cut
    pieces.append(data[last:])
    placed=np.concatenate(pieces)
    total=float(config['duration_seconds'])
    if len(placed) > round(total*sr):
        raise ValueError('Requested duration would truncate speech')
    placed=np.pad(placed,(0,round(total*sr)-len(placed)))
    placed_path=work/'voice-placed.wav'
    with wave.open(str(placed_path),'wb') as wav:
        wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(sr);wav.writeframes(placed.tobytes())
    vgain=loudness_gain(loudness(placed_path),target=config['voice_lufs'],peak_ceiling=-3)
    voice=output/'纯配音.wav'
    run([ffmpeg,'-n','-v','error','-i',placed_path,'-af',f'volume={vgain}dB','-ar','48000',voice])
    music_config=config['music'];music_source=Path(music_config['source'])
    if sha256(music_source)!=music_config['source_sha256']:
        raise ValueError('Music source identity changed')
    if music_config['source_in']+total > float(probe(music_source)['format']['duration']):
        raise ValueError('Music excerpt exceeds source duration')
    raw=work/'music-excerpt.wav'
    run([ffmpeg,'-n','-v','error','-ss',music_config['source_in'],'-i',music_source,
         '-t',total,'-ar','48000','-ac','2',raw])
    mgain=loudness_gain(loudness(raw),target=music_config['lufs'],peak_ceiling=-6)
    music=work/'music-shaped.wav'
    run([ffmpeg,'-n','-v','error','-i',raw,'-af',
         f"volume={mgain}dB,afade=t=in:d={music_config['fade_in']},afade=t=out:st={total-music_config['fade_out']}:d={music_config['fade_out']}",music])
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
        run([ffmpeg,'-v','error','-i',dest,'-f','null','-'])
    record={'config':config,'script_sha256':sha256(script),'raw_tts_seconds':len(data)/sr,
      'duration_seconds':float(probe(mp3)['format']['duration']),
      'pause_insertions':edits,'voice_speed_changed':False,
      'voice_gain_db':vgain,'music_gain_db':mgain,'mix_gain_db':gain,
      'mp3_measurements':loudness(mp3),'mp3_sha256':sha256(mp3),
      'human_listening':'pending','technical_decode':'passed',
      'music_loop_status':'Continuous excerpt for this audition; loop seam not assessed or used'}
    write_json(output/'声音制作记录.json',record)
    state.update(stage='等待用户审核声音',audio_generated=True,audio_approved=False,
        audition=str(mp3),audition_sha256=sha256(mp3),tts_requested=True,rendered=False)
    write_json(project/'项目状态.json',state)
    return {'audio':str(mp3),'dry':str(dry),'duration':record['duration_seconds'],
            'measurements':record['mp3_measurements']}


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('config')
    args=parser.parse_args();print(build(args.config))
