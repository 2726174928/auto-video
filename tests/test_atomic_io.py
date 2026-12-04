from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pipeline.io import replace_atomic


class AtomicReplacementTests(unittest.TestCase):
    def test_transient_windows_lock_retries_same_atomic_operation(self):
        error = PermissionError('file is temporarily held')
        error.winerror = 32
        with tempfile.TemporaryDirectory() as td:
            source, target = Path(td)/'new', Path(td)/'current'
            source.write_text('new'); target.write_text('old')
            import os
            real_replace = os.replace
            calls = []
            def sometimes_locked(a, b):
                calls.append((a, b))
                if len(calls) < 3:
                    raise error
                return real_replace(a, b)
            with patch('pipeline.io.os.replace', side_effect=sometimes_locked), patch('pipeline.io.time.sleep'):
                replace_atomic(source, target)
            self.assertEqual(target.read_text(), 'new')
            self.assertEqual(calls, [(source, target)] * 3)

    def test_permanent_lock_preserves_old_target_and_is_bounded(self):
        error = PermissionError('held')
        error.winerror = 5
        with tempfile.TemporaryDirectory() as td:
            source, target = Path(td)/'new', Path(td)/'current'
            source.write_text('new'); target.write_text('old')
            with patch('pipeline.io.os.replace', side_effect=error) as operation, patch('pipeline.io.time.sleep'):
                with self.assertRaises(PermissionError):
                    replace_atomic(source, target)
            self.assertEqual(operation.call_count, 7)
            self.assertEqual(target.read_text(), 'old')
            self.assertEqual(source.read_text(), 'new')

    def test_other_permission_errors_are_not_retried(self):
        with patch('pipeline.io.os.replace', side_effect=PermissionError('access denied')) as operation:
            with self.assertRaises(PermissionError):
                replace_atomic('new', 'current')
        self.assertEqual(operation.call_count, 1)


if __name__ == '__main__':
    unittest.main()
