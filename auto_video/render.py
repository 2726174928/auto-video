"""Fast execution of reviewed plans; shared caches, bounded parallelism, one-pass QC."""
import argparse,asyncio,pathlib,json,hashlib,subprocess,concurrent.futures,shutil,wave,re,os,time
from PIL import Image,ImageDraw,ImageFont
import edge_tts
from .runtime import tool, font_path
from .plan import load_plan
def main():
 ap=argparse.ArgumentParser();ap.add_argument('plan',type=pathlib.Path);ap.add_argument('--phase',choices=['voice','render','all'],default='all');ap.add_argument('--resume',action='store_true',help='Preserve existing timeline; only use with unchanged plan');ap.add_argument('--workers',type=int,default=2);ap.add_argument('--threads',type=int,default=2);ap.add_argument('--encoder',choices=['cpu','qsv'],default='cpu');ap.add_argument('--preview',choices=['cached','full','original'],default='cached');ap.add_argument('--cache-root',type=pathlib.Path);ap.add_argument('--fresh-shots',action='store_true');a=ap.parse_args()
 started=time.perf_counter();timings={};last=started
 def mark(stage):
  nonlocal last
  now=time.perf_counter();timings[stage]=round(now-last,3);last=now;print('STAGE',stage,timings[stage],flush=True)
 if not 1<=a.workers<=4 or not 1<=a.threads<=8:ap.error('workers must be 1..4, threads 1..8')
 a.plan=a.plan.resolve();plan=load_plan(a.plan);O=a.plan.parent;R=pathlib.Path(plan['workspace']);FF=tool('ffmpeg');FP=tool('ffprobe');P=O/'openfilm';A=P/'assets';W=O/'work'
 C=a.cache_root or R/'cache/feed-video-v1'
 for p in [C/'probe',C/'voice',C/'shots']:p.mkdir(parents=True,exist_ok=True)
 for p in [A,W]:p.mkdir(parents=True,exist_ok=True)
 f=P/'film.html';old=f.read_text(encoding='utf8') if f.exists() else ''
 if a.phase!='voice' and '<video' in old and not a.resume:raise RuntimeError('Existing edited timeline: new version or --resume required')
 if plan.get('subtitles') or plan.get('cards') or plan['source_audio']!='discard_all':raise ValueError('This workflow implements picture-only sources and no text overlays.')
 if (plan.get('width'),plan.get('height'),plan.get('fps'))!=(1080,1920,30):raise ValueError('This renderer currently supports 1080x1920 at 30fps only')
 def run(cmd):
  p=subprocess.run([str(x) for x in cmd],capture_output=True,encoding='utf8',errors='replace')
  if p.returncode:raise RuntimeError(p.stderr[-4500:])
  return p
 def fingerprint(p):
  p=pathlib.Path(p).resolve();s=p.stat();return [str(p),s.st_size,s.st_mtime_ns]
 def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()[:24]
 def probe(p):
  cache=C/'probe'/(digest(fingerprint(p))+'.json')
  if cache.exists():return json.loads(cache.read_text(encoding='utf8'))
  data=json.loads(run([FP,'-v','error','-show_streams','-show_format','-of','json',p]).stdout);cache.write_text(json.dumps(data),encoding='utf8');return data
 def local_file(src,dst):
  if dst.exists():return
  dst.parent.mkdir(parents=True,exist_ok=True)
  try:os.link(src,dst)
  except OSError:shutil.copy2(src,dst)
 source_facts={}
 for g in plan['sections']:
  for s in g['shots']:
   if s['source'] not in source_facts:source_facts[s['source']]=probe(s['source'])
   actual=float(source_facts[s['source']]['format']['duration'])
   if s['in']<0 or s['available']<=0 or s['in']+s['available']>actual+.001:raise ValueError('Trim capacity exceeds source duration: '+s['id'])
 mark('source_probe')
 async def speech():
  cfg=plan['voice'];semaphore=asyncio.Semaphore(3)
  async def one(i,g):
   signature=hashlib.sha256(json.dumps([g['text'],cfg],ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:12]
   mp3=C/'voice'/(signature+'.mp3');wav=C/'voice'/(signature+'-trim-v2.wav')
   previous=W/('voice-%d-%s.mp3'%(i,signature))
   if previous.exists() and not mp3.exists():shutil.copy2(previous,mp3)
   previous_wav=W/(previous.stem+'-trim-v2.wav')
   supplied=pathlib.Path(g.get('voice_file','__missing__'))
   if not previous_wav.exists() and supplied.is_file():previous_wav=supplied
   if previous_wav.exists() and not wav.exists():shutil.copy2(previous_wav,wav)
   if not mp3.exists() and not wav.exists():
    print('Synthesizing',plan['name'],i+1,flush=True)
    temp=W/(signature+'.voice.partial.mp3')
    async with semaphore:await edge_tts.Communicate(g['text'],voice=cfg['name'],rate=cfg['rate'],pitch=cfg['pitch']).save(str(temp))
    temp.replace(mp3)
   if not wav.exists():
    temp=W/(signature+'.voice.partial.wav')
    await asyncio.to_thread(run,[FF,'-y','-loglevel','error','-i',mp3,'-af','silenceremove=start_periods=1:start_duration=0.03:start_threshold=-48dB,areverse,silenceremove=start_periods=1:start_duration=0.03:start_threshold=-48dB,areverse','-ac','1','-ar','48000','-c:a','pcm_s16le',temp]);temp.replace(wav)
   g['voice_file']=str(wav);g['voice_duration']=float(probe(wav)['format']['duration'])
  # Identical text uses one synthesis, even when repeated within this plan.
  groups={}
  for i,g in enumerate(plan['sections']):groups.setdefault(digest([g['text'],cfg]),[]).append((i,g))
  async def group(items):
   await one(*items[0])
   for _,g in items[1:]:g.update(voice_file=items[0][1]['voice_file'],voice_duration=items[0][1]['voice_duration'])
  await asyncio.gather(*(group(items) for items in groups.values()))
  a.plan.write_text(json.dumps(plan,ensure_ascii=False,indent=2),encoding='utf8')
 if a.phase in ('voice','all'):asyncio.run(speech())
 mark('voice')
 if a.phase=='voice':
  (O/'配音耗时.json').write_text(json.dumps({'timings_s':timings,'elapsed_s':round(time.perf_counter()-started,3)},ensure_ascii=False,indent=2),encoding='utf8');return
 if not all('voice_duration' in g for g in plan['sections']):raise ValueError('Run --phase voice first')
 # Allocate two pictures per spoken thought, honoring available content and frame boundaries.
 at=0;shots=[];voice_events=[];total_frames=0
 for gi,g in enumerate(plan['sections']):
  length=g['voice_duration']+g['pause']+(.2 if gi==0 else 0)
  frames=round(length*30);capacity=[int(s['available']*30) for s in g['shots']]
  if sum(capacity)<frames:raise ValueError('Section %d needs more visually reviewed footage (%ss, capacity %ss)'%(gi+1,frames/30,sum(capacity)/30))
  allocated=[min(c,frames//len(capacity)) for c in capacity];left=frames-sum(allocated)
  for i,c in enumerate(capacity):extra=min(left,c-allocated[i]);allocated[i]+=extra;left-=extra
  voice_events.append({'section':gi,'at':round(total_frames/30+(.2 if gi==0 else 0),6),'duration':g['voice_duration'],'text':g['text']})
  for s,n in zip(g['shots'],allocated):
   if n <= 0: continue
   shot=dict(s);shot.update(at=round(total_frames/30,6),duration=n/30,frames=n);shots.append(shot);total_frames+=n
 duration=total_frames/30
 if not 30<=duration<=90:raise ValueError('Need 30..90 seconds, got '+str(duration))
 plan.update(duration=duration,shots=shots,voice_events=voice_events)
 a.plan.write_text(json.dumps(plan,ensure_ascii=False,indent=2),encoding='utf8')
 # Join phrase files using PCM frames and explicit pauses; no atempo or pitch-time correction.
 voice=A/'narration.wav'
 with wave.open(str(voice),'wb') as out:
  out.setparams((1,2,48000,0,'NONE','not compressed'));position=0
  for e in voice_events:
   target=round(e['at']*48000)
   if target>position:out.writeframes(b'\0\0'*(target-position));position=target
   with wave.open(plan['sections'][e['section']]['voice_file'],'rb') as src:
    assert src.getnchannels()==1 and src.getsampwidth()==2 and src.getframerate()==48000
    out.writeframes(src.readframes(src.getnframes()));position+=src.getnframes()
  count=round(duration*48000)-position
  if count>0:out.writeframes(b'\0\0'*count)
 mark('timeline_and_pcm')
 sources=A/'originals';proxies=A/'preview-sdr';sources.mkdir(exist_ok=True);proxies.mkdir(exist_ok=True)
 unique={s['id']:s for s in shots}
 if len(unique)!=len({s['source'] for s in shots}):raise ValueError('Shot ids must identify unique source files')
 proxy_index={}
 if a.preview in ('cached','full'):
  # Match original path+size+mtime, never ids alone across unrelated source folders.
  for other in R.rglob('plan.json'):
   try:
    data=json.loads(other.read_text(encoding='utf8'))
    for group in data['sections']:
     for shot in group['shots']:
      candidate=other.parent/'openfilm/assets/preview-sdr'/(shot['id']+'.mp4')
      preserved=other.parent/'openfilm/assets/originals'/(shot['id']+pathlib.Path(shot['source']).suffix)
      source_stat=pathlib.Path(shot['source']).stat()
      if candidate.exists() and preserved.exists():
       saved_stat=preserved.stat()
       if (saved_stat.st_size,saved_stat.st_mtime_ns)==(source_stat.st_size,source_stat.st_mtime_ns):proxy_index[digest(fingerprint(shot['source']))]=candidate
   except (OSError,ValueError,KeyError):continue
 def whole_proxy(s):
  source=pathlib.Path(s['source']);original=sources/(s['id']+source.suffix);dest=proxies/(s['id']+'.mp4')
  if not original.exists():shutil.copy2(source,original)
  if a.preview=='original':return
  candidate=proxy_index.get(digest(fingerprint(source)))
  if not dest.exists() and candidate:local_file(candidate,dest)
  if a.preview=='cached':
   return
  tone='zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,' if s['hdr'] else ''
  expected=float(source_facts[s['source']]['format']['duration'])
  good=False
  if dest.exists():
   try:good=abs(float(probe(dest)['format']['duration'])-expected)<.15
   except (ValueError,KeyError,RuntimeError):pass
  if not good:
   print('Proxy',plan['name'],s['id'],flush=True)
   partial=W/('proxy-'+dest.stem+'.partial.mp4')
   run([FF,'-y','-loglevel','error','-threads',a.threads,'-i',source,'-an','-filter_threads',a.threads,'-vf','scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,'+tone+'setsar=1,fps=30,format=yuv420p','-c:v','libx264','-threads',a.threads,'-preset','veryfast','-crf','20','-map_metadata','-1','-color_primaries','bt709','-color_trc','bt709','-colorspace','bt709',partial])
   for attempt in range(6):
    try:partial.replace(dest);break
    except PermissionError:
     if attempt==5:raise
     time.sleep(1)
 with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as pool:list(pool.map(whole_proxy,unique.values()))
 mark('project_media')
 music=A/'music.mp3'
 if not music.exists():shutil.copy2(plan['music'],music)
 tags=[]
 for i,s in enumerate(shots):
  relative='assets/preview-sdr/'+s['id']+'.mp4' if (proxies/(s['id']+'.mp4')).exists() else 'assets/originals/'+s['id']+pathlib.Path(s['source']).suffix
  tags.append('<video src="%s#t=%.6f,%.6f" at="%.6f" muted volume="0" id="shot%d" style="width:1080px;height:1920px;object-fit:cover"></video>'%(relative,s['in'],s['in']+s['duration'],s['at'],i))
 # Read again immediately before writing; preserve any existing user timeline.
 old=f.read_text(encoding='utf8') if f.exists() else ''
 if '<video' not in old:f.write_text('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=1080, height=1920"></head><body><section>'+'\n'.join(tags)+'</section><section><audio src="assets/narration.wav" volume="1"></audio></section><section><audio src="assets/music.mp3#t=0,%.6f" volume="0.1"></audio></section></body></html>'%duration,encoding='utf8')
 def render_key(s):return digest([fingerprint(s['source']),s['in'],s['frames'],s['hdr'],a.encoder,'scale-first-veryfast-crf18-v1'])
 def render(it):
  i,s=it;key=render_key(s);dest=C/'shots'/(key+'.mp4');meta=dest.with_suffix('.json')
  if dest.exists() and meta.exists() and not a.fresh_shots:return dest
  print('Render',plan['name'],i+1,s['reason'],flush=True)
  tone='zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,' if s['hdr'] else ''
  temp=W/('shot-%02d.partial.mp4'%i);enc=['-c:v','libx264','-preset','veryfast','-crf','18'] if a.encoder=='cpu' else ['-c:v','h264_qsv','-preset','veryfast','-global_quality','20']
  run([FF,'-y','-loglevel','error','-threads',a.threads,'-ss',s['in'],'-i',s['source'],'-an','-filter_threads',a.threads,'-vf','scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,'+tone+'setsar=1,fps=30,format=nv12','-frames:v',s['frames'],*enc,'-threads',a.threads,'-map_metadata','-1','-color_primaries','bt709','-color_trc','bt709','-colorspace','bt709',temp])
  facts=probe(temp);v=next(x for x in facts['streams'] if x['codec_type']=='video')
  assert int(v['nb_frames'])==s['frames'] and not any(x['codec_type']=='audio' for x in facts['streams'])
  temp.replace(dest);meta.write_text(json.dumps({'fingerprint':fingerprint(s['source']),'frames':s['frames'],'encoder':a.encoder}),encoding='utf8')
  return dest
 jobs={render_key(s):(i,s) for i,s in enumerate(shots)}
 with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as pool:rendered=dict(zip(jobs,pool.map(render,jobs.values())))
 clips=[rendered[render_key(s)] for s in shots]
 mark('picture_render')
 def concat_quote(p):return str(p.resolve()).replace('\\','/').replace("'", "'\\''")
 listing=W/'concat.txt';listing.write_text('\n'.join("file '%s'"%concat_quote(p) for p in clips),encoding='utf8');silent=O/(plan['name']+'_纯画面.mp4')
 run([FF,'-y','-f','concat','-safe','0','-i',listing,'-c','copy','-an','-movflags','+faststart',silent])
 graph='[1:a]highpass=f=70,loudnorm=I=-17:TP=-2:LRA=9,asplit=2[voice][trig];[2:a]loudnorm=I=-30:TP=-9:LRA=7,afade=t=in:st=0:d=0.5,afade=t=out:st=%.3f:d=1.2[bed];[bed][trig]sidechaincompress=threshold=0.025:ratio=4:attack=15:release=280[duck];[voice][duck]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=9[mix]'%(duration-1.2)
 final=O/(plan['name']+'_narrated.mp4');temp=O/(final.stem+'.partial.mp4')
 run([FF,'-y','-i',silent,'-i',voice,'-stream_loop','-1','-i',music,'-filter_complex_threads','1','-filter_complex',graph,'-map','0:v:0','-map','[mix]','-t',duration,'-c:v','copy','-c:a','aac','-b:a','192k','-ar','48000','-movflags','+faststart',temp]);temp.replace(final)
 mark('concat_mix')
 qc=O/'quality';qc.mkdir(exist_ok=True)
 meta=probe(final);v=next(s for s in meta['streams'] if s['codec_type']=='video');assert (v['width'],v['height'],v['r_frame_rate'])==(1080,1920,'30/1');assert abs(float(meta['format']['duration'])-duration)<.15;assert not any(s['codec_type']=='subtitle' for s in meta['streams'])
 assert not any(s['codec_type']=='audio' for s in probe(silent)['streams'])
 times=[min(duration-.15,s['at']+s['duration']/2) for s in shots]
 cuts=[t for s in shots[1:] for t in [max(0,s['at']-.067),min(duration-.034,s['at']+.067)]]
 frames=sorted(set(round(t*30) for t in times+cuts+[min(3,(total_frames-1)/30)]));select='+'.join('eq(n,%d)'%n for n in frames)
 # Full decode and all review images in one video pass, plus loudness on audio.
 scan=run([FF,'-hide_banner','-xerror','-threads',a.threads,'-i',final,'-map','0:v:0','-an','-filter_threads',a.threads,'-vf',"blackdetect=d=0.08:pix_th=0.1,freezedetect=n=-50dB:d=1.2,select='"+select+"',scale=216:384",'-fps_mode','vfr','-q:v','2',qc/'frame-%03d.jpg','-map','0:a:0','-vn','-af','loudnorm=I=-14:TP=-1.5:LRA=9:print_format=json','-f','null','-'])
 run([FF,'-v','error','-xerror','-threads',a.threads,'-i',silent,'-f','null','-'])
 review={n:qc/('frame-%03d.jpg'%(i+1)) for i,n in enumerate(frames)}
 sheet=Image.new('RGB',(1080,((len(times)+4)//5)*414),'#171916');draw=ImageDraw.Draw(sheet);font=font_path(18)
 for i,t in enumerate(times):
  p=review[round(t*30)];x=i%5*216;y=i//5*414;sheet.paste(Image.open(p),(x,y));draw.text((x+7,y+390),'%.1fs'%t,font=font,fill='white')
 sheet.save(qc/'关键帧.jpg',quality=94)
 cut_sheet=Image.new('RGB',(1080,max(1,(len(cuts)+5)//6)*348),'#171916');draw=ImageDraw.Draw(cut_sheet)
 if not cuts:draw.text((10,10),'Single shot: no cut boundaries',font=font,fill='white')
 for i,t in enumerate(cuts):
  x=i%6*180;y=i//6*348;cut_sheet.paste(Image.open(review[round(t*30)]).resize((180,320)),(x,y));draw.text((x+4,y+324),'%.2fs'%t,font=font,fill='white')
 cut_sheet.save(qc/'切点复查.jpg',quality=93);shutil.copy2(review[min(90,total_frames-1)],O/'封面.jpg')
 mark('decode_qc_review')
 match=re.search(r'\{\s*"input_i".*?\}',scan.stderr,re.S)
 report={'file':str(final),'duration':duration,'resolution':[1080,1920],'fps':30,'source_audio':'all discarded; every original/proxy/render uses -an; timeline videos muted volume=0','captions':'none, no subtitle stream, no text overlay','voice':plan['voice'],'speech_post_stretch':False,'voice_sections':voice_events,'music_source':plan['music_source'],'full_decode':'passed for final and silent','black_freeze_events':[l for l in scan.stderr.splitlines() if 'black_start' in l or 'freeze_' in l],'loudness':json.loads(match.group()) if match else None,'originals_preserved':True,'preview_difference':'OpenFilm uses full-source 720x1280 SDR silent proxies and separate audio tracks; export is 1080x1920 from originals with ducking and mastering.','voice_quality_limit':'Synthetic voice; naturalness is subjective and not proven by successful rendering or ASR.'}
 report['preview_difference']='Existing full-source SDR proxies reused when available; otherwise original source (HEVC/HDR browser support varies). Use --preview full for compatible full-source proxies. Export has mastered ducking audio.'
 report['encoder']=a.encoder;report['preview_mode']=a.preview;report['timings_s']=timings;report['elapsed_s']=round(time.perf_counter()-started,3)
 report['original_preview_fallback']=[s['source'] for s in unique.values() if not (proxies/(s['id']+'.mp4')).exists()]
 (O/'验收记录.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8');print('DELIVERED',final,duration,report['elapsed_s'],flush=True)
if __name__=='__main__':main()
