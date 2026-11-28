import json
import os
from pathlib import Path
import tempfile
import unittest
from auto_video.library import catalog


class LibraryTests(unittest.TestCase):
    def test_changes_invalidate_tags_and_ranges(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "shot.mp4"
            source.write_bytes(b"fixture")
            stat = source.stat()
            reviews = root / "reviews.json"
            record = {"source": "shot.mp4", "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
                      "tags": ["reading"], "used_ranges": [{"in": 0, "out": 1}], "review_scope": "First second"}
            reviews.write_text(json.dumps([record]), encoding="utf-8")
            self.assertTrue(catalog(reviews)[0]["usable"])
            os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1000000000))
            row = catalog(reviews)[0]
            self.assertEqual(row["status"], "changed")
            self.assertEqual(row["tags"], [])
            self.assertEqual(row["used_ranges"], [])
            source.unlink()
            self.assertEqual(catalog(reviews)[0]["status"], "missing")

    def test_new_sources_are_not_automatically_reviewed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "new.mp4").touch()
            rows = catalog(root / "absent.json", [root])
            self.assertEqual(rows[0]["status"], "unreviewed")
            self.assertFalse(rows[0]["usable"])

    def test_tag_without_review_scope_is_not_usable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "shot.mp4"
            source.touch()
            reviews = root / "reviews.json"
            reviews.write_text(json.dumps([{"source": "shot.mp4", "size": 0,
                "mtime_ns": source.stat().st_mtime_ns, "tags": ["reading"]}]), encoding="utf-8")
            self.assertFalse(catalog(reviews)[0]["usable"])
