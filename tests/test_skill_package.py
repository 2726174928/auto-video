"""Exercise portable skill assets and offline tools without private footage."""
import importlib.util
import tempfile
import unittest
from pathlib import Path

import numpy as np

from pipeline.editorial import evaluate, inspect_contract
from pipeline.io import read_json, write_json, sha256

PACKAGE = Path(__file__).resolve().parents[1] / 'skills/bedding-video-style'


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, PACKAGE / 'scripts' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SkillPackageTests(unittest.TestCase):
    def test_example_contract_and_pending_review_do_not_auto_approve(self):
        contract = read_json(PACKAGE / 'assets/editorial-contract.example.json')
        plan = {'duration': 6, 'shots': [
            {'id': 'detail-shot', 'at': 0, 'end': 3},
            {'id': 'rest-shot', 'at': 3, 'end': 4},
            {'id': 'rest-close', 'at': 4, 'end': 6}]}
        self.assertFalse(evaluate(plan, contract)['errors'])
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            write_json(root / 'contract.json', contract)
            plan['editorial_contract'] = {'path': 'contract.json', 'sha256': sha256(root / 'contract.json')}
            write_json(root / 'plan.json', plan)
            review = read_json(PACKAGE / 'assets/editorial-review.example.json')
            review.update(video_sha256='video', plan_sha256=sha256(root / 'plan.json'),
                          contract_sha256=sha256(root / 'contract.json'))
            write_json(root / '剪辑复核.json', review)
            self.assertEqual(len(inspect_contract(root, plan, 'video')['risks']), 3)

    def test_portable_motion_detects_tail_stall_after_active_opening(self):
        module = load_script('motion_audit')
        frames = np.zeros((60, 10, 10), dtype=np.uint8)
        for index in range(15):
            frames[index] = 200 * (index % 2)
        row = module.score_window(frames)
        self.assertGreater(row['first_quarter_mean_mad'], 4)
        self.assertEqual(row['last_quarter_mean_mad'], 0)
        self.assertGreaterEqual(row['longest_below_threshold_differences'], 15)

    def test_install_is_idempotent_and_preserves_modified_local_copy(self):
        module = load_script('install')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            result = module.install(root)
            self.assertEqual(result['status'], 'installed')
            self.assertEqual(module.install(root)['status'], 'already_installed')
            file = root / 'bedding-video-style/SKILL.md'
            file.write_text('local edits', encoding='utf-8')
            with self.assertRaises(FileExistsError):
                module.install(root)
            self.assertEqual(file.read_text(encoding='utf-8'), 'local edits')


if __name__ == '__main__':
    unittest.main()
