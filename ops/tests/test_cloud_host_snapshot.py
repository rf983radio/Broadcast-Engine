import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cloud_host_snapshot import collect_snapshot, read_memory, read_network, service_state, write_snapshot


class CloudHostSnapshotTests(unittest.TestCase):
    def fixtures(self, root):
        (root / "net").mkdir()
        (root / "meminfo").write_text(
            "MemTotal: 100000 kB\nMemAvailable: 20000 kB\n", encoding="utf-8"
        )
        (root / "loadavg").write_text("0.10 0.20 0.30 1/100 123\n", encoding="utf-8")
        (root / "stat").write_text("cpu 10 2 3 40 5 6 7 8 0 0\n", encoding="utf-8")
        (root / "net" / "dev").write_text(
            "Inter-| Receive | Transmit\n"
            " face |bytes packets errs drop fifo frame compressed multicast|"
            "bytes packets errs drop fifo colls carrier compressed\n"
            " lo: 100 2 0 0 0 0 0 0 200 3 0 0 0 0 0 0\n"
            " eth0: 300 4 0 0 0 0 0 0 400 5 0 0 0 0 0 0\n",
            encoding="utf-8",
        )

    def test_memory_uses_memavailable_and_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.fixtures(root)
            result = read_memory(root)
        self.assertTrue(result["available"])
        self.assertEqual(result["total_bytes"], 102400000)
        self.assertEqual(result["available_bytes"], 20480000)
        self.assertEqual(result["used_percent"], 80.0)

    def test_network_counters_do_not_expose_addresses(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.fixtures(root)
            result = read_network(root)
        self.assertEqual(result["interfaces"]["eth0"]["rx_bytes"], 300)
        self.assertEqual(result["interfaces"]["eth0"]["tx_bytes"], 400)
        self.assertNotIn("address", json.dumps(result).lower())

    def test_service_state_is_bounded_and_normalized(self):
        def run(*args, **kwargs):
            self.assertEqual(kwargs["timeout"], 3)
            return SimpleNamespace(stdout="active\n", returncode=0)
        self.assertEqual(service_state("nginx.service", run=run), "active")

    def test_service_command_failure_is_unknown(self):
        def run(*args, **kwargs):
            raise OSError("systemctl unavailable")
        self.assertEqual(service_state("nginx.service", run=run), "unknown")

    def test_snapshot_reports_resource_and_service_warnings(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.fixtures(root)
            (root / "meminfo").write_text(
                "MemTotal: 100000 kB\nMemAvailable: 5000 kB\n", encoding="utf-8"
            )
            disk = Path(folder) / "disk"
            disk.mkdir()
            calls = []
            def run(command, **kwargs):
                calls.append(command)
                return SimpleNamespace(stdout="active", returncode=0)
            snapshot = collect_snapshot(
                proc_root=root, disk_path=disk, services=("nginx.service",),
                run=run, now=datetime(2026, 12, 20, tzinfo=timezone.utc),
            )
        self.assertEqual(snapshot["schema_version"], 1)
        self.assertEqual(snapshot["cpu"]["load_1m_5m_15m"], [0.1, 0.2, 0.3])
        self.assertEqual(snapshot["cpu"]["counters"]["time_counters"], [10, 2, 3, 40, 5, 6, 7, 8, 0, 0])
        self.assertEqual(snapshot["services"]["nginx.service"], "active")
        self.assertEqual(calls[0][0], "systemctl")
        self.assertIn("memory_usage_high", snapshot["warnings"])
        self.assertNotIn("service_state_problem", snapshot["warnings"])

    def test_snapshot_fails_closed_for_missing_proc_metrics(self):
        with tempfile.TemporaryDirectory() as folder:
            snapshot = collect_snapshot(
                proc_root=Path(folder) / "missing",
                disk_path=Path(folder) / "missing-disk",
                services=(), run=Mock(),
            )
        self.assertIn("memory_metrics_unavailable", snapshot["warnings"])
        self.assertIn("disk_metrics_unavailable", snapshot["warnings"])
        self.assertIn("network_metrics_unavailable", snapshot["warnings"])

    def test_write_snapshot_is_private_and_valid_json(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "private" / "snapshot.json"
            write_snapshot(path, {"ok": True})
            self.assertEqual(json.loads(path.read_text()), {"ok": True})
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
