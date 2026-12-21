"""Source-domain pause protection and sample-exact full-phrase mapping."""
import copy
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import wave

import numpy as np

from pipeline.audio_edit import edit_samples, map_interval, map_phrases, map_time
from pipeline.io import read_json, sha256, write_json
from pipeline.tts import completed_job


class PauseTests(unittest.TestCase):
    def setUp(self):
        self.data = np.zeros(24000, dtype="<i2")
        self.data[:2000] = np.arange(2000)
        self.data[-2000:] = -np.arange(2000)
        self.remove = {"quiet_window": [.2, .55], "remove": [.3, .45], "reason": "句间留白"}
        self.add = {"source_seconds": .7, "extra_seconds": .123}

    def edit(self, **kwargs):
        return edit_samples(self.data, 24000, **kwargs)

    def test_both_boundaries_and_all_preserved_pcm(self):
        audio, report = self.edit(lead=.04, duration=1.2, trims=[self.remove], insertions=[self.add])
        self.assertAlmostEqual(map_time(.7, report), .713)
        self.assertAlmostEqual(map_time(.7, report, "end"), .59)
        self.assertEqual(map_interval(.45, .7, report), (.34, .59))
        self.assertEqual(map_interval(.7, 1., report), (.713, 1.013))
        self.assertEqual(map_time(.3, report), map_time(.45, report, "end"))
        self.assertEqual(map_time(0, report), .04)
        self.assertEqual(map_time(1, report), 1.013)
        expected = np.r_[np.zeros(960, "<i2"), self.data[:7200], self.data[10800:16800],
                         np.zeros(2952, "<i2"), self.data[16800:], np.zeros(4488, "<i2")]
        np.testing.assert_array_equal(audio, expected)
        self.assertEqual(report["edited_pcm_sha256"], hashlib.sha256(audio.tobytes()).hexdigest())
        self.assertFalse(report["speech_speed_changed"])

    def test_no_zero_edit_splits_a_phrase(self):
        audio, report = self.edit(insertions=[{**self.add, "extra_seconds": 0}])
        self.assertEqual(map_interval(0, 1, report), (0, 1))
        np.testing.assert_array_equal(audio, self.data)

    def test_exactly_touching_protection_is_allowed(self):
        _, report = self.edit(protected=[[.1, .3], [.45, .7], [.7, .9]],
                              trims=[self.remove], insertions=[self.add])
        self.assertEqual(map_time(.7, report, "start")-map_time(.7, report, "end"), .123)

    def test_invalid_protection_fails_even_without_removals(self):
        for pair in ([.8, .1], [0, 1.001], [-.000001, .1], [.3, .3], [.2, .200001], [False, .5],
                     [float("nan"), .4], [0], "12", None):
            with self.subTest(pair=pair), self.assertRaises(ValueError):
                self.edit(protected=[pair])

    def test_no_quiet_edit_inside_protected_speech(self):
        for kwargs in (dict(insertions=[self.add]), dict(trims=[self.remove])):
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(ValueError, "protected"):
                self.edit(protected=[[.299, .701]], **kwargs)

    def test_crossings_rejected_even_if_both_endpoints_survive(self):
        _, report = self.edit(trims=[self.remove], insertions=[self.add])
        for start, end in ((0, .9), (.2, .45), (.3, .6), (.6, .71), (.33, .34),
                           (.7, .7), (.8, .1), (-.1, .1), (.91, 1.1)):
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                map_interval(start, end, report)
        for t in (.34, -1., 1.1, True, float("inf")):
            with self.subTest(t=t), self.assertRaises(ValueError):
                map_time(t, report)
        with self.assertRaises(ValueError):
            map_time(.7, report, "centre")

    def test_complete_nested_phrases_preserve_uncertainty_and_input(self):
        _, report = self.edit(lead=.1, insertions=[self.add])
        phrases = [{"text": "今天", "start": 0, "end": .7},
                   {"text": "慢下来", "start": .7, "end": .99, "verification": "estimated"},
                   {"text": "下来", "start": .8, "end": .99}]
        original = copy.deepcopy(phrases)
        out = map_phrases(phrases, report)
        self.assertEqual((out[0]["end"], out[1]["start"], out[2]["end"]), (.8, .923, 1.213))
        self.assertEqual(out[1]["verification"], "estimated")
        self.assertEqual(phrases, original)
        for bad in ([], list(reversed(phrases)), [{"text": " ", "start": .4, "end": .6}],
                    [{"text": "错误", "start": .1, "end": .9}]):
            with self.assertRaises(ValueError):
                map_phrases(bad, report)

    def test_tampered_maps_do_not_time_stretch_phrases(self):
        _, report = self.edit(insertions=[self.add])
        for key in ("source", "output"):
            broken = copy.deepcopy(report)
            broken["segments"][1][key][0] += 1
            with self.assertRaises(ValueError):
                map_interval(.8, .9, broken)

    def test_edit_ledger_must_explain_each_gap_in_the_time_map(self):
        _, report = self.edit(trims=[self.remove], insertions=[self.add])
        for key in ('inserted', 'removed'):
            broken = copy.deepcopy(report)
            broken[key].clear()
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'ledger'):
                map_phrases([{'text':'气口后','start':.75,'end':.85}], broken)
        report['removed'][0]['removed_samples'] += 1
        with self.assertRaisesRegex(ValueError, 'count'):
            map_time(.8, report)

    def test_audible_edits_truncation_invalid_join_and_overlap(self):
        for kwargs in (dict(duration=.99), dict(trims=[{**self.remove, "reason": None}]),
                       dict(lead=True), dict(peak_dbfs=-20), dict(quiet_dbfs=-20),
                       dict(insertions=[{**self.add, "source_seconds": .07}]),
                       dict(insertions=[{**self.add, "extra_seconds": -.000001}]),
                       dict(trims=[self.remove], insertions=[{**self.add, "source_seconds": .4}])):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.edit(**kwargs)
        self.data[16800] = 1024  # A single spike can hide inside a quiet RMS window.
        with self.assertRaises(ValueError):
            self.edit(insertions=[self.add])
        self.data[9000] = -32768
        with self.assertRaises(ValueError):
            self.edit(trims=[self.remove])

    def test_portable_edit_cli_preserves_existing_output_and_maps_phrases(self):
        tool = Path(__file__).resolve().parents[1]/"skills/bedding-video-style/scripts/audio_edit.py"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src, dest, spec = root/"原音.wav", root/"候选.wav", root/"edits.json"
            with wave.open(str(src), "wb") as f:
                f.setparams((1, 2, 24000, 0, "NONE", "NONE"))
                f.writeframes(self.data.tobytes())
            data = {"source_sha256": sha256(src), "edits": {"insertions": [self.add]},
                    "source_phrases": [{"text": "轻收", "start": .7, "end": .9}]}
            def invoke():
                write_json(spec, data)
                return subprocess.run([sys.executable, tool, src, spec, dest], cwd=tmp, capture_output=True)
            self.assertEqual(invoke().returncode, 0)
            report = read_json(dest.with_suffix(".map.json"))
            self.assertEqual(report["phrases"][0]["start"], .823)
            self.assertEqual(report["output_sha256"], sha256(dest))
            self.assertNotEqual(invoke().returncode, 0)
            dest = root/"new.wav"
            data["source_phrases"][0]["start"] = .65
            self.assertNotEqual(invoke().returncode, 0)
            self.assertFalse(dest.exists())
            data["source_sha256"] = "old"
            self.assertNotEqual(invoke().returncode, 0)


class VoiceSourceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.audio = self.root/"audio.wav"
        self.pcm = np.arange(24000, dtype="<i2").tobytes()
        with wave.open(str(self.audio), "wb") as f:
            f.setparams((1, 2, 24000, 0, "NONE", "NONE"))
            f.writeframes(self.pcm)
        (self.root/"audio.pcm").write_bytes(self.pcm)
        self.job = {"status": "completed", "speaker": "a", "audio_bytes": len(self.pcm), "audio_seconds": 1,
                    "audio_sha256": hashlib.sha256(self.pcm).hexdigest()}
        self.request = {"text": "已批准", "req_params": {"speaker": "a", "audio_params": {"sample_rate": 24000}}}
        write_json(self.root/"request.json", self.request)
        write_json(self.root/"job.json", self.job)

    def test_job_requires_bound_pcm_and_terminal_status(self):
        self.assertEqual(completed_job(self.root, text="已批准"), self.audio)
        for change in ({"audio_bytes": 1}, {"audio_seconds": 1.01}, {"audio_sha256": ""},
                       {"status": "started"}, {"speaker": "other"}):
            write_json(self.root/"job.json", {**self.job, **change})
            with self.subTest(change=change), self.assertRaises(ValueError):
                completed_job(self.root)

    def test_same_length_mutation_or_wrong_raw_pcm(self):
        (self.root/"audio.pcm").write_bytes(self.pcm[::-1])
        with self.assertRaises(ValueError):
            completed_job(self.root)
        (self.root/"audio.pcm").write_bytes(self.pcm)
        self.audio.write_bytes(self.audio.read_bytes()[:-2]+b"\x00\x00")
        with self.assertRaises(ValueError):
            completed_job(self.root)

    def test_request_text_and_sample_rate_must_match(self):
        with self.assertRaises(ValueError):
            completed_job(self.root, text="换稿")
        self.request["req_params"]["audio_params"]["sample_rate"] = 48000
        write_json(self.root/"request.json", self.request)
        with self.assertRaises(ValueError):
            completed_job(self.root, text="已批准")
        (self.root/"request.json").unlink()
        with self.assertRaises(ValueError):
            completed_job(self.root, text="已批准")

    def test_header_truncation(self):
        self.audio.write_bytes(self.audio.read_bytes()[:-4])
        with self.assertRaises(ValueError):
            completed_job(self.root)
