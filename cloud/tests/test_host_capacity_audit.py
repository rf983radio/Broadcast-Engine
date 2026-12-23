import os
from pathlib import Path
import tempfile
import unittest

from cloud.ops.host_capacity_audit import audit_host_capacity, available_memory_bytes


class HostCapacityAuditTests(unittest.TestCase):
    def _meminfo(self, folder: Path, value: str = "MemAvailable: 2048 kB\n") -> Path:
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
                meminfo_path=self._meminfo(root, "MemFree: 200 kB\n"),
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
            meminfo = self._meminfo(root, "MemAvailable: 12 MB\n")
            with self.assertRaisesRegex(ValueError, "missing or malformed"):
                available_memory_bytes(meminfo)


if __name__ == "__main__":
    unittest.main()
