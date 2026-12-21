"""Exercise native channels, actual codecs and wrong-but-equal-length files."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

import numpy as np

from pipeline import audition, listening
from pipeline.config import executable
from pipeline.io import read_json, sha256, write_json
from pipeline.media import run
from pipeline.mixcheck import MixMismatch, verify_encoding, verify_mix


class MixTests(unittest.TestCase):
    rate = 48000

    @classmethod
    def setUpClass(cls):
        try:
            cls.ff, cls.fp = executable("ffmpeg"), executable("ffprobe")
        except FileNotFoundError as exc:
            raise unittest.SkipTest(str(exc))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        t = np.arange(self.rate*2)/self.rate
        self.v = (4100*np.sin(2*np.pi*(205*t+35*t*t))*(.75+.2*np.sin(17*t))).astype("<i2")
        self.v[42000:55000] = 0
        self.m = (1150*np.column_stack((np.sin(2*np.pi*434*t), np.sin(2*np.pi*381*t)))).astype("<i2")
        self.s = self.v[:, None]+self.m
        self.voice = self.wav("旁白", self.v)
        self.bed = self.wav("伴奏", self.m)
        self.mix = self.wav("混音", self.s)

    def wav(self, name, data, rate=None):
        path = self.root / (name+".wav")
        with wave.open(str(path), "wb") as out:
            out.setparams((data.shape[1] if data.ndim == 2 else 1, 2, rate or self.rate, 0, "NONE", "NONE"))
            out.writeframes(data.astype("<i2").tobytes())
        return path

    def mp3(self, path):
        target = path.with_suffix(".mp3")
        run([self.ff, "-nostdin", "-v", "error", "-n", "-i", path, "-c:a", "libmp3lame", "-b:a", "192k", target])
        return target

    def test_roundtrip_native_stereo_and_gapless_compressed_mix(self):
        master = self.wav("有增益", np.rint(.8*self.s))
        encoded = self.mp3(master)
        report = verify_mix(self.voice, self.bed, encoded, master=master, premix=self.mix, dry=self.mp3(self.voice),
                            duration=2, gain_db=20*np.log10(.8), expected_hashes={"mix": sha256(encoded)})
        self.assertTrue(report["passed"])
        self.assertEqual(report["human_listening"], "pending")
        self.assertEqual(report["streams"]["mix"]["samples"], 96000)
        checks = report["comparisons"]
        self.assertEqual(len(checks), 4)
        self.assertEqual([r["channel"] for r in checks["master_to_mix"]["channels"]], ["L", "R", "side"])
        self.assertAlmostEqual(checks["stems_to_master"]["gain_db"], -1.9382, places=3)
        self.assertTrue(verify_encoding(master, encoded)["passed"])

    def test_wrong_voice_and_music_rejected_without_hash_hints(self):
        other = self.wav("其他", np.roll(self.v, 3400))
        music = self.wav("错曲", np.roll(self.m, 109, axis=0))
        for v, m, mix in ((other, self.bed, self.mix), (self.voice, music, self.mix),
                          (other, self.bed, self.mp3(self.mix)), (self.voice, self.bed, self.bed)):
            with self.subTest(voice=v, music=m, mix=mix), self.assertRaises(ValueError):
                verify_mix(v, m, mix)

    def test_channel_swap_and_mono_collapse_not_hidden_by_downmix(self):
        collapsed = np.repeat(self.s.mean(axis=1, keepdims=True), 2, axis=1)
        for j, data in enumerate((self.s[:, ::-1], collapsed, self.s.mean(axis=1), self.s*[1, -1])):
            bad = self.wav(f"声道{j}", data)
            with self.subTest(j=j), self.assertRaises(ValueError):
                verify_mix(self.voice, self.bed, bad)
            with self.assertRaises(ValueError):
                verify_encoding(self.mix, self.mp3(bad))

    def test_same_global_origin_but_local_phase_slip_in_a_quiet_section(self):
        t = np.arange(4800)/self.rate
        rng = np.random.default_rng(11)
        s = self.s.copy()
        s[45000:49800] = (np.sin(2*np.pi*(400*t+1200*t*t))[:,None]*160 +
                          np.cumsum(rng.normal(size=(4800, 2)), axis=0)*2)
        reference = self.wav("弱变化", s)
        late = s.copy()
        late[45000:49800] = np.roll(late[45000:49800], 683, axis=0)
        self.assertGreater(np.corrcoef(s.ravel(), late.ravel())[0,1], .999)
        for test in (self.wav("局部偏移", late), self.mp3(self.root/"局部偏移.wav")):
            with self.subTest(test=test), self.assertRaises(MixMismatch) as failed:
                verify_encoding(reference, test)
            rows = failed.exception.report["comparisons"]["reference_to_mix"]["channels"]
            self.assertTrue(any(.8 < r["worst_at"] < 1.1 for r in rows))
            self.assertTrue(any(abs(r["lag_samples"]) > 2 for r in rows))

    def test_tiny_wav_corruption_wrong_dry_and_premix_are_not_ignored(self):
        changed = self.s.copy()
        changed[800,-1] += 8
        bad = self.wav("单点", changed)
        for options in ({"premix": bad}, {"dry": self.mp3(self.bed)}, {"master": bad},
                        {"gain_db": 1}, {"duration": 2.01}, {"expected_hashes": {"voice": "wrong"}}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                verify_mix(self.voice, self.bed, self.mix, **options)

    def test_duplicate_cancelled_silent_rate_length_and_lossy_master(self):
        zero = self.wav("静音", self.v*0)
        neg = self.wav("抵消", -self.v)
        for other in (self.voice, zero, neg, self.wav("稍短", self.v[:-1]), self.wav("变速", self.m, 44100)):
            with self.subTest(other=other), self.assertRaises(ValueError):
                verify_mix(self.voice, other, self.mix)
        with self.assertRaisesRegex(ValueError, "lossless"):
            verify_mix(self.voice, self.bed, self.mix, master=self.mp3(self.mix))
        with self.assertRaises(ValueError):
            verify_mix(self.voice, self.bed, self.mix, gain_db=float("nan"))

    def test_multiple_streams_offset_audio_and_corrupt_container(self):
        out = self.root/"multi.mka"
        run([self.ff, "-v", "error", "-i", self.mix, "-i", self.voice, "-map", "0:a", "-map", "1:a",
             "-c", "copy", out])
        with self.assertRaisesRegex(ValueError, "one audio stream"):
            verify_encoding(self.mix, out)
        shifted = self.root/"pts.mkv"
        run([self.ff, "-v", "error", "-f", "lavfi", "-i", "color=size=16x16:rate=10:duration=2",
             "-itsoffset", "0.100", "-i", self.mix, "-map", "0:v",
             "-map", "1:a", "-c:v", "ffv1", "-c:a", "copy", shifted])
        with self.assertRaisesRegex(ValueError, "start offset"):
            verify_encoding(self.mix, shifted)
        out.write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "ffprobe"):
            verify_encoding(self.mix, out)

    def test_mismatched_stem_during_analysis(self):
        real = sha256
        calls = []
        def digest(p):
            if p == self.voice:
                calls.append(p)
                if len(calls) > 1:
                    return "changed"
            return real(p)
        with patch("pipeline.mixcheck.sha256", side_effect=digest), self.assertRaisesRegex(ValueError, "changed"):
            verify_mix(self.voice, self.bed, self.mix)

    def test_local_packet_hash_binding_no_extra_attachments_or_network(self):
        def attachment(path):
            return {"path": path.name, "sha256": sha256(path)}
        spec = {"attachments": [{"label": "A", **attachment(self.mix)}], "question": "请核对起声",
                "mix_checks": [{"label": "A", "voice": attachment(self.voice), "music": attachment(self.bed)}]}
        config = self.root/"review.json"
        write_json(config, spec)
        packet = listening.prepare(config, self.root/"packet")
        self.assertTrue(read_json(packet/"混音校验.json")["A"]["passed"])
        self.assertEqual(len(read_json(packet/"附件.json")), 1)
        self.assertEqual(read_json(packet/"状态.json")["network_requests"], 0)
        with patch("pipeline.listening.subprocess.run") as network:
            (packet/"审查请求.txt").write_text("changed", encoding="utf8")
            with self.assertRaisesRegex(ValueError, "packet"):
                listening.submit(packet, self.root/"unused.json")
            network.assert_not_called()
        spec["mix_checks"][0]["music"] = attachment(self.voice)
        write_json(config, spec)
        with self.assertRaises(ValueError):
            listening.prepare(config, self.root/"bad")
        self.assertFalse((self.root/"bad").exists())

    def test_legacy_raw_listening_packet_and_replacement_refusal(self):
        spec = {"attachments": [{"label": "A", "path": self.voice.name, "sha256": sha256(self.voice)}],
                "question": "听辨气口"}
        path = self.root/"spec.json"
        write_json(path, spec)
        packet = listening.prepare(path, self.root/"packet")
        self.assertEqual(read_json(packet/"状态.json")["status"], "prepared_not_submitted")
        self.assertFalse((packet/"混音校验.json").exists())
        with self.assertRaises(FileExistsError):
            listening.prepare(path, packet)
        self.voice.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            listening.prepare(path, self.root/"another")

    def test_portable_listen_and_mixcheck_full_chain(self):
        scripts = Path(__file__).resolve().parents[1]/"skills/bedding-video-style/scripts"
        env = dict(os.environ, PYTHONUTF8="1", PATH=os.pathsep.join([str(self.ff.parent),
                   str(self.fp.parent), os.environ["PATH"]]))
        encoded = self.mp3(self.mix)
        dry = self.mp3(self.voice)
        speech = self.root/"speech.json"
        write_json(speech, {"audio_sha256": sha256(encoded), "phrases": [
            {"start": .1, "end": .6, "text": "听一下"}]})
        for tool in ("mixcheck", "listen"):
            dst = self.root/(tool+".json")
            cmd = [sys.executable, scripts/(tool+".py"), self.voice, self.bed, encoded, dst,
                   "--master", self.mix, "--premix", self.mix, "--dry", dry, "--gain-db", "0", "--duration", "2"]
            if tool == "listen":
                cmd += ["--fade-in", ".1", "--fade-out", ".1", "--speech", speech]
            def invoke():
                return subprocess.run(cmd, cwd=self.root, env=env, capture_output=True)
            proc = invoke()
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = read_json(dst)
            if tool == "listen":
                self.assertEqual(data["speech_sha256"], sha256(speech))
                self.assertEqual(len(data["phrases"]), 1)
                data = data["mix_check"]
            self.assertTrue(data["passed"])
            previous = sha256(dst)
            self.assertNotEqual(invoke().returncode, 0)
            self.assertEqual(sha256(dst), previous)
            cmd[2] = self.wav("等长错轨", self.v[::-1])
            cmd[5] = self.root/("bad"+tool+".json")
            self.assertNotEqual(invoke().returncode, 0)
            self.assertFalse(cmd[5].exists())

    def test_local_compare_embeds_only_verified_files_and_refuses_changed_inputs(self):
        from pipeline.rhythm import screen_audition
        tool = Path(__file__).resolve().parents[1]/"skills/bedding-video-style/scripts/compare.py"
        config = self.root/"compare.json"
        spec = {"title": "本款 </script> 两声对照", "candidates": [], "cues": [
            {"title": "完整词组", "ranges": [[0, 1], [0, 1]], "note": "听连读", "through_tail": True}]}
        for i in range(2):
            voice = self.wav("人声"+str(i), self.v if not i else self.v[::-1])
            mix = self.wav("两声混音"+str(i), (self.v if not i else self.v[::-1])[:, None]+self.m)
            mp3, dry = self.mp3(mix), self.mp3(voice)
            report = screen_audition(voice, self.bed, mp3, (.1, .1), dry=dry,
                                    phrases=[{"text":"听一听", "start": .2, "end": 1.3}])
            path = self.root/("report"+str(i)+".json")
            write_json(path, report)
            spec["candidates"].append(dict(label=str(i), report=path.name, report_sha256=sha256(path),
                                            mix=mp3.name, dry=dry.name))
        def call(data, output):
            write_json(config, data)
            return subprocess.run([sys.executable, tool, config, output], cwd=self.root,
                                  capture_output=True, encoding="utf8")
        html = self.root/"view.html"
        result = call(spec, html)
        self.assertEqual(result.returncode, 0, result.stderr)
        content = html.read_text(encoding="utf8")
        self.assertEqual(content.count("data:audio/mpeg;base64,"), 4)
        self.assertIn(r"\u003c/script\u003e", content)
        self.assertNotIn("__AUDITION_DATA__", content)
        before = sha256(html)
        self.assertNotEqual(call(spec, html).returncode, 0)
        self.assertEqual(before, sha256(html))
        import copy
        for field, value in (("report_sha256", "changed"),
                             ("dry", spec["candidates"][1]["dry"]),
                             ("mix", spec["candidates"][1]["mix"])):
            bad = copy.deepcopy(spec)
            bad["candidates"][0][field] = value
            output = self.root/("bad-"+field+".html")
            self.assertNotEqual(call(bad, output).returncode, 0)
            self.assertFalse(output.exists())
        spec["cues"][0]["ranges"][0] = [0, 2]
        self.assertNotEqual(call(spec, self.root/"range.html").returncode, 0)

    def _job(self):
        root = self.root/"项目"
        root.mkdir()
        script = root/"文案待审.txt"
        script.write_text("轻轻拉好，慢慢靠下。\n", encoding="utf8")
        tts = root/"tts"
        tts.mkdir()
        (tts/"audio.wav").write_bytes(self.voice.read_bytes())
        write_json(tts/"job.json", {"status": "completed", "audio_sha256": hashlib.sha256(self.v.tobytes()).hexdigest()})
        write_json(tts/"request.json", {"text": script.read_text(encoding="utf8")})
        write_json(root/"项目状态.json", {"copy_approved": True, "approved_script_sha256": sha256(script),
                   "audio_approved": True, "locked_audio_sha256": "old", "audition_candidates": [{"label": "旧版"}]})
        bed = self.wav("原曲", np.tile(self.m, (2, 1)))
        config = {"project": str(root), "output_directory": "试听", "name": "mix", "tts_directory": str(tts),
                  "duration_seconds": 2.3, "lead_seconds": .1, "voice_lufs": -20, "mix_lufs": -17,
                  "pause_insertions": [{"source_seconds": 1., "extra_seconds": .1}],
                  "source_phrases": [{"text": "轻轻拉好", "start": .1, "end": 1.},
                                     {"text": "慢慢靠下", "start": 1., "end": 1.9}],
                  "music": {"source": str(bed), "source_sha256": sha256(bed), "source_in": .3,
                            "fade_in": .1, "fade_out": .3, "lufs": -26}}
        write_json(root/"config.json", config)
        return root, config

    def test_build_checks_unlocked_candidate_and_mapped_source_phrases(self):
        root, _ = self._job()
        result = audition.build(root/"config.json")
        out = Path(result["audio"]).parent
        state = read_json(root/"项目状态.json")
        self.assertFalse(state["audio_approved"] or state["rendered"])
        self.assertEqual(state["prior_audio_locks"], ["old"])
        self.assertEqual(len(state["audition_candidates"]), 2)
        self.assertTrue(state["selection_pending"])
        self.assertTrue(read_json(out/"混音校验.json")["passed"])
        record = read_json(out/"声音制作记录.json")
        self.assertEqual(sha256(out/"混音校验.json"), record["mix_check_sha256"])
        speech = read_json(out/"试听词组.json")
        self.assertEqual(speech["audio_sha256"], sha256(result["audio"]))
        self.assertEqual([p["start"] for p in speech["phrases"]], [.2, 1.2])
        self.assertEqual(speech["phrases"][0]["end"], 1.1)
        self.assertFalse(speech["audio_approved"])
        audit = audition.audit_existing(out)
        self.assertTrue(audit["pcm_replay"])
        self.assertIn("master", audit["matched_recorded_hashes"])
        self.assertTrue(audit["candidate_in_state"])
        with self.assertRaises(FileExistsError):
            audition.build(root/"config.json")
        (out/"work/music-excerpt.wav").write_bytes(b"replaced")
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            audition.audit_existing(out)

    def test_bad_mix_does_not_publish_success_or_mutate_state(self):
        root, _ = self._job()
        old = sha256(root/"项目状态.json")
        with patch("pipeline.audition.screen_audition", side_effect=ValueError("bad mix")), self.assertRaises(ValueError):
            audition.build(root/"config.json")
        self.assertEqual(old, sha256(root/"项目状态.json"))
        self.assertFalse((root/"试听/声音制作记录.json").exists())

    def test_old_audition_replays_stems_even_without_historical_excerpt_hash(self):
        root, _ = self._job()
        out = Path(audition.build(root/"config.json")["audio"]).parent
        record = read_json(out/"声音制作记录.json")
        record.pop("music_excerpt_sha256")
        write_json(out/"声音制作记录.json", record)
        speech = out/"试听词组.json"
        old = speech.read_bytes()
        shifted = read_json(speech)
        shifted["phrases"][0]["start"] += .1
        write_json(speech, shifted)
        with self.assertRaisesRegex(ValueError, "phrase file"):
            audition.audit_existing(out)
        speech.write_bytes(old)
        fragment = out/"work/music-excerpt.wav"
        data = bytearray(fragment.read_bytes())
        data[-20] ^= 1
        fragment.write_bytes(data)
        state = sha256(root/"项目状态.json")
        with self.assertRaisesRegex(ValueError, "replay differs"):
            audition.audit_existing(out)
        self.assertEqual(state, sha256(root/"项目状态.json"))

    def test_bad_script_unapproved_source_and_protected_edit_block_build(self):
        root, config = self._job()
        for changes in ({"protected_speech": [[.8, 1.2]]}, {"source_tts_sha256": "old"},
                        {"source_phrases": [{"text": "换词", "start": .2, "end": .8}]},
                        {"music": {**config["music"], "source_sha256": "other"}},
                        {"output_directory": "../escape"}, {"duration_seconds": 1.9}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                write_json(root/"config.json", {**config, **changes})
                audition.build(root/"config.json")
        self.assertFalse((root/"试听").exists())
        state = read_json(root/"项目状态.json")
        write_json(root/"项目状态.json", {**state, "copy_approved": "false"})
        write_json(root/"config.json", config)
        with self.assertRaisesRegex(ValueError, "approved"):
            audition.build(root/"config.json")
