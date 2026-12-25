import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from media_audit import audit_library, inspect_file


class MediaAuditTests(unittest.TestCase):
    def test_valid_file_probed_and_fully_decoded(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            item = root / "song.mp3"
            item.write_bytes(b"fake")
            probe = Mock(returncode=0, stdout=json.dumps({
                "streams": [{"codec_name": "mp3", "sample_rate": "44100", "channels": 2}],
                "format": {"duration": "180.5"}}), stderr="")
            decode = Mock(returncode=0, stdout="", stderr="")
            with patch("media_audit.subprocess.run", side_effect=[probe, decode]) as run:
                result = inspect_file(item, root)
            self.assertTrue(result["ok"])
            self.assertEqual(result["duration_seconds"], 180.5)
            self.assertEqual(run.call_count, 2)
            self.assertIn("-xerror", run.call_args_list[1].args[0])

    def test_corrupt_file_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            item = root / "broken.mp3"
            item.write_bytes(b"bad")
            probe = Mock(returncode=1, stdout="", stderr="invalid data")
            with patch("media_audit.subprocess.run", return_value=probe):
                result = inspect_file(item, root)
            self.assertFalse(result["ok"])
            self.assertIn("invalid data", result["error"])

    def test_no_audio_stream_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            item = root / "silent.mp3"
            item.write_bytes(b"fake")
            probe = Mock(returncode=0, stdout='{"streams":[],"format":{"duration":"10"}}', stderr="")
            with patch("media_audit.subprocess.run", return_value=probe):
                self.assertIn("no audio stream", inspect_file(item, root)["error"])

    def test_audit_counts_supported_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "a.mp3").write_bytes(b"a")
            (root / "b.txt").write_text("ignored")
            with patch("media_audit.inspect_file", return_value={"ok": True}):
                report = audit_library(root)
            self.assertEqual(report["total"], 1)
            self.assertEqual(report["passed"], 1)
            self.assertEqual(report["failed"], 0)

    def test_symlinked_media_file_is_rejected_even_when_target_is_inside_root(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "real.mp3"
            alias = root / "alias.mp3"
            target.write_bytes(b"fake")
            try:
                alias.symlink_to(target)
            except (OSError, NotImplementedError):
                self.skipTest("symlink creation is unavailable")
            with patch("media_audit.inspect_file") as inspect:
                report = audit_library(root)
            self.assertEqual(report["total"], 2)
            rejected = next(item for item in report["files"] if item["path"] == "alias.mp3")
            self.assertFalse(rejected["ok"])
            self.assertIn("symlink", rejected["error"])
            inspect.assert_called_once_with(target, root.resolve(), 180)

    def test_symlinked_media_root_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            parent = Path(folder)
            real = parent / "real"
            real.mkdir()
            alias = parent / "alias"
            try:
                alias.symlink_to(real, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("symlink creation is unavailable")
            with self.assertRaisesRegex(ValueError, "must not be a symlink"):
                audit_library(alias)

    def test_missing_media_root_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(FileNotFoundError):
                audit_library(Path(folder) / "missing")


if __name__ == "__main__":
    unittest.main()
