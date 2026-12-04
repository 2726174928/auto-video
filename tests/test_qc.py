import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pipeline.io import sha256, fingerprint
from pipeline.qc import bind_speech, speech_checks, range_checks, close_risks
from pipeline.motion import score_window
import numpy as np


class QCTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.audio = self.root / 'mix.wav'
        self.audio.write_bytes(b'original audio')
        self.plan = {'fps': 30, 'shots': [{'id': 'a', 'at': 0},
                     {'id': 'b', 'at': 1, 'voice_anchor': {'phrase': '完整词组'}}]}

    def test_changed_audio_invalidates_boundaries(self):
        manifest = {'audio_sha256': sha256(self.audio), 'phrases': [
            {'text': '完整词组', 'start': 1, 'end': 2}]}
        self.assertEqual(speech_checks(self.plan, self.audio, manifest), ([], []))
        self.audio.write_bytes(b'different audio')
        self.assertTrue(speech_checks(self.plan, self.audio, manifest)[0])

    def test_estimated_mismatch_is_risk_verified_mismatch_is_error(self):
        phrase = {'text': '完整词组', 'start': 1.3, 'end': 2}
        manifest = {'audio_sha256': sha256(self.audio), 'phrases': [phrase]}
        errors, risks = speech_checks(self.plan, self.audio, manifest)
        self.assertFalse(errors); self.assertTrue(risks)
        phrase['verification'] = 'verified'
        self.assertTrue(speech_checks(self.plan, self.audio, manifest)[0])

    def test_stale_or_missing_resolution_cannot_close_risk(self):
        evidence = self.root / 'observations.md'; evidence.write_text('Checked source and output')
        risk = [{'id': 'motion-a', 'detail': 'low motion'}]
        record = {'video_sha256': 'video', 'plan_sha256': 'plan', 'items': {'motion-a': {
            'disposition': 'accepted', 'reason': 'Hand moves while torso rests', 'reviewer': 'agent',
            'evidence': [{'path': evidence.name, 'sha256': sha256(evidence)}]}}}
        self.assertEqual(close_risks(risk, record, self.root, 'video', 'plan')[0]['status'], 'closed')
        self.assertEqual(close_risks(risk, record, self.root, 'new-video', 'plan')[0]['status'], 'open')
        evidence.write_text('Changed observations')
        self.assertEqual(close_risks(risk, record, self.root, 'video', 'plan')[0]['status'], 'open')

    def test_source_span_must_cover_selection_and_match_bytes(self):
        (self.root / 'assets').mkdir(); asset = self.root / 'assets/a.mp4'; asset.write_bytes(b'v1')
        e = self.root / 'frames.jpg'; e.write_bytes(b'evidence')
        plan = {'shots': [{'id': 'a', 'asset': 'a.mp4', 'in': .5, 'source_out': 2}]}
        ranges = {'ranges': [{'id': 'a', 'asset_sha256': sha256(asset), 'start': .5, 'end': 2,
                   'scope': 'selected frames', 'reviewer': 'agent',
                   'evidence': [{'path': e.name, 'sha256': sha256(e)}]}]}
        with patch('pipeline.qc.probe', return_value={'format': {'duration': '3'}}):
            self.assertEqual(range_checks(plan, ranges, self.root), ([], []))
            plan['shots'][0]['source_out'] = 2.1
            self.assertTrue(range_checks(plan, ranges, self.root)[1])
            plan['shots'][0]['source_out'] = 4
            self.assertTrue(range_checks(plan, ranges, self.root)[0])

    def test_head_motion_does_not_hide_static_tail(self):
        frames = np.zeros((60, 4, 4), dtype=np.uint8)
        for i in range(15): frames[i] = i * 10
        frames[15:] = 140
        result = score_window(frames)
        self.assertGreater(result['first_quarter_mean_mad'], 4)
        self.assertEqual(result['last_quarter_mean_mad'], 0)
        self.assertGreaterEqual(result['longest_below_threshold_differences'], 44)

    def test_changed_original_source_blocks_delivery(self):
        (self.root / 'assets').mkdir(); asset = self.root / 'assets/a.mp4'; asset.write_bytes(b'v1')
        original = self.root / 'source.mov'; original.write_bytes(b'original')
        plan = {'shots': [{'id': 'a', 'asset': 'a.mp4', 'in': 0, 'source_out': 1,
                'source': str(original), 'source_fingerprint': fingerprint(original)}]}
        original.write_bytes(b'changed original bytes')
        with patch('pipeline.qc.probe', return_value={'format': {'duration': '3'}}):
            self.assertIn('Original source changed since preparation: a', range_checks(plan, {'ranges': []}, self.root)[0])

    def test_bad_phrase_span_cannot_be_bound(self):
        with patch('pipeline.qc.probe', return_value={'format': {'duration': '3'}}):
            with self.assertRaises(ValueError):
                bind_speech(self.audio, [{'text': 'bad', 'start': 2, 'end': 4}], self.root/'s.json', 'ASR')


if __name__ == '__main__': unittest.main()
