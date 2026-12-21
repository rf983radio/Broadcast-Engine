import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cloud_runtime_audit import audit_cloud_runtime


class CloudRuntimeAuditTests(unittest.TestCase):
    NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)

    def fixtures(self, folder):
        root = Path(folder)
        snapshot = root / "snapshot.json"
        egress = root / "egress.json"
        snapshot.write_text(json.dumps({
            "schema_version": 1,
            "checked_at": "2026-12-21T11:55:00+00:00",
            "memory": {"available": True, "used_percent": 60.0},
            "disk": {"available": True, "used_percent": 50.0},
            "services": {
                "nginx.service": "active",
                "icecast2.service": "active",
                "rf983-control.service": "active",
                "rf983-playout.service": "active",
                "rf983-monitor.service": "active",
                "rf983-watchdog.service": "active",
            },
        }), encoding="utf-8")
        egress.write_text(json.dumps({
            "schema_version": 1, "interface": "eth0",
            "tx_bytes": 123456, "sampled_at": self.NOW.timestamp() - 300,
        }), encoding="utf-8")
        snapshot.chmod(0o600)
        egress.chmod(0o600)
        return snapshot, egress

    def audit(self, snapshot, egress, **kwargs):
        return audit_cloud_runtime(
            snapshot_file=snapshot, egress_state_file=egress,
            interface="eth0", now=self.NOW, **kwargs,
        )

    def test_fresh_healthy_host_and_egress_are_ready(self):
        with tempfile.TemporaryDirectory() as folder:
            snapshot, egress = self.fixtures(folder)
            report = self.audit(snapshot, egress)
        self.assertTrue(report["ready"])
        self.assertEqual(report["failed"], 0)
        self.assertGreater(report["passed"], 10)

    def test_stale_host_snapshot_blocks_readiness(self):
        with tempfile.TemporaryDirectory() as folder:
            snapshot, egress = self.fixtures(folder)
            data = json.loads(snapshot.read_text())
            data["checked_at"] = "2026-12-21T10:00:00+00:00"
            snapshot.write_text(json.dumps(data))
            report = self.audit(snapshot, egress)
        self.assertFalse(report["ready"])
        self.assertIn("host_snapshot_freshness", [x["name"] for x in report["checks"]])

    def test_future_timestamp_beyond_tolerance_blocks(self):
        with tempfile.TemporaryDirectory() as folder:
            snapshot, egress = self.fixtures(folder)
            data = json.loads(snapshot.read_text())
            data["checked_at"] = "2026-12-21T12:02:00+00:00"
            snapshot.write_text(json.dumps(data))
            report = self.audit(snapshot, egress)
        self.assertFalse(report["ready"])

    def test_high_memory_or_disk_usage_blocks(self):
        for key, value in (("memory", 95.0), ("disk", 90.0)):
            with self.subTest(metric=key), tempfile.TemporaryDirectory() as folder:
                snapshot, egress = self.fixtures(folder)
                data = json.loads(snapshot.read_text())
                data[key]["used_percent"] = value
                snapshot.write_text(json.dumps(data))
                report = self.audit(snapshot, egress)
                self.assertFalse(report["ready"])

    def test_missing_resource_metric_blocks(self):
        with tempfile.TemporaryDirectory() as folder:
            snapshot, egress = self.fixtures(folder)
            data = json.loads(snapshot.read_text())
            data["memory"]["available"] = False
            snapshot.write_text(json.dumps(data))
            report = self.audit(snapshot, egress)
        self.assertFalse(report["ready"])

    def test_non_finite_resource_metric_blocks_without_crashing(self):
        with tempfile.TemporaryDirectory() as folder:
            snapshot, egress = self.fixtures(folder)
            data = json.loads(snapshot.read_text())
            data["memory"]["used_percent"] = float("nan")
            snapshot.write_text(json.dumps(data))
            report = self.audit(snapshot, egress)
        self.assertFalse(report["ready"])

    def test_inactive_required_service_blocks(self):
        with tempfile.TemporaryDirectory() as folder:
            snapshot, egress = self.fixtures(folder)
            data = json.loads(snapshot.read_text())
            data["services"]["icecast2.service"] = "inactive"
            snapshot.write_text(json.dumps(data))
            report = self.audit(snapshot, egress)
        self.assertFalse(report["ready"])

    def test_stale_egress_state_blocks(self):
        with tempfile.TemporaryDirectory() as folder:
            snapshot, egress = self.fixtures(folder)
            data = json.loads(egress.read_text())
            data["sampled_at"] = self.NOW.timestamp() - 7200
            egress.write_text(json.dumps(data))
            report = self.audit(snapshot, egress)
        self.assertFalse(report["ready"])

    def test_interface_mismatch_blocks(self):
        with tempfile.TemporaryDirectory() as folder:
            snapshot, egress = self.fixtures(folder)
            data = json.loads(egress.read_text())
            data["interface"] = "eth1"
            egress.write_text(json.dumps(data))
            report = self.audit(snapshot, egress)
        self.assertFalse(report["ready"])

    def test_corrupt_or_missing_telemetry_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            snapshot, egress = self.fixtures(folder)
            egress.write_text("{broken", encoding="utf-8")
            report = self.audit(snapshot, egress)
        self.assertFalse(report["ready"])

    def test_symlink_telemetry_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            snapshot, egress = self.fixtures(folder)
            target = Path(folder) / "real.json"
            target.write_text(snapshot.read_text(), encoding="utf-8")
            snapshot.unlink()
            snapshot.symlink_to(target)
            report = self.audit(snapshot, egress)
        self.assertFalse(report["ready"])

    def test_invalid_configuration_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            snapshot, egress = self.fixtures(folder)
            for values in (
                {"interface": "../eth0"},
                {"max_snapshot_age_seconds": 0},
                {"max_egress_age_seconds": -1},
                {"max_memory_percent": 101},
                {"max_disk_percent": 0},
            ):
                with self.subTest(values=values), self.assertRaises(ValueError):
                    arguments = {
                        "snapshot_file": snapshot, "egress_state_file": egress,
                        "interface": "eth0", "now": self.NOW,
                    }
                    arguments.update(values)
                    audit_cloud_runtime(**arguments)

    def test_naive_now_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            snapshot, egress = self.fixtures(folder)
            with self.assertRaises(ValueError):
                audit_cloud_runtime(
                    snapshot_file=snapshot, egress_state_file=egress,
                    interface="eth0", now=datetime(2026, 12, 21),
                )


    def test_group_or_world_readable_telemetry_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            snapshot, egress = self.fixtures(folder)
            snapshot.chmod(0o644)
            report = self.audit(snapshot, egress)
        self.assertFalse(report["ready"])
        self.assertIn("host_snapshot_file", [x["name"] for x in report["checks"]])


if __name__ == "__main__":
    unittest.main()
