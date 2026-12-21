"""Submit one evidence-bound review through the configured Ark CLI identity."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import uuid

from .config import executable
from .io import sha256
from .ledger import record_workspace_call
from .media import run
from .performance import Timings


def submit(project, stage, routing_file):
    timing=Timings(Path(project)/'performance','review-'+stage)
    try:
        result=_submit(project,stage,routing_file,timing)
        result['performance_file']=timing.finish(status=result['status'])
        return result
    except BaseException:
        timing.finish(status='failed_or_result_unknown')
        raise


def _submit(project, stage, routing_file, timing):
    from tools.doubao_review_standards import standard_prompt, arkcli_command
    project=Path(project).resolve()
    routing=json.loads(Path(routing_file).read_text(encoding='utf-8'))
    skill='arkcli-chat' if stage=='pre' else 'arkcli-understand'
    env={**os.environ,'ARKCLI_NO_UPDATE_NOTIFIER':'1','ARKCLI_CALLER_TYPE':'ai_agent',
         'ARKCLI_CALLER_NAME':'codex','ARKCLI_SKILL_NAME':skill}
    with timing.stage('authentication'):
        auth=subprocess.run([*arkcli_command(),'auth','status'],env=env,capture_output=True)
    if auth.returncode:raise RuntimeError('Ark CLI status failed; no review submitted')
    status=json.loads(auth.stdout)
    if not status.get('logged_in'):raise RuntimeError('Ark CLI is not logged in; no review submitted')
    plan=json.loads((project/'plan.json').read_text(encoding='utf-8'))
    out=project/'豆包审查'/(stage+'_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'_'+uuid.uuid4().hex[:6])
    out.mkdir(parents=True)
    prompt=standard_prompt(project,out)
    stage_text = ('本次仅做前审。附件是拟用选段采样和混音，尚未输出成片。' if stage == 'pre'
                  else '本次是实际成片后审。附件为最终 MP4 及从它提取的独立混音 WAV。先报告文件实际可读性，不能从下方文案反推已听到声音。')
    prompt = stage_text + '\n' + prompt
    prompt+='\n本版为用户指定或已批准文案，只审查已提交内容，不自拟改稿。以当前计划及附件为准，不沿用旧版结论。先逐附件说明可读范围，能读取音轨时必须转写开头完整两句作为声音证据；否则声音自然度留待验。前审只有裁切后的源图与本版混音，不能伪称完整看过成片。后审是实际MP4和从其提取的独立WAV。每项体验与事实以当前审查上下文为准，不把旧版具体表述写成本版事实。不能通过原脚本或ASR同音错字断言发音正确/错误。按六部分标准输出中文报告，明确可核实问题与待验项。\n'
    summary={k:plan.get(k) for k in ['name','duration','width','height','fps','original_text','voice_events']}
    summary['shots']=[{k:s.get(k) for k in ['id','at','end','in','source_out','speed','crop','shot_scale','camera_angle','purpose','source_motion','landing','freeze_tail_seconds','freeze_source_time']} for s in plan['shots']]
    if plan.get('rhythm'):
        summary['rhythm'] = {k: plan['rhythm'][k] for k in ('intent','contrast','selection_reason')}
        prompt += '\n区分创作意图与实际效果。定位首个抓人变化、最强的产品证据、转折与收束。指出连续重复或声音平铺的时间、可见可听的依据和最小改法。看不清或听不到请保留待验。\n'
    prompt+=json.dumps(summary,ensure_ascii=False,separators=(',',':'))
    prompt+='\n'+stage_text
    if stage=='pre':
        manifest=project/'preparation-manifest.json'
        if manifest.is_file():
            active=json.loads(manifest.read_text(encoding='utf-8'))['active_files']
            inputs=sorted(project/n for n in active if n.startswith('制作前资料/选段分组_') and n.endswith('.jpg'))
        else:
            inputs=sorted((project/'制作前资料').glob('选段分组_*.jpg'))
        inputs+=[project/'制作前资料/配音伴奏试听.wav']
        command=[*arkcli_command(),'+chat']
    else:
        video=project/(project.name+'.mp4');audio=out/'actual-final-audio.wav'
        with timing.stage('extract_review_audio'):
            run([executable('ffmpeg'),'-n','-v','error','-i',video,'-vn','-ac','1','-ar','24000',audio])
        inputs=[video,audio];command=[*arkcli_command(),'+understand','video-qa','--timeout','6m']
    (out/'审查请求.txt').write_text(prompt,encoding='utf-8')
    (out/'附件.json').write_text(json.dumps([{'file':str(p),'sha256':sha256(p)} for p in inputs],ensure_ascii=False,indent=2),encoding='utf-8')
    command+=['--model',routing['endpoint'],'--max-output-tokens','5500','--format','json']
    for file in inputs:command+=['--input','@'+str(file)]
    command.append(prompt)
    record_workspace_call('arkcli','review-start',model=routing['endpoint'],status='started',event_id=str(out)+'-start')
    with (out/'原始返回.json').open('wb') as stdout,(out/'stderr.log').open('wb') as stderr:
        with timing.stage('cloud_request'):
            result=subprocess.run(command,env=env,stdout=stdout,stderr=stderr)
    if result.returncode:
        record_workspace_call('arkcli','review',model=routing['endpoint'],status='failed_or_result_unknown',event_id=str(out)+'-result')
        return {'status':'failed_or_result_unknown','out':str(out),'exit_code':result.returncode,'retry':'no automatic retry'}
    data=json.loads((out/'原始返回.json').read_text(encoding='utf-8'))
    (out/'豆包审查原文.md').write_text(data.get('content',''),encoding='utf-8')
    record_workspace_call('arkcli','review',model=data.get('model',routing['endpoint']),status=data.get('status','unknown'),usage=data.get('usage'),event_id=str(out)+'-result')
    return {'status':data.get('status'),'out':str(out),'usage':data.get('usage')}


if __name__=='__main__':
    import argparse
    ap=argparse.ArgumentParser();ap.add_argument('project',type=Path);ap.add_argument('stage',choices=['pre','post','recheck']);ap.add_argument('--routing',type=Path,required=True)
    args=ap.parse_args()
    print(json.dumps(submit(args.project,args.stage,args.routing),ensure_ascii=False))
