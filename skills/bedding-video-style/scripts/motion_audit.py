"""Read-only motion diagnostics. Scores are not creative or color approval."""
import argparse
import json
import math
from pathlib import Path
import subprocess
import shutil

import numpy as np

try:
    from .config import executable
    from .io import sha256, write_json
except ImportError:  # Identical standalone copy travels with the style skill.
    import hashlib
    def executable(name):
        path=shutil.which(name)
        if not path:raise FileNotFoundError(f'{name} is required on PATH')
        return path
    def sha256(path):
        digest=hashlib.sha256()
        with Path(path).open('rb') as f:
            for block in iter(lambda:f.read(1024*1024),b''):digest.update(block)
        return digest.hexdigest()
    def write_json(path,data):
        Path(path).parent.mkdir(parents=True,exist_ok=True)
        Path(path).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')


def decode_luma(path, fps=30, width=360, height=640):
    r = subprocess.run([str(executable('ffmpeg')), '-v', 'error', '-i', str(path),
        '-an', '-vf', f'fps={fps},scale={width}:{height}:flags=area,format=gray',
        '-f', 'rawvideo', '-pix_fmt', 'gray', '-'], capture_output=True, check=True)
    data=np.frombuffer(r.stdout, dtype=np.uint8)
    if not len(data) or len(data) % (width*height):
        raise ValueError('Invalid frame stream')
    return data.reshape(-1,height,width)


def frame_scores(frames):
    if len(frames)<2:
        return np.array([]),np.array([])
    delta=np.diff(frames.astype(np.float32),axis=0)
    raw=np.mean(np.abs(delta),axis=(1,2))
    # Diagnostic only: uniform exposure shifts should not masquerade as action.
    exposure=np.mean(delta,axis=(1,2))
    compensated=np.mean(np.abs(delta-exposure[:,None,None]),axis=(1,2))
    return raw,compensated


def score_window(frames, threshold=4, first_three_threshold=.25):
    raw,comp=frame_scores(frames)
    if not len(raw):
        raise ValueError('Window needs at least two frames')
    q=max(2,math.ceil(len(frames)/4))
    lead=raw[:q-1]
    # Three output frames means F0, F1, F2, hence two internal differences.
    entry=raw[:2]
    head=0
    for value in raw:
        if value>=first_three_threshold:break
        head+=1
    tail=0
    for value in raw[::-1]:
        if value>=first_three_threshold:break
        tail+=1
    quiet_head=0
    for value in raw:
        if value>=threshold:break
        quiet_head+=1
    quiet_tail=0
    for value in raw[::-1]:
        if value>=threshold:break
        quiet_tail+=1
    longest=current=0
    for value in raw:
        current=current+1 if value < threshold else 0
        longest=max(longest,current)
    middle=raw[len(raw)//4:max(len(raw)//4+1,3*len(raw)//4)]
    last=raw[max(0,3*len(raw)//4):]
    return {'frame_count':len(frames),'first_quarter_mean_mad':float(np.mean(lead)),
        'middle_half_mean_mad':float(np.mean(middle)),
        'last_quarter_mean_mad':float(np.mean(last)),
        'longest_below_threshold_differences':longest,
        'first_quarter_exposure_compensated_mad':float(np.mean(comp[:q-1])),
        'first_three_frame_max_mad':float(np.max(entry)),
        'first_three_changed':bool(np.max(entry)>=first_three_threshold),
        'first_quarter_below_4':bool(np.mean(lead)<threshold),
        'leading_low_motion_frames':head,'trailing_low_motion_frames':tail,
        'leading_below4_differences':quiet_head,'trailing_below4_differences':quiet_tail,
        'last_three_mean_mad':float(np.mean(raw[-3:])),
        'frame_mad':raw.round(5).tolist()}


def audit(video, plan, output):
    fps=30;frames=decode_luma(video,fps=fps)
    rows=[]
    for i,s in enumerate(plan['shots']):
        a=round(s['at']*fps);b=round(s['end']*fps)
        # Slice first, then difference: hard cuts never inflate a shot's score.
        row={'index':i+1,'id':s['id'],'at':s['at'],'end':s['end'],
             **score_window(frames[a:b])}
        rows.append(row)
    joins=[{'a':a['id'],'b':b['id'],
        'both_sides_low_motion':a['trailing_low_motion_frames']>=3 and b['leading_low_motion_frames']>=2,
        'both_sides_below4_candidate':a['trailing_below4_differences']>=3 and b['leading_below4_differences']>=2}
        for a,b in zip(rows,rows[1:])]
    result={'video':str(Path(video).resolve()),'sha256':sha256(video),
        'metric':'8-bit grayscale mean absolute adjacent-frame difference; 360x640 area scale, 30fps; cut differences excluded',
        'threshold':4,'threshold_scope':'project screening convention, not universal action threshold',
        'three_frame_change_threshold':.25,'rows':rows,'joins':joins,
        'review_required':[r['index'] for r in rows if r['first_quarter_below_4'] or not r['first_three_changed']
                           or r['middle_half_mean_mad']<4 or r['last_quarter_mean_mad']<4
                           or r['longest_below_threshold_differences']>=15],
        'limitations':'Exposure, camera motion, textured backgrounds and subtle intentional action need visual review; this cannot certify every cut or detect all discontinuities.'}
    write_json(output,result)
    return result


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('video',type=Path);ap.add_argument('plan',type=Path);ap.add_argument('output',type=Path)
    args=ap.parse_args();r=audit(args.video,json.loads(args.plan.read_text(encoding='utf8')),args.output)
    print(json.dumps({'review_required':r['review_required'],'rows':[{k:v for k,v in row.items() if k!='frame_mad'} for row in r['rows']],'joins':r['joins']},ensure_ascii=False))
