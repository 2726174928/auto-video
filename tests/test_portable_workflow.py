"""Run the actual copied scripts with mixed frame rates and non-ASCII paths."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import numpy as np
from PIL import Image

from pipeline.config import executable
from pipeline.io import read_json, write_json, sha256
from pipeline.media import run, probe
from pipeline.scout import scout

PACKAGE = Path(__file__).resolve().parents[1]/"skills/bedding-video-style"
SCRIPTS = PACKAGE/"scripts"


class PortableTests(unittest.TestCase):
    def test_skill_helpers_are_current(self):
        for module in ("arrange", "scout", "rhythm", "audio_edit", "mixcheck"):
            self.assertEqual((SCRIPTS/(module+".py")).read_bytes(),
                             (PACKAGE.parents[1]/"pipeline"/(module+".py")).read_bytes())

    def test_evidence_chain_and_two_mixed_rate_clips(self):
        try:
            ff, fp = executable("ffmpeg"), executable("ffprobe")
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/"商品 甲"
            scripts = Path(tmp)/"local"
            shutil.copytree(PACKAGE, scripts, ignore=shutil.ignore_patterns("__pycache__"))
            env = {**os.environ, "PYTHONUTF8": "1",
                   "PATH": os.pathsep.join([str(ff.parent), str(fp.parent), os.environ["PATH"]])}
            def command(script, *args, success=True):
                r = subprocess.run([sys.executable, str(scripts/"scripts"/(script+".py")), *map(str,args)],
                                   cwd=tmp, env=env, capture_output=True, encoding="utf8")
                self.assertEqual(r.returncode == 0, success, (script, r.stdout, r.stderr))
                return r

            command("project", "init", "--project", root)
            candidates = []
            for i, rate in enumerate(("24000/1001", "50")):
                source = root/f"input/源 {i}.mp4"
                size = "192x108"
                raw = Path(tmp)/"landscape.mp4" if i else source
                run([ff, "-v", "error", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate={rate}",
                     "-t", 1.3, "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                     "-vf", "setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709",
                     "-c:v", "libx264", "-pix_fmt", "yuv420p", raw])
                if i:
                    flags = subprocess.check_output([ff, "-hide_banner", "-h", "full"], stderr=subprocess.STDOUT)
                    if b"-display_rotation" in flags:
                        run([ff, "-v", "error", "-display_rotation", "-90", "-i", raw, "-c", "copy", source])
                    else:
                        run([ff, "-v", "error", "-i", raw, "-c", "copy", "-metadata:s:v:0", "rotate=-90", source])
                    self.assertTrue(any(abs(e.get("rotation",0)) == 90
                                        for e in probe(source)["streams"][0]["side_data_list"]))
                candidates.append({"source": source.relative_to(root).as_posix(), "source_sha256": sha256(source),
                                   "key": str(i), "span": [i, i+1], "in": .1, "usable": [0, 1.2],
                                   "scale": "近景", "angle": "斜侧", "action": "展开", "focus": "纹样",
                                   "purpose": "辨认纹样", "entry": "提起", "landing": "放平",
                                   "observation": "合成图案", "energy": "active"})
            mix = root/"audio/test.wav"
            run([ff, "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100",
                 "-t", 1, mix])
            command("scout", root/"input", root/"scan")
            self.assertEqual(read_json(root/"scan/index.json")["count"], 2)
            preview = root/"verification/横幅取景"
            command("source_preview", root/"input/源 0.mp4", preview, "--start", ".1",
                    "--end", "1.2", "--count", "4", "--crop-zoom", "1.1",
                    "--crop-x", ".48", "--crop-y", ".5")
            preview_json = read_json(preview/"preview.json")
            self.assertEqual(preview_json["crop"], {"zoom": 1.1, "x": .48, "y": .5})
            self.assertEqual(len(preview_json["frame_sha256"]), 4)
            candidates[0].update(crop=preview_json["crop"], crop_reviewed=True,
                                 crop_review_note="人物、双手和被面都在竖屏范围内",
                                 crop_review_report="verification/横幅取景/preview.json",
                                 crop_review_sha256=sha256(preview/"preview.json"))
            rotated = root/"verification/旋转取景"
            command("source_preview", root/"input/源 1.mp4", rotated, "--start", ".1",
                    "--end", "1.2", "--count", "4")
            rotated_preview = read_json(rotated/"preview.json")
            self.assertEqual(rotated_preview["display_matrix"], -90)
            self.assertTrue(all(abs(f["decoded_seconds"]-f["requested_seconds"]) < .04
                                for f in rotated_preview["frames"]))
            with self.assertRaises(ValueError):
                scout(root/"input", root/"input/inside")
            text = root/"copy.txt"
            text.write_text("轻轻拉开，慢慢放下。", encoding="utf8")
            brief = read_json(root/"brief.json")
            brief.update(copy=text.read_text(encoding="utf8"), copy_locked=True, objective="离线回归",
                         approved_script_sha256=sha256(text), locked_audio_sha256=sha256(mix))
            write_json(root/"brief.json", brief)
            spec = {"fps": 30, "duration": 1, "audio_sha256": sha256(mix),
                    "candidates": candidates, "selected_keys": ["0","1"]}
            speech = {"audio_sha256": sha256(mix), "phrases": [
                {"text": "轻轻拉开", "start": .05, "end": .38},
                {"text": "错误词组", "start": .43, "end": .9}]}
            write_json(root/"speech.json", speech)
            write_json(root/"candidates.json", spec)
            command("render_cut", root, mix, root/"review1", success=False)
            self.assertFalse((root/"review1").exists())
            speech["phrases"][1]["text"] = "慢慢放下"
            write_json(root/"speech.json", speech)
            command("arrange", root/"candidates.json", root/"speech.json", mix, root/"paths.json")
            candidates[0]["in"] = .05
            write_json(root/"candidates.json", spec)
            command("render_cut", root, mix, root/"bad.json", "--plan-only", success=False)
            candidates[0]["in"] = .1
            write_json(root/"candidates.json", spec)
            command("render_cut", root, mix, root/"pre.json", "--plan-only")
            command("project", "packet", "--project", root, "--stage", "pre", "--plan", "pre.json",
                    "--media", "audio/test.wav")
            command("render_cut", root, mix, root/"review1")
            video, plan = root/"review1/review.mp4", root/"review1/plan.json"
            v, a = probe(video)["streams"]
            self.assertEqual((int(v["nb_frames"]), v["avg_frame_rate"], a["codec_type"]), (30,"30/1","audio"))
            self.assertEqual((v["width"], v["height"], v["color_transfer"]), (1080, 1920, "bt709"))
            self.assertTrue(read_json(plan)["inputs"]["verification/横幅取景/preview.json"])
            encoding = plan.parent/"encoding.json"
            self.assertEqual(read_json(plan)["encoding_sha256"], sha256(encoding))
            self.assertEqual(read_json(encoding)["sha256"], {"mix": sha256(video), "reference": sha256(mix)})
            self.assertIn("提起", (plan.parent/"五槽剪辑脚本.md").read_text(encoding="utf8"))
            self.assertEqual([s["frames"] for s in read_json(plan)["shots"]], [13, 17])
            command("rhythm", plan, video, root/"rhythm.json")
            command("rhythm", plan, video, root/"partial.json", "--voice", mix)
            partial = read_json(root/"partial.json")
            self.assertIsNone(partial["mix_check"])
            self.assertEqual(partial["mix_check_status"], "unverified_missing_stems")
            command("listen", mix, mix, mix, root/"listen.json", "--fade-in", ".1", "--fade-out", ".2",
                    success=False)
            self.assertFalse((root/"listen.json").exists())
            bed, summed = root/"audio/bed.wav", root/"audio/sum.wav"
            run([ff, "-v", "error", "-f", "lavfi", "-i", "sine=frequency=733:sample_rate=44100",
                 "-t", 1, bed])
            run([ff, "-v", "error", "-i", mix, "-i", bed, "-filter_complex",
                 "amix=inputs=2:normalize=0", summed])
            command("listen", mix, bed, summed, root/"listen.json", "--fade-in", ".1", "--fade-out", ".2")
            report = read_json(root/"listen.json")
            self.assertTrue(report["mix_check"]["passed"])
            self.assertEqual(report["mix_sha256"], sha256(summed))
            command("motion_audit", video, plan, root/"motion.json")
            self.assertEqual(len(read_json(root/"motion.json")["rows"]), 2)
            packet = ["packet", "--project", root, "--stage", "post", "--plan", "review1/plan.json",
                      "--media", "review1/review.mp4", "--media"]
            command("project", *packet, "review1/actual.wav")
            saved = encoding.read_bytes()
            encoding.write_bytes(b"changed")
            command("project", *packet, "review1/actual.wav", success=False)
            encoding.write_bytes(saved)
            command("project", *packet, "audio/test.wav", success=False)
            command("render_cut", root, mix, root/"review1", success=False)
            spec["selected_keys"].reverse()
            write_json(root/"candidates.json", spec)
            command("project", *packet, "review1/actual.wav", success=False)
            self.assertEqual(read_json(plan)["video_sha256"], sha256(video))

            long = root/"input/长镜头.mp4"
            run([ff, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=108x192:rate=30",
                 "-t", "30", "-vf", "setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", long])
            command("scout", root/"input", root/"scan-long")
            long_row = next(x for x in read_json(root/"scan-long/index.json")["sources"]
                            if x["source"] == "长镜头.mp4")
            self.assertEqual(long_row["sample_count"], 120)

            square = root/"input/几何.mp4"
            run([ff, "-v", "error", "-f", "lavfi", "-i", "color=black:size=1920x1080:rate=30",
                 "-vf", "drawbox=x=810:y=390:w=300:h=300:color=white:t=fill",
                 "-t", "0.5", "-c:v", "libx264", square])
            command("source_preview", square, root/"geometry", "--count", "2")
            with Image.open(root/"geometry/frame-01.jpg") as frame:
                yy, xx = np.where(np.asarray(frame.convert("L")) > 200)
                self.assertLessEqual(abs(int(np.ptp(xx))-int(np.ptp(yy))), 2)
