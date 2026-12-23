import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cloud.ops.snapshot_audit import SnapshotError, snapshot_audit


class AuditSnapshotTests(unittest.TestCase):
    def test_copies_stable_private_audit_file(self):
        if os.name != "posix":
            self.skipTest("POSIX no-follow descriptors are required")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "events.jsonl"
            destination = root / "snapshot.jsonl"
            source.write_text('{"event":"one"}\\n', encoding="utf-8")
            source.chmod(0o600)
            self.assertEqual(snapshot_audit(source, destination), source.stat().st_size)
            self.assertEqual(destination.read_bytes(), source.read_bytes())
            self.assertEqual(destination.stat().st_mode & 0o777, 0o600)

    def test_rejects_append_during_snapshot_and_publishes_nothing(self):
        if os.name != "posix":
            self.skipTest("POSIX no-follow descriptors are required")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "events.jsonl"
            destination = root / "snapshot.jsonl"
            source.write_text("x" * 100, encoding="ascii")
            source.chmod(0o600)
            original_read = os.read
            appended = False

            def append_then_read(fd, size):
                nonlocal appended
                if not appended:
                    with source.open("ab") as writer:
                        writer.write(b"new-event")
                    appended = True
                return original_read(fd, size)

            with patch("cloud.ops.snapshot_audit.os.read", side_effect=append_then_read):
                with self.assertRaisesRegex(SnapshotError, "changed"):
                    snapshot_audit(source, destination)
            self.assertFalse(destination.exists())

    def test_rejects_symlink_and_existing_destination(self):
        if os.name != "posix":
            self.skipTest("POSIX no-follow descriptors are required")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "events.jsonl"
            source.write_text("event", encoding="ascii")
            source.chmod(0o600)
            linked = root / "linked.jsonl"
            linked.symlink_to(source)
            with self.assertRaises(SnapshotError):
                snapshot_audit(linked, root / "copy.jsonl")
            existing = root / "existing.jsonl"
            existing.write_text("keep", encoding="ascii")
            with self.assertRaises(FileExistsError):
                snapshot_audit(source, existing)
            self.assertEqual(existing.read_text(encoding="ascii"), "keep")


if __name__ == "__main__":
    unittest.main()
