"""Behavioural regression checks: stale cache, protected edits and real media."""
from pathlib import Path
import os
import tempfile
import unittest

from pipeline.cache import LocalCache
from pipeline.io import read_json, write_json
from pipeline.performance import Timings


class CacheTests(unittest.TestCase):
    def test_reuse_across_paths_and_rebuild_after_input_or_cached_output_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);cache=LocalCache(root/'cache');source=root/'input'
            source.write_bytes(b'one');dest=root/'output';calls=[]
            def build(folder):
                calls.append(1);(folder/'frame').write_bytes(source.read_bytes())
                return {'value':source.read_text()}
            cache.run('frames',[source],{'crop':1},{'frame':dest},build)
            twin=root/'twin';twin.write_bytes(source.read_bytes())
            cache.run('frames',[twin],{'crop':1},{'frame':dest},build)
            self.assertEqual(len(calls),1)
            manifest=next((root/'cache/frames').rglob('manifest.json'))
            entry=read_json(manifest)
            (manifest.parent/entry['generation']/'frame').write_bytes(b'corrupt')
            cache.run('frames',[source],{'crop':1},{'frame':dest},build)
            self.assertEqual(dest.read_bytes(),b'one');self.assertEqual(len(calls),2)
            source.write_bytes(b'two')
            same_time=source.stat().st_mtime_ns
            cache.run('frames',[source],{'crop':1},{'frame':dest},build)
            self.assertEqual(dest.read_bytes(),b'two');self.assertEqual(len(calls),3)
            source.write_bytes(b'six');os.utime(source,ns=(same_time,same_time))
            cache.run('frames',[source],{'crop':1},{'frame':dest},build)
            self.assertEqual(dest.read_bytes(),b'six');self.assertEqual(len(calls),4)
            cache.run('frames',[source],{'crop':2},{'frame':dest},build)
            self.assertEqual(len(calls),5)

    def test_failed_build_not_admitted_and_failure_timing_saved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);cache=LocalCache(root/'cache');source=root/'input';source.write_text('x')
            timer=Timings(root/'performance','test')
            with self.assertRaises(RuntimeError):
                with timer.stage('failing'):
                    def fail(_):raise RuntimeError('interrupted')
                    cache.run('frames',[source],{}, {'frame':root/'out'}, fail)
            timer.finish('failed')
            self.assertFalse(list((root/'cache/frames').rglob('manifest.json')))
            record=read_json(timer.path)
            self.assertEqual(record['stages'][0]['status'],'failed')
            self.assertGreaterEqual(record['stages'][0]['seconds'],0)


class OptimizationMediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pipeline.config import executable
        try:cls.ff=executable('ffmpeg');executable('ffprobe')
        except FileNotFoundError as exc:raise unittest.SkipTest(str(exc))

    def fixture(self, root):
        from pipeline.config import font_path
        from pipeline.media import run
        video=root/'source.mp4';audio=root/'voice.wav';lut=root/'grade.cube'
        run([self.ff,'-v','error','-f','lavfi','-i','testsrc2=size=96x160:rate=30',
             '-t',2,'-c:v','libx264',video])
        run([self.ff,'-v','error','-f','lavfi','-i','sine=frequency=330:sample_rate=24000',
             '-t',2,'-ac','1','-c:a','pcm_s16le',audio])
        lut.write_text('fixture version one')
        from pipeline.io import fingerprint
        fp=fingerprint(video)
        tag=root/'tag.json'
        write_json(tag,{'id':'test','source':str(video),'color':{'source_fingerprint':[fp['source_size'],fp['source_mtime_ns']],
                   'master':str(video),'lut':str(lut)}})
        config={'project':str(root/'project'),'width':96,'height':160,'fps':30,'text':'测试',
                'voice_raw':str(audio),'voice_trim_head':0,'pause_edits':[],
                'voice_sentences':[{'start':0,'end':2,'text':'测试'}], 'speaker':'test',
                'music':{'source':str(audio),'in':0},'evidence_font':str(font_path()),
                'shots':[{'tag':str(tag),'frames':60,'in':0,'speed':1,'crop':{'zoom':1,'x':.5,'y':.5},
                          'shot_scale':'fixture','previous_render_count':0}]}
        write_json(root/'config.json',config)
        return config

    def test_batch_extraction_matches_requested_frame_and_rejects_outside(self):
        from pipeline.media import extract_frames,extract_frame
        from PIL import Image, ImageChops
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.fixture(root)
            times=[0,.4,1.2];outputs=[root/f'batch-{i}.png' for i in range(3)]
            actual=extract_frames(root/'source.mp4',times,outputs)
            for i,t in enumerate(times):
                single=root/f'single-{i}.png';extract_frame(root/'source.mp4',t,single)
                with Image.open(single) as a,Image.open(outputs[i]) as b:
                    self.assertIsNone(ImageChops.difference(a,b).getbbox())
                self.assertAlmostEqual(actual[i]['decoded_seconds'],t,places=4)
            with self.assertRaises(ValueError):
                extract_frames(root/'source.mp4',[9],[root/'outside.png'])

    def test_prepare_warm_skip_and_user_edit_protection(self):
        from pipeline.preparation import prepare
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.fixture(root)
            first=prepare(root/'config.json',root/'cache')
            second=prepare(root/'config.json',root/'cache')
            self.assertEqual(first['cache_status'],'rebuilt')
            self.assertEqual(second['cache_status'],'complete_hit')
            plan=root/'project/plan.json'
            self.assertEqual(read_json(plan)['name'],'project')
            original=plan.read_bytes();plan.write_bytes(original+b' ')
            with self.assertRaisesRegex(ValueError,'User edits'):
                prepare(root/'config.json',root/'cache')
            self.assertEqual(plan.read_bytes(),original+b' ')
            plan.write_bytes(original)
            (root/'grade.cube').write_text('fixture version two')
            self.assertEqual(prepare(root/'config.json',root/'cache')['cache_status'],'rebuilt')

    def test_audio_revision_keeps_video_and_resets_reviews(self):
        from pipeline.preparation import prepare
        from pipeline.revision import revise_audio
        from pipeline.cache import copy_atomic
        from pipeline.timeline import render_html
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.fixture(root);prepare(root/'config.json',root/'cache')
            copy_atomic(root/'source.mp4',root/'project/renamed-by-user.mp4')
            old_plan=read_json(root/'project/plan.json')
            old_plan['editorial_contract']={'path':'old-contract.json','sha256':'old-audio-bound'}
            write_json(root/'project/plan.json',old_plan)
            before=(root/'project/film.html').read_bytes()
            result=revise_audio(root/'project',root/'voice.wav',root/'revision')
            self.assertTrue(result['video_bitstream_identical'])
            self.assertEqual(result['release_status'],'not_approved')
            new=read_json(root/'revision/plan.json')
            self.assertEqual(new['voice_events'],[])
            self.assertNotIn('editorial_contract',new)
            self.assertEqual(new['previous_editorial_contract'],old_plan['editorial_contract'])
            self.assertEqual(len(new['audio_tracks']),1)
            self.assertEqual((root/'revision/film.html').read_text(encoding='utf8'),render_html(new,root/'revision'))
            self.assertEqual((root/'project/film.html').read_bytes(),before)
            with self.assertRaises(FileExistsError):
                revise_audio(root/'project',root/'voice.wav',root/'revision')

    def test_approved_audio_is_preserved_and_changed_bytes_rejected(self):
        from pipeline.preparation import prepare
        from pipeline.io import sha256
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);config=self.fixture(root)
            config['approved_audio']={'source':str(root/'voice.wav'),'sha256':sha256(root/'voice.wav')}
            write_json(root/'config.json',config)
            prepare(root/'config.json',root/'cache')
            plan=read_json(root/'project/plan.json')
            self.assertEqual((root/'project/assets/已确认混音.wav').read_bytes(),(root/'voice.wav').read_bytes())
            self.assertEqual([x['volume'] for x in plan['audio_tracks']],[1,0,0])
            config['project']=str(root/'other-project')
            config['approved_audio']['sha256']='0'*64
            write_json(root/'bad-config.json',config)
            with self.assertRaisesRegex(ValueError,'Approved audio hash changed'):
                prepare(root/'bad-config.json',root/'cache')

    def test_intentional_terminal_hold_preserves_source_bounds(self):
        from pipeline.preparation import prepare
        from pipeline.timeline import validate_plan
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);config=self.fixture(root)
            config['shots'][0].update(frames=90,freeze_tail_seconds=1)
            write_json(root/'config.json',config)
            prepare(root/'config.json',root/'cache')
            plan=read_json(root/'project/plan.json');shot=plan['shots'][0]
            self.assertEqual(shot['source_out'],2)
            self.assertAlmostEqual(shot['freeze_source_time'],2-1/30)
            self.assertTrue((root/'project/assets'/shot['freeze_asset']).is_file())
            html=(root/'project/film.html').read_text(encoding='utf8')
            self.assertIn('at="2.000000000"',html)
            self.assertIn('#t=0,1.000000000',html)
            validate_plan(plan,root/'project')

    def test_gain_envelope_rejects_out_of_order_or_nonfinite_points(self):
        from pipeline.preparation import volume_envelope
        for points in [[(0,0),(0,1)],[(1,0)],[(0,float('nan'))]]:
            with self.assertRaises(ValueError):volume_envelope(points)


if __name__=='__main__':unittest.main()
