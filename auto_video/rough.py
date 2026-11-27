"""Local, deterministic rough-cut pipeline. Inputs stay on this computer."""
import argparse,datetime,html,json,math,pathlib,re,subprocess,sys
from .runtime import workspace, tool
ROOT=workspace()
EXT={'.mp4','.mov','.mkv','.avi','.webm','.m4v'}
def run(args):
 p=subprocess.run([str(x) for x in args],capture_output=True,encoding='utf8',errors='replace')
 if p.returncode:raise RuntimeError(p.stderr[-4000:])
 return p
def info(ff,p):
 r=subprocess.run([str(ff),'-hide_banner','-i',str(p)],capture_output=True,encoding='utf8',errors='replace').stderr
 m=re.search(r'Duration: (\d+):(\d+):(\d+\.\d+)',r)
 if not m or 'Video:' not in r:raise ValueError('Not a readable video: '+str(p))
 return sum(float(a)*b for a,b in zip(m.groups(),[3600,60,1])), 'Audio:' in r
def stamp(t):
 ms=round(t*1000);s,ms=divmod(ms,1000);m,s=divmod(s,60);h,m=divmod(m,60)
 return '%02d:%02d:%02d,%03d'%(h,m,s,ms)
def main():
 ap=argparse.ArgumentParser(description='Drop video files into input, then run. Local rough cut, optional speech captions.')
 ap.add_argument('--input',type=pathlib.Path,default=ROOT/'input')
 ap.add_argument('--output',type=pathlib.Path,default=ROOT/'output')
 ap.add_argument('--duration',type=float,default=60)
 ap.add_argument('--width',type=int,default=1080);ap.add_argument('--height',type=int,default=1920)
 ap.add_argument('--captions',choices=['auto','off'],default='auto')
 ap.add_argument('--model',default='small');ap.add_argument('--fit',choices=['blur','crop'],default='blur')
 ap.add_argument('--source-audio',choices=['mute','keep'],default='mute',help='Discard original sound unless explicitly requested')
 a=ap.parse_args()
 if not 1<=a.duration<=90:ap.error('duration must be 1..90 seconds (normal delivery: 30..90)')
 if min(a.width,a.height)<64 or a.width%2 or a.height%2:ap.error('width/height must be positive even numbers >=64')
 files=sorted(p.resolve() for p in a.input.rglob('*') if p.suffix.lower() in EXT) if a.input.exists() else []
 if not files:print('No footage. Put videos in '+str(a.input));return 2
 ff=tool('ffmpeg')
 job=a.output.resolve()/datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f');job.mkdir(parents=True)
 work=job/'work';work.mkdir();project=job/'openfilm';project.mkdir()
 clips=[];warnings=[];candidates=[];elapsed=0
 for source in files:
  try:
   duration,audio=info(ff,source)
   audio=audio and a.source_audio=='keep'
   if duration<.5:continue
   # Detect scene boundaries, then use bounded portions of each scene.
   scan=run([ff,'-hide_banner','-i',source,'-an','-vf',"scale=160:-2,select='gt(scene,0.32)',showinfo",'-fps_mode','vfr','-f','null','-'])
   bounds=[0.0]+[float(t) for t in re.findall(r'pts_time:([\d.]+)',scan.stderr)]+[duration]
   for start,end in zip(bounds,bounds[1:]):
    if end-start<.6:continue
    # Long takes get samples across their length; real speech cuts need ASR/semantic planning.
    count=max(1,math.ceil((end-start)/4.5))
    for k in range(count):
     s=start+(end-start)*k/count;length=min(4.5,(end-start)/count,end-s)
     if length>=.6:candidates.append((source,s,length,audio))
  except Exception as e:warnings.append(str(source)+': '+str(e))
 if not candidates:raise RuntimeError('No usable footage: '+str(warnings))
 # Round-robin sources, keep chronological order within each source.
 groups=[[c for c in candidates if c[0]==p] for p in files]
 ordered=[]
 while any(groups):
  for g in groups:
   if g:ordered.append(g.pop(0))
 for source,start,length,audio in ordered:
  length=min(length,a.duration-elapsed)
  if length<.1:break
  clips.append(dict(source=str(source),start=start,duration=length,at=elapsed,audio=audio));elapsed+=length
 if elapsed<30:warnings.append('Available footage produces less than 30s; footage was not looped.')
 w,h=a.width,a.height
 for i,c in enumerate(clips):
  print('Rendering clip %d/%d'%(i+1,len(clips)),flush=True)
  cmd=[ff,'-y','-hide_banner','-ss',c['start'],'-t',c['duration'],'-i',c['source']]
  if not c['audio']:cmd+=['-f','lavfi','-i','anullsrc=r=48000:cl=stereo']
  if a.fit=='blur':
   graph=f'[0:v]split[b][f];[b]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},boxblur=20:2[bg];[f]scale={w}:{h}:force_original_aspect_ratio=decrease[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,fps=30,format=yuv420p[v]'
  else:graph=f'[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,fps=30,format=yuv420p[v]'
  cmd+=['-filter_complex',graph,'-map','[v]','-map','0:a:0' if c['audio'] else '1:a:0','-t',c['duration'],'-c:v','libx264','-preset','fast','-crf','20','-c:a','aac','-ar','48000','-ac','2',work/('%04d.mp4'%i)]
  run(cmd)
 listing=work/'concat.txt';listing.write_text('\n'.join("file '%04d.mp4'"%i for i in range(len(clips))),encoding='utf8')
 rough=job/'rough.mp4';run([ff,'-y','-f','concat','-safe','0','-i',listing,'-c','copy','-movflags','+faststart',rough])
 subtitle_status='disabled';srt=job/'captions.srt'
 if a.captions=='auto' and any(c['audio'] for c in clips):
  try:
   from faster_whisper import WhisperModel
   print('Transcribing locally; first use may download model '+a.model,flush=True)
   model=WhisperModel(a.model,device='cpu',compute_type='int8',download_root=str(ROOT/'models'))
   segments,_=model.transcribe(str(rough),vad_filter=True,beam_size=3)
   lines=[]
   for seg in segments:
    if seg.text.strip():lines.append(f'{len(lines)+1}\n{stamp(seg.start)} --> {stamp(seg.end)}\n{seg.text.strip()}\n')
   if lines:srt.write_text('\n'.join(lines),encoding='utf8');subtitle_status='generated'
   else:subtitle_status='no speech detected'
  except Exception as e:subtitle_status='failed';warnings.append('ASR failed: '+str(e))
 final=job/'final.mp4';vf=[]
 if srt.exists():
  # Use local cwd to avoid Windows drive-colon escaping in libass filter arguments.
  vf=['-vf',"subtitles=captions.srt:force_style='FontName=Microsoft YaHei,FontSize=19,Outline=2,MarginV=40'"]
 cmd=[ff,'-y','-i',rough]+vf+['-af','loudnorm=I=-14:TP=-1.5:LRA=11','-c:v','libx264','-preset','fast','-crf','20','-pix_fmt','yuv420p','-c:a','aac','-movflags','+faststart',final]
 p=subprocess.run([str(x) for x in cmd],cwd=job,capture_output=True,encoding='utf8',errors='replace')
 if p.returncode:raise RuntimeError(p.stderr[-4000:])
 # Link original sources through relative paths. OpenFilm retains non-destructive trim points.
 tags=[]
 import shutil,hashlib
 media=project/'assets'/'footage';media.mkdir(parents=True,exist_ok=True)
 refs={}
 for i,c in enumerate(clips):
  import os
  if c['source'] not in refs:
   src=pathlib.Path(c['source']);dest=media/(hashlib.sha256(str(src).encode()).hexdigest()[:10]+src.suffix)
   shutil.copy2(src,dest);refs[c['source']]=os.path.relpath(dest,project).replace('\\','/')
  ref=refs[c['source']]
  tags.append('<video id="clip%d" src="%s#t=%.3f,%.3f" at="%.3f" style="width: %dpx; height: %dpx; object-fit: %s"></video>'%(i,html.escape(ref,quote=True),c['start'],c['start']+c['duration'],c['at'],w,h,'cover' if a.fit=='crop' else 'contain'))
  if a.source_audio=='mute':tags[-1]=tags[-1].replace('<video ','<video muted volume="0" ',1)
 (project/'film.html').write_text('<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=%d, height=%d"></head><body><section>%s</section></body></html>'%(w,h,'\n'.join(tags)),encoding='utf8')
 report={'output':str(final),'duration':elapsed,'resolution':[w,h],'captions':subtitle_status,'clips':clips,'warnings':warnings,'method':'Scene detection and chronological sampling; no semantic story ranking. OpenFilm timeline uses originals; blurred background and burned captions belong to final MP4 only.'}
 (job/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(report,ensure_ascii=False,indent=2));return 0
if __name__=='__main__':sys.exit(main())
