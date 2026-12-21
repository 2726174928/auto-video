"""Audio-only technical revisions: keep video packets and invalidate review gates."""
from pathlib import Path

from .cache import copy_atomic
from .config import executable
from .io import read_json, sha256, write_json
from .media import mux, run
from .performance import Timings
from .timeline import render_html, safe_media_path, write_timeline
from .verify import decode


def video_digest(path):
    result = run([executable('ffmpeg'), '-v', 'error', '-i', path, '-map', '0:v:0',
                  '-c:v', 'copy', '-f', 'hash', '-hash', 'sha256', '-'])
    return result.stdout.decode('ascii').strip()


def revise_audio(source_project, audio, destination, master_video=None):
    source_project, audio, destination = (Path(p).resolve() for p in (source_project, audio, destination))
    if destination.exists():
        raise FileExistsError('Use a new revision directory: '+str(destination))
    plan = read_json(source_project/'plan.json')
    master = Path(master_video).resolve() if master_video else source_project/(source_project.name+'.mp4')
    if not master_video and not master.is_file():
        candidates=list(source_project.glob('*.mp4'))
        if len(candidates)!=1:
            raise ValueError('Select the source MP4 with --master; project has no unique rendered video')
        master=candidates[0]
    if not master.is_file() or not audio.is_file():
        raise FileNotFoundError('The rendered source and complete mixed audio must exist')
    if (source_project/'film.html').read_text(encoding='utf8') != render_html(plan,source_project):
        raise ValueError('Source timeline has untracked edits; reconcile plan before audio revision')
    check_path = source_project/'交付检查.json'
    if check_path.is_file() and read_json(check_path).get('sha256') != sha256(master):
        raise ValueError('Source MP4 differs from its recorded delivery hash')
    # Validate all source asset paths before creating the destination.
    for shot in plan['shots']:
        if not safe_media_path(source_project,'assets/'+shot['asset']).is_file():
            raise FileNotFoundError(shot['asset'])
    destination.mkdir(parents=True)
    timing = Timings(destination/'performance','audio-revision')
    try:
        with timing.stage('copy_project_assets'):
            for shot in plan['shots']:
                name='assets/'+shot['asset']
                copy_atomic(safe_media_path(source_project,name),safe_media_path(destination,name))
                if shot.get('freeze_asset'):
                    still='assets/'+shot['freeze_asset']
                    copy_atomic(safe_media_path(source_project,still),safe_media_path(destination,still))
                shot['master']=str(safe_media_path(destination,name))
            copy_atomic(audio,destination/'assets/混音.wav')
            copy_atomic(audio,destination/'制作前资料/配音伴奏试听.wav')
            # Unchanged source evidence can be reused; old review decisions cannot.
            for evidence in (source_project/'制作前资料').glob('选段分组_*.jpg'):
                copy_atomic(evidence,destination/'制作前资料'/evidence.name)
            for name in ('原稿.txt','送读稿.txt','文案审核记录.json'):
                source=source_project/'制作前资料'/name
                if source.is_file():copy_atomic(source,destination/'制作前资料'/name)
            plan['name']=destination.name
            plan['audio_tracks']=[{'src':'assets/混音.wav','volume':1.0}]
            plan['g3_full_av']='待用户完整连续视听；音频已修改'
            # Voice timing is no longer known for an arbitrary replacement mix.
            plan['previous_voice_events']=plan.pop('voice_events',[])
            plan['voice_events']=[]
            for name in ('voice_processing','music','editorial_contract','approved_audio','rhythm'):
                if name in plan:plan['previous_'+name]=plan.pop(name)
            for shot in plan['shots']:
                for name in ('direction', 'voice_anchor'):
                    if name in shot:
                        shot['previous_'+name] = shot.pop(name)
            plan['audio_revision']={'source_project':str(source_project),'source_media_sha256':sha256(master),
                                    'mixed_audio_sha256':sha256(audio),'voice_timing_status':'needs_realignment'}
            write_json(destination/'plan.json',plan)
            write_timeline(destination/'plan.json')
            write_json(destination/'审查上下文.json',{
                'revision_type':'audio_only','source_video':str(master),
                'source_media_sha256':plan['audio_revision']['source_media_sha256'],
                'evidence_scope':'source shot sheets reused because video packets unchanged; not new approval',
                'voice_timing':'needs_realignment','voice_content':'must check against approved copy',
                'human_av':'pending','pre_review':'new mix pending review','post_review':'new MP4 pending review'})
        final=destination/(destination.name+'.mp4')
        with timing.stage('mux_without_video_encode'):
            mux(master,destination/'assets/混音.wav',final)
        with timing.stage('verify_video_packets'):
            before,after=video_digest(master),video_digest(final)
            if before != after:raise ValueError('Video bitstream changed during audio-only mux')
        with timing.stage('full_decode'):
            verified=decode(final)
        record={'target_media':str(final),'target_sha256':verified['sha256'],
                'status':'technical_revision_pending_review','full_decode':verified['full_decode'],
                'video_bitstream_identical':True,'video_digest':after,
                'source_media_sha256':plan['audio_revision']['source_media_sha256'],
                'pre_review':'待审：新混音/对应语音时间','post_review':'待审：本次新MP4及独立音频',
                'human_G3':'待完整连续视听','release_status':'not_approved'}
        write_json(destination/'验收记录.json',record)
        record['performance_file']=timing.finish()
        return record
    except BaseException:
        timing.finish(status='failed')
        raise
