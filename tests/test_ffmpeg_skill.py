import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from auto_video.ffmpeg_skill import command


class FFmpegBridgeTests(unittest.TestCase):
    def test_passes_arguments_environment_and_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "scripts").mkdir()
            (root / "scripts/probe.py").touch()
            with patch.dict(os.environ, {"AUTO_VIDEO_FFMPEG_SKILL": tmp, "AUTO_VIDEO_WORKSPACE": tmp}), \
                 patch("auto_video.ffmpeg_skill.tool", side_effect=lambda name: str(root / name)), \
                 patch("auto_video.ffmpeg_skill.subprocess.run") as run:
                run.return_value.returncode = 7
                self.assertEqual(command(["probe", "a file.mp4"]), 7)
                args, kwargs = run.call_args
                self.assertEqual(args[0][-2:], ["a file.mp4", "--json"])
                self.assertNotIn("codec=", kwargs["env"]["FFMPEG_SKILL_ENCODE"])
