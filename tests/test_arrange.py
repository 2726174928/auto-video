"""Offline editing decisions, changed inputs and genuinely different footage."""
import copy
import tempfile
import unittest
from pathlib import Path

from pipeline.arrange import arrange, check_script, solve
from pipeline.direction import compile_selection
from pipeline.io import sha256, write_json, read_json


def edge(name, start, stop, **kw):
    return {"source": name, "key": name, "span": [start, stop], "in": .3,
            "usable": [.1, 8], "focus": "纹样", "scale": "近景", "angle": "低机位",
            "action": "掀起", "energy": "active", "purpose": "呈现双面",
            "entry": "提角中", "landing": "露出内面", "observation": "测试观察", **kw}


class ArrangeTests(unittest.TestCase):
    def setUp(self):
        self.spec = {"fps": 30, "duration": 6, "audio_sha256": "mix", "intent": "明暗",
                     "contrast": "从远到近", "candidates": [edge("A", 0, 1), edge("B", 1, 3)]}
        self.speech = {"audio_sha256": "mix", "phrases": [
            {"text": "铺开", "start": .2, "end": 1.6},
            {"text": "看里面", "start": 2.024, "end": 3.5},
            {"text": "慢下来", "start": 4.55, "end": 5.7}]}

    def test_silence_belongs_to_previous_shot_and_shot_can_span_phrases(self):
        shots = solve(self.spec, self.speech)["choices"][0]["shots"]
        self.assertEqual([x["frames"] for x in shots], [61, 119])
        self.assertEqual(shots[0]["at"], 0)
        self.assertEqual(shots[1]["at"], 61/30)
        self.assertAlmostEqual(shots[1]["source_out"], .3+119/30)
        self.assertEqual(shots[1]["voice_anchor"]["speech_onset"], 2.024)

    def test_same_bytes_under_two_names_preserve_only_valid_path(self):
        a, b = self.spec["candidates"]
        a["source_sha256"] = b["source_sha256"] = "same"
        self.spec["candidates"].append(edge("C", 0, 1))
        result = solve(self.spec, self.speech)
        self.assertTrue(result["blocked_transitions"])
        self.assertEqual([r["id"] for r in result["choices"][0]["shots"]], ["C", "B"])

    def test_new_focus_and_scale_outweigh_repeated_motion(self):
        self.spec["candidates"].append(edge("C", 1, 3, action="贴枕", scale="中景", focus="人物"))
        result = solve(self.spec, self.speech)
        self.assertEqual(result["choices"][0]["shots"][-1]["key"], "C")
        self.assertTrue(result["choices"][1]["review"])

    def test_pending_auditions_and_ambiguous_approval_are_not_selection_inputs(self):
        for hold in ({"audio_approved": False}, {"copy_approved": False}, {"selection_pending": True},
                     {"audio_approved": "false"}, {"selection_pending": "false"}):
            with self.subTest(hold=hold), self.assertRaisesRegex(ValueError, "Pending"):
                solve(self.spec, {**self.speech, **hold})
        self.assertTrue(solve(self.spec, {**self.speech, "audio_approved": True})["choices"])

    def test_new_floor_mode_never_lags_onset_and_carries_the_whole_phrase(self):
        self.speech["frame_mode"] = "onset_floor"
        self.spec["evidence_phrases"] = {"内面": 1}
        self.assertFalse(solve(self.spec, self.speech)["choices"])
        self.spec["candidates"][1]["supports"] = ["内面"]
        proposal = solve(self.spec, self.speech)
        self.assertEqual(proposal["evidence_windows"], {"内面": [2.024, 3.5]})
        first, second = proposal["choices"][0]["shots"]
        self.assertEqual((first["frames"], second["frames"]), (60, 120))
        self.assertEqual(second["voice_anchor"]["offset_ms"], -24)
        self.assertEqual(second["voice_anchor"]["speech_end"], 3.5)
        self.speech["frame_mode"] = "invalid"
        with self.assertRaises(ValueError):
            solve(self.spec, self.speech)

    def test_mapped_duration_and_invalid_or_ambiguous_evidence_rejected(self):
        self.speech["phrases"][0].update(source_start=.1, source_end=1.2)
        with self.assertRaisesRegex(ValueError, "pause edit"):
            solve(self.spec, self.speech)
        self.speech["phrases"][0].update(source_end=1.5)
        for index in (-1, True, 3, "0"):
            with self.subTest(index=index), self.assertRaises(ValueError):
                solve({**self.spec, "evidence_phrases":{"颜色":index}}, self.speech)
        with self.assertRaises(ValueError):
            solve({**self.spec, "evidence_phrases":{"颜色":0}, "required_evidence":{"颜色":[0,1]}}, self.speech)

    def test_partial_last_frame_needs_supported_next_shot(self):
        self.speech.update(frame_mode="onset_floor")
        self.speech["phrases"][0]["end"] = 2.01
        self.spec["evidence_phrases"] = {"整床": 0}
        self.spec["candidates"][0]["supports"] = ["整床"]
        self.assertFalse(solve(self.spec, self.speech)["choices"])
        self.spec["candidates"][1]["supports"] = ["整床"]
        self.assertTrue(solve(self.spec, self.speech)["choices"])

    def test_unsupported_long_shot_cannot_skip_product_evidence(self):
        self.spec["required_evidence"] = {"内面": [2.024, 3.5]}
        self.spec["candidates"].append(edge("long", 0, 3))
        self.assertFalse(solve(self.spec, self.speech)["choices"])
        self.spec["candidates"][1]["supports"] = ["内面"]
        choices = solve(self.spec, self.speech)["choices"]
        self.assertEqual([[s["key"] for s in c["shots"]] for c in choices], [["A","B"]])

    def test_two_masters_of_same_take_cannot_both_appear(self):
        for shot in self.spec["candidates"]:
            shot["original_sha256"] = "same-original"
        self.assertFalse(solve(self.spec, self.speech)["choices"])

    def test_window_uses_trim_and_half_frame_tolerance_only_at_cut(self):
        c = self.spec["candidates"][1]
        c.update(event=[.4, .7], window=[2.024, 2.55])
        self.assertTrue(solve(self.spec, self.speech)["choices"])
        c["event"] = [.6, 1.1]
        result = solve(self.spec, self.speech)
        self.assertFalse(result["choices"])
        self.assertEqual(result["furthest_boundary"], 1)
        self.assertEqual(result["excluded"][0]["key"], "B")
        bounds = result["trim_options"][-1]
        self.assertEqual(bounds["key"], "B")
        self.assertAlmostEqual(bounds["valid_in_range"][0], 61/30+1.1-2.55, places=5)
        self.assertAlmostEqual(bounds["valid_in_range"][1], .6, places=5)
        self.assertEqual(c["in"], .3)
        for option in bounds["preview_in_seconds"]:
            c["in"] = option
            self.assertTrue(solve(self.spec, self.speech)["choices"])

    def test_reject_invalid_time_identity_or_unobserved_action(self):
        for change in ({"in": float("nan")}, {"span": [0, 9]}, {"key": "B"}, {"energy": "loud"},
                       {"observation": ""}, {"speed": 1.3}, {"event": [.3, .6]}, {"usable": [1, 0]}):
            s = copy.deepcopy(self.spec)
            s["candidates"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                solve(s, self.speech)
        with self.assertRaises(ValueError):
            solve(self.spec, {**self.speech, "audio_sha256": "another"})
        with self.assertRaises(ValueError):
            solve(self.spec, {**self.speech, "duration": 5.2})

    def test_short_source_state_conflict_or_required_cut_gives_no_solution(self):
        for change in ({"usable": [.1, 2.32]}, {"match_in": "已卧躺"}):
            s = copy.deepcopy(self.spec)
            s["candidates"][0].update(change)
            self.assertFalse(solve(s, self.speech)["choices"])
        self.spec["required"] = [2]
        self.assertFalse(solve(self.spec, self.speech)["choices"])

    def test_nested_anchor_and_copy_integrity(self):
        speech = copy.deepcopy(self.speech)
        speech["phrases"][1].update(text="看里面慢下来", end=5.7)
        check_script(speech, "铺开，看里面，慢下来！")
        for script in ("铺开，看错了，慢下来", "看里面慢下来，铺开"):
            with self.assertRaises(ValueError):
                check_script(speech, script)

    def test_compile_uses_bound_approval_and_source_hashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            mix = base/"mix.mp3"
            mix.write_bytes(b"mix")
            script = base/"文案待审.txt"
            script.write_text("铺开，看里面，慢下来", encoding="utf8")
            self.spec["audio_sha256"] = self.speech["audio_sha256"] = sha256(mix)
            for c in self.spec["candidates"]:
                source = base/c["source"]
                source.write_bytes(c["source"].encode())
                tag = base/(c["source"]+".json")
                write_json(tag, {"id": c["source"], "source": str(source), "color": {"master": str(source)}})
                c.update(tag=str(tag), source_sha256=sha256(source), master_sha256=sha256(source))
            selected = {"approval_project": str(base), "selected_keys": ["A", "B"], "reason": "先外后内"}
            for name, obj in (("speech", self.speech), ("spec", self.spec)):
                f = base/(name+".json")
                write_json(f, obj)
                selected.update({name: str(f), name+"_sha256": sha256(f)})
            config = {"arrangement": selected, "fps": 30, "text": script.read_text(encoding="utf8"),
                      "approved_audio": {"source": str(mix), "sha256": sha256(mix)}}
            state = {"copy_approved": True, "audio_approved": True,
                     "approved_script_sha256": sha256(script), "locked_audio_sha256": sha256(mix)}
            write_json(base/"项目状态.json", state)
            self.assertEqual(compile_selection(config)["shots"][-1]["frames"], 119)
            write_json(base/"项目状态.json", {**state, "selection_pending": True})
            with self.assertRaisesRegex(ValueError, "Pending"):
                compile_selection(config)
            write_json(base/"项目状态.json", state)
            for file in (mix, source, script, base/"spec.json", base/"speech.json"):
                old = file.read_bytes()
                file.write_bytes(b"changed")
                with self.subTest(file=file), self.assertRaises(ValueError):
                    compile_selection(config)
                file.write_bytes(old)
            write_json(base/"项目状态.json", {**state, "audio_approved": False})
            with self.assertRaises(ValueError):
                compile_selection(config)

    def test_example_works_and_new_audio_cannot_reuse_old_anchors(self):
        root = Path(__file__).resolve().parents[1]/"skills/bedding-video-style/assets"
        spec, speech = [read_json(root/f"{name}.example.json") for name in ("candidates", "speech")]
        check_script(speech, spec["script"])
        choices = solve(spec, speech)["choices"]
        self.assertTrue(choices)
        self.assertEqual(sum(s["frames"] for s in choices[0]["shots"]), 180)
        with tempfile.TemporaryDirectory() as tmp:
            mix = Path(tmp)/"mix"
            mix.write_bytes(b"other")
            with self.assertRaises(ValueError):
                arrange(root/"candidates.example.json", root/"speech.example.json", mix)
