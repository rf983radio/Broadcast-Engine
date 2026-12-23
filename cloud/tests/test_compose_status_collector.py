import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from cloud.ops.refresh_compose_status import collect, write_snapshot


class ComposeSnapshotCollectorTests(unittest.TestCase):
    def test_collect_allowlists_services_and_redacts_runtime_details(self):
        rows = [
            {"Service": name, "State": "running", "Health": "healthy",
             "Name": "sensitive-container-name", "Publishers": [{"URL": "private-host"}]}
            for name in ("database", "redis", "nextcloud", "cron")
        ]
        runner = Mock(return_value=Mock(returncode=0, stdout="\n".join(map(json.dumps, rows))))
        with tempfile.TemporaryDirectory() as folder:
            result = collect("docker", Path(folder) / "cloud.env", runner=runner)
        self.assertEqual(set(result["services"]), {"database", "redis", "nextcloud", "cron"})
        self.assertNotIn("sensitive-container-name", json.dumps(result))
        self.assertNotIn("private-host", json.dumps(result))

    def test_collect_rejects_duplicate_or_unexpected_service(self):
        for rows in (
            [{"Service": "redis", "State": "running"}, {"Service": "redis", "State": "running"}],
            [{"Service": "unexpected", "State": "running"}],
        ):
            runner = Mock(return_value=Mock(returncode=0, stdout="\n".join(map(json.dumps, rows))))
            with self.subTest(rows=rows), tempfile.TemporaryDirectory() as folder:
                with self.assertRaises(ValueError):
                    collect("docker", Path(folder) / "cloud.env", runner=runner)

    def test_collect_fails_closed_on_command_failure_and_timeout(self):
        for runner in (
            Mock(return_value=Mock(returncode=1, stdout="")),
            Mock(side_effect=__import__("subprocess").TimeoutExpired("docker", 10)),
        ):
            with self.subTest(runner=runner), tempfile.TemporaryDirectory() as folder:
                with self.assertRaises((RuntimeError, __import__("subprocess").TimeoutExpired)):
                    collect("docker", Path(folder) / "cloud.env", runner=runner)

    def test_write_snapshot_is_atomic_private_and_replaces_old_state(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "run" / "compose.json"
            document = {"observed_at": "2026-12-23T00:00:00Z", "services": {"redis": {"state": "running", "health": "healthy"}}}
            write_snapshot(document, output)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), document)
            if os.name != "nt":
                self.assertEqual(output.stat().st_mode & 0o777, 0o640)
            updated = {"observed_at": "2026-12-23T00:01:00Z", "services": {}}
            write_snapshot(updated, output)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), updated)

    def test_write_snapshot_requires_absolute_path_and_safe_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                write_snapshot({}, Path("relative.json"))
            parent = Path(folder) / "broad"
            parent.mkdir(mode=0o777)
            if os.name != "nt":
                parent.chmod(0o777)
                with self.assertRaises(RuntimeError):
                    write_snapshot({}, parent / "snapshot.json")

    def test_write_snapshot_rejects_oversized_document(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                write_snapshot({"data": "x" * (64 * 1024)}, Path(folder) / "snapshot.json")


if __name__ == "__main__":
    unittest.main()

