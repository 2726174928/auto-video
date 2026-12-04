import unittest
import tempfile
import os
from unittest.mock import patch
from pathlib import Path
from PIL import Image, ImageFont
from pipeline.io import write_json,sha256
from pipeline.editorial import evaluate,inspect_contract,boundary_evidence


class EditorialTests(unittest.TestCase):
    def setUp(self):
        self.plan={'duration':4,'shots':[{'id':'light','at':0,'end':.75},{'id':'wide','at':.75,'end':4}]}
        self.contract={'claims':[{'id':'texture','text':'texture','start':0,'end':2,
             'supporting_sources':['light'],'min_continuous_seconds':1.5,'cover_full_phrase':True}],
             'cuts':[{'from':'light','to':'wide','intent':'continuous','match_fields':['pillow'],
              'outgoing':{'pillow':'vertical'},'incoming':{'pillow':'horizontal'},'reason':'same action'}]}

    def test_short_keyword_flash_does_not_pass_full_phrase(self):
        r=evaluate(self.plan,self.contract)
        self.assertTrue(r['errors']);self.assertEqual(r['claims'][0]['continuous_seconds'],.75)

    def test_moving_frames_do_not_prove_state_continuity(self):
        r=evaluate(self.plan,self.contract)
        self.assertIn('physical state',r['risks'][0]['detail'])

    def test_merged_support_coverage_and_matching_state(self):
        self.contract['claims'][0]['supporting_sources'].append('wide')
        self.contract['cuts'][0]['incoming']['pillow']='vertical'
        r=evaluate(self.plan,self.contract)
        self.assertFalse(r['errors']);self.assertFalse(r['risks']);self.assertEqual(r['claims'][0]['covered_seconds'],2)

    def test_unrelated_sources_cannot_count_toward_duration(self):
        self.contract['claims'][0]['supporting_sources']=['missing']
        self.assertEqual(evaluate(self.plan,self.contract)['claims'][0]['covered_seconds'],0)

    def test_changed_timeline_needs_new_boundary_records(self):
        self.plan['shots'][1]['id']='new'
        r=evaluate(self.plan,self.contract)
        self.assertIn('Cut records do not match this timeline',r['errors'])
        self.assertTrue(any(x['detail']=='Missing boundary-state review' for x in r['risks']))

    def test_invalid_claim_interval_rejected(self):
        self.contract['claims'][0]['end']=float('nan')
        with self.assertRaises(ValueError):evaluate(self.plan,self.contract)

    def test_previous_audio_contract_requires_realignment(self):
        plan={'previous_editorial_contract':{'path':'old.json','sha256':'old'}}
        report=inspect_contract(Path('.'),plan,'new-video')
        self.assertEqual(report['risks'][0]['id'],'editorial-realignment')

    def test_visual_review_is_invalidated_by_evidence_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);contract={'claims':[], 'cuts':[{'from':'a','to':'b','intent':'montage','reason':'new angle'}]}
            write_json(root/'contract.json',contract)
            plan={'duration':2,'shots':[{'id':'a','at':0,'end':1},{'id':'b','at':1,'end':2}],
                  'editorial_contract':{'path':'contract.json','sha256':sha256(root/'contract.json')}}
            write_json(root/'plan.json',plan);(root/'cut.jpg').write_bytes(b'frames')
            write_json(root/'剪辑复核.json',{'video_sha256':'v','plan_sha256':sha256(root/'plan.json'),
                'contract_sha256':sha256(root/'contract.json'),'items':{'cut-a-b':{'status':'reviewed',
                'reviewer':'agent','observation':'changed angle','evidence':[{'path':'cut.jpg','sha256':sha256(root/'cut.jpg')}]}}})
            self.assertFalse(inspect_contract(root,plan,'v')['risks'])
            (root/'cut.jpg').write_bytes(b'other frames')
            self.assertTrue(inspect_contract(root,plan,'v')['risks'])
            self.assertTrue(inspect_contract(root,plan,'new-video')['risks'])

    def test_boundary_evidence_accepts_relative_project_and_video(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
            root=Path(temp)
            write_json(root/'plan.json',{'fps':30,'evidence_font':'unused',
                'shots':[{'id':'a','at':0,'end':1},{'id':'b','at':1,'end':2}]})
            (root/'video.mp4').write_bytes(b'video')
            def frames(video,times,paths,width):
                self.assertTrue(video.is_absolute())
                for path in paths:Image.new('RGB',(270,480)).save(path)
                return [{'requested_seconds':t,'decoded_seconds':t} for t in times]
            relative=Path(os.path.relpath(root,Path.cwd()))
            with patch('pipeline.editorial.extract_frames',side_effect=frames), patch(
                    'pipeline.editorial.ImageFont.truetype',return_value=ImageFont.load_default()):
                result=boundary_evidence(relative,relative/'video.mp4')
            self.assertEqual(result['cuts'][0]['sheet'],'切点证据/cut-a-b.jpg')
            self.assertEqual(len(result['cuts'][0]['frames']),6)


if __name__=='__main__':unittest.main()
