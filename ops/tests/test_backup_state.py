import tempfile
import unittest
from pathlib import Path

from ops.backup_state import backup


class BackupStateTests(unittest.TestCase):
    def test_creates_private_backup_with_matching_content(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "state.json"
            destination = root / "backups"
            source.write_text('{"status":"test"}\n', encoding="utf-8")

            result = backup(source, destination, keep=3)

            self.assertTrue(result.is_file())
            self.assertEqual(result.read_text(encoding="utf-8"), '{"status":"test"}\n')
            self.assertEqual(result.stat().st_mode & 0o777, 0o600)

    def test_retains_only_requested_number(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "state.json"
            destination = root / "backups"
            source.write_text("{}", encoding="utf-8")

            for _ in range(4):
                backup(source, destination, keep=2)

            self.assertLessEqual(len(list(destination.glob("state-????????T??????Z.json"))), 2)

    def test_rejects_zero_retention(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "state.json"
            source.write_text("{}", encoding="utf-8")
            with self.assertRaises(ValueError):
                backup(source, root / "backups", keep=0)


if __name__ == "__main__":
    unittest.main()
