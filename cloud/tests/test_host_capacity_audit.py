import json
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

from cloud.ops.host_capacity_audit import audit_host_capacity, available_memory_bytes, main


class HostCapacityAuditTests(unittest.TestCase):
    def _meminfo(self, folder: Path, value: str = "MemAvailable: 2048 kB\\n") -> Path:
        path = folder / "meminfo"
        path.write_text(value, encoding="ascii")
        return path

    def test_existing_storage_and_memory_pass(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            storage = root / "storage"
            storage.mkdir()
            report = audit_host_capacity(
                [storage], min_free_bytes=0, min_available_memory_bytes=1024,
                meminfo_path=self._meminfo(root),
            )
        self.assertTrue(report["ready"])
        self.assertEqual(report["failed"], 0)
        self.assertGreaterEqual(report["memory"]["available_bytes"], 1024)
        self.assertEqual(len(report["checks"]), 2)

    def test_low_memory_blocks_readiness(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            storage = root / "storage"
            storage.mkdir()
            report = audit_host_capacity(
                [storage], min_free_bytes=0, min_available_memory_bytes=3 * 1024 * 1024,
                meminfo_path=self._meminfo(root),
            )
        self.assertFalse(report["ready"])
        self.assertFalse(report["memory"]["ok"])

    def test_missing_or_malformed_meminfo_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            storage = root / "storage"
            storage.mkdir()
            report = audit_host_capacity(
                [storage], min_free_bytes=0, min_available_memory_bytes=0,
                meminfo_path=self._meminfo(root, "MemFree: 200 kB\\n"),
            )
        self.assertFalse(report["ready"])
        self.assertIsNone(report["memory"]["available_bytes"])

    def test_rejects_relative_missing_symlink_and_duplicate_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            storage = root / "storage"
            storage.mkdir()
            linked = root / "linked"
            linked.symlink_to(storage, target_is_directory=True)
            report = audit_host_capacity(
                [storage, linked, storage, "relative/path"],
                min_free_bytes=0, min_available_memory_bytes=0,
                meminfo_path=self._meminfo(root),
            )
        self.assertFalse(report["ready"])
        self.assertEqual(sum(not item["ok"] for item in report["storage"]), 3)

    def test_rejects_symlink_in_parent_component(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            actual = root / "actual"
            actual.mkdir()
            storage = actual / "storage"
            storage.mkdir()
            linked_parent = root / "linked-parent"
            linked_parent.symlink_to(actual, target_is_directory=True)
            report = audit_host_capacity(
                [linked_parent / "storage"], min_free_bytes=0,
                min_available_memory_bytes=0, meminfo_path=self._meminfo(root),
            )
        self.assertFalse(report["ready"])
        self.assertFalse(report["storage"][0]["ok"])

    def test_rejects_invalid_thresholds_and_empty_path_list(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            meminfo = self._meminfo(root)
            for value in (-1, True, 1.5):
                with self.subTest(value=value):
                    with self.assertRaises(ValueError):
                        audit_host_capacity(["/"], min_free_bytes=value, meminfo_path=meminfo)
            with self.assertRaisesRegex(ValueError, "At least one"):
                audit_host_capacity([], meminfo_path=meminfo)

    def test_memavailable_parser_requires_valid_kilobytes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            meminfo = self._meminfo(root, "MemAvailable: 12 MB\\n")
            with self.assertRaisesRegex(ValueError, "missing or malformed"):
                available_memory_bytes(meminfo)

    def test_cli_human_and_json_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            storage = root / "storage"
            storage.mkdir()
            meminfo = self._meminfo(root)
            for extra, expected in (([], "RF983 CLOUD host capacity: READY"),
                                    (["--json"], '"ready": true')):
                output = StringIO()
                argv = ["host_capacity_audit.py", "--path", str(storage),
                        "--min-free-bytes", "0", "--min-available-memory-bytes", "0",
                        "--meminfo", str(meminfo), *extra]
                with patch("sys.argv", argv), redirect_stdout(output):
                    self.assertEqual(main(), 0)
                if extra:
                    self.assertIn(expected, output.getvalue())
                    self.assertTrue(json.loads(output.getvalue())["ready"])
                else:
                    self.assertIn(expected, output.getvalue())


if __name__ == "__main__":
    unittest.main()
