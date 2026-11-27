"""Create source inventory and contact sheets without reading discarded source audio."""
import pathlib,json,subprocess,concurrent.futures,argparse
from PIL import Image,ImageDraw,ImageFont
import hashlib
from .runtime import tool, workspace, font_path
ROOT=pathlib.Path(__file__).resolve().parent
def main():
 ap=argparse.ArgumentParser();ap.add_argument('source',type=pathlib.Path);ap.add_argument('output',type=pathlib.Path);ap.add_argument('--workspace',type=pathlib.Path,default=workspace());a=ap.parse_args()
 ff=tool('ffmpeg');fp=tool('ffprobe');out=a.output.resolve()/'analysis';out.mkdir(parents=True,exist_ok=True)
 files=sorted(p for p in a.source.rglob('*') if p.suffix.lower() in {'.mov','.mp4','.mkv','.webm','.avi'})
 def inspect(pair):
  index,p=pair;data=json.loads(subprocess.check_output([str(fp),'-v','error','-show_streams','-show_format','-of','json',str(p)]));v=next(s for s in data['streams'] if s['codec_type']=='video');dur=float(data['format']['duration']);id=hashlib.sha256(str(p.resolve()).encode()).hexdigest()[:12]
  item={'id':id,'source':str(p.resolve()),'duration':dur,'width':v['width'],'height':v['height'],'fps':v['r_frame_rate'],'audio_present_but_discarded':any(s['codec_type']=='audio' for s in data['streams']),'transfer':v.get('color_transfer'),'primaries':v.get('color_primaries'),'rotation':[s.get('rotation') for s in v.get('side_data_list',[]) if 'rotation' in s]}
  hdr=v.get('color_transfer') in ('arib-std-b67','smpte2084');item['hdr']=hdr
  tone='zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,' if hdr else ''
  for k,ratio in enumerate([.18,.5,.82]):
   target=out/(id+'-'+str(k)+'.jpg')
   if not target.exists():subprocess.run([str(ff),'-y','-loglevel','error','-threads','1','-ss',str(dur*ratio),'-i',str(p),'-frames:v','1','-an','-filter_threads','1','-vf',tone+'scale=180:320:force_original_aspect_ratio=decrease,pad=180:320:(ow-iw)/2:(oh-ih)/2',str(target)],check=True)
  print(id,round(dur,2),'HDR' if hdr else 'SDR',flush=True);return item
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:items=list(pool.map(inspect,enumerate(files)))
 (out/'inventory.json').write_text(json.dumps(items,ensure_ascii=False,indent=2),encoding='utf8')
 font=font_path(17)
 for page in range((len(items)+23)//24):
  sheet=Image.new('RGB',(1080,1392),'#171916');d=ImageDraw.Draw(sheet)
  for n,item in enumerate(items[page*24:(page+1)*24]):
   x=n%6*180;y=n//6*348;sheet.paste(Image.open(out/(item['id']+'-1.jpg')),(x,y));d.text((x+6,y+325),item['id']+' '+str(round(item['duration'],1))+'s',font=font,fill='white')
  sheet.save(out/('contact-%d.jpg'%(page+1)),quality=94)
 print('INVENTORY_READY',len(items),round(sum(i['duration'] for i in items),2),out,flush=True)
if __name__=='__main__':main()
