"""Signal-level checks do not certify human viewing."""
import unittest
import numpy as np

from pipeline.metrics import diagnostics
from pipeline.rhythm import analyse, audition_profile, internal_motion, sound_profile


class RhythmTests(unittest.TestCase):
    def setUp(self):
        self.plan = {"fps": 30, "duration": 6, "shots": [
            {"id": str(i), "at": i*1.5, "end": (i+1)*1.5, "scale": "中景",
             "direction": {"action": "抚布", "focus": "枕头", "energy": "active"}}
            for i in range(4)]}
        self.video = np.zeros((180, 160, 90), np.uint8)
        self.samples = np.full(96000, .1, dtype=np.float32)

    def test_static_cuts_and_uniform_exposure_are_not_action(self):
        for i in range(4):
            self.video[i*45:(i+1)*45] = np.arange(45)[:, None, None]+55*i
        r = analyse(self.plan, self.video, self.samples)
        self.assertTrue(all(x["motion"] == 0 for x in r["rows"]))
        self.assertEqual(r["g3_human_continuous_av"], "pending")
        self.assertEqual(len([x for x in r["risks"] if "quiet" in x["id"]]), 4)

    def test_local_movement_and_early_plateau_survive_strong_ending(self):
        # Repeat the same spatial composition with independent motion phases.
        self.video[:, :40, :40] = 45
        self.video[::2, :40, :40] = 99
        self.video[136::2, :128, :88] = 190
        motion, local = internal_motion(self.video[:45])
        self.assertGreater(local.mean(), motion.mean())
        r = analyse(self.plan, self.video, self.samples)
        ids = [x["id"] for x in r["risks"]]
        for expected in ["rhythm-scale-0-135", "rhythm-pulse-0-135", "rhythm-repeat-0-90",
                         "rhythm-uniform-0-135", "rhythm-layout-0-90"]:
            self.assertIn(expected, ids)
        self.assertNotIn("rhythm-uniform-0-180", ids)

    def test_no_invented_movement_or_missing_frame_allowance(self):
        with self.assertRaises(ValueError):
            analyse(self.plan, self.video[:-1], self.samples)
        self.plan["shots"][1]["at"] += .01
        with self.assertRaises(ValueError):
            analyse(self.plan, self.video, self.samples)
        with self.assertRaises(ValueError):
            sound_profile(self.samples[:8000], 6)

    def test_fades_cannot_disguise_uniform_music(self):
        music = self.samples.copy()
        music[:16000] *= .01
        music[-16000:] *= .03
        voice = self.samples.copy()
        for i in (1, 2, 3):
            voice[i*16000:i*16000+4800] = 0
        r = audition_profile(voice, music, 6, (1, 1))
        self.assertEqual(r["music"]["interior_p90_p10_db"], 0)
        self.assertEqual(len(r["internal_quiet"]), 3)
        self.assertTrue(any("间隔" in row[2] for row in r["review"]))
        self.assertTrue(any("遮字" in row[2] for row in r["review"]))
        with self.assertRaises(ValueError):
            audition_profile(voice*0, music, 6, (1, 1))

    def test_actual_shot_labels_do_not_merge_medium_closeups(self):
        self.plan["shots"][0].update(shot_scale="中近景")
        r = diagnostics(self.plan)
        self.assertEqual(r["medium_shot_ratio"], .75)
        self.assertIsNone(r["eye_level_ratio"])

    def test_tone_landmarks_and_music_change_are_listening_cues(self):
        t = np.arange(96000)/16000
        voice = .12*np.sin(2*np.pi*200*t)
        bed = .04*np.sin(2*np.pi*np.where(t < 3, 330, 650)*t)
        phrases = [{"text":"看花色","start":.2,"end":1.2},{"text":"靠一会儿","start":1.5,"end":3.2}]
        report = audition_profile(voice, bed, 6, (.1, .6), phrases)
        self.assertEqual(report["human_listening"], "pending")
        self.assertAlmostEqual(report["phrases"][0]["pitch_p10_p50_p90_hz"][1], 200, delta=3)
        self.assertEqual(report["phrases"][0]["gap_to_next_seconds"], .3)
        self.assertTrue(any(abs(x["at"]-3)<.1 for x in report["music"]["spectral_changes"]))
        self.assertFalse(audition_profile(voice, self.samples, 6, (.1, .6), phrases)["music"]["spectral_changes"])

    def test_event_is_checked_on_the_final_plan_and_peak_remains_a_hint(self):
        s = self.plan["shots"][1]
        s.update({"in":2,"voice_anchor":{"speech_onset":1.52}})
        s["direction"].update(event=[2.1,2.3], window=[1.6,1.8])
        row = analyse(self.plan, self.video, self.samples)["rows"][1]
        self.assertEqual(row["cut_minus_onset_ms"], -20)
        self.assertEqual(row["observed_source_event_mapped"], [1.6,1.8])
        s["direction"]["event"] = [2.1,2.5]
        with self.assertRaisesRegex(ValueError, "misses"):
            analyse(self.plan, self.video, self.samples)

    def test_extra_unaligned_tail_and_nonfinite_fades_rejected(self):
        for duration, fades in ((5.1,(0,0)), (6,(float("nan"),.1)), (6,(1,5))):
            with self.assertRaises(ValueError):
                sound_profile(self.samples, duration, fades)


if __name__ == "__main__":
    unittest.main()
