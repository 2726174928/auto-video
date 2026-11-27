import json
import tempfile
import unittest
from pathlib import Path
from auto_video.plan import safe_name, load_plan


class PlanTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(safe_name("demo-1"), "demo-1")
        for value in ("../bad", "CON", "a/b", "a\\b", "x:", "a."):
            with self.subTest(value=value), self.assertRaises(ValueError):
                safe_name(value)

    def test_relative_paths_and_ranges(self):
        template = Path(__file__).parent.parent / "examples/plan.json"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "video.mp4").touch()
            (root / "music.wav").touch()
            data = json.loads(template.read_text(encoding="utf-8"))
            data["music"] = "music.wav"
            data["sections"][0]["shots"][0]["source"] = "video.mp4"
            target = root / "plan.json"
            target.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(load_plan(target)["music"], str(root / "music.wav"))
            for invalid in (-1, float("inf"), True):
                data["sections"][0]["shots"][0]["in"] = invalid
                target.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_plan(target)

    def test_requires_reviewed_render_contract(self):
        with self.assertRaises(ValueError):
            safe_name("NUL.txt")


if __name__ == "__main__":
    unittest.main()
