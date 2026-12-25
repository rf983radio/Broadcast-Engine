import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cloud_egress_readiness import (
    build_cloud_egress_readiness_report, read_sample_state,
)


class CloudEgressReadinessTests(unittest.TestCase):
    def setUp(self):
        self.previous = {"schema_version": 1, "interface": "eth0",
                         "tx_bytes": 1_000_000, "sampled_at": 100.0}

    def build(self, **overrides):
        values = dict(interface="eth0", tx_bytes=2_000_000, sampled_at=200.0,
                      previous_state=self.previous, usable_uplink_kbps=5000.0,
                      stream_bitrate_kbps=128, target_listeners=25)
        values.update(overrides)
        return build_cloud_egress_readiness_report(**values)

    def test_recent_measurement_and_capacity_can_pass(self):
        report = self.build()
        self.assertTrue(report["ready"])
        self.assertEqual(report["interface_egress"]["status"], "measured")
        self.assertEqual(report["interface_egress"]["interval"]["average_egress_kbps"], 80.0)
        self.assertEqual(report["listener_capacity"]["estimate"]["maximum_safe_listeners"], 29)

    def test_first_sample_baseline_blocks_readiness(self):
        report = self.build(previous_state=None)
        self.assertFalse(report["ready"])
        self.assertEqual(report["interface_egress"]["status"], "baseline")
        self.assertFalse(report["checks"][0]["ok"])

    def test_counter_reset_blocks_readiness(self):
        report = self.build(tx_bytes=10)
        self.assertFalse(report["ready"])
        self.assertEqual(report["interface_egress"]["status"], "counter_reset")

    def test_stale_sample_interval_blocks_readiness(self):
        report = self.build(sampled_at=2000.0)
        self.assertFalse(report["ready"])
        self.assertFalse(report["checks"][0]["ok"])

    def test_unrounded_interval_cannot_cross_freshness_limit(self):
        report = self.build(sampled_at=1000.0004)
        self.assertEqual(report["interface_egress"]["interval"]["elapsed_seconds"], 900.0)
        self.assertFalse(report["checks"][0]["ok"])

    def test_capacity_shortfall_blocks_readiness(self):
        report = self.build(usable_uplink_kbps=1000.0, target_listeners=25)
        self.assertFalse(report["ready"])
        self.assertFalse(report["checks"][-1]["ok"])

    def test_interface_mismatch_fails_closed(self):
        with self.assertRaises(ValueError):
            self.build(previous_state={**self.previous, "interface": "eth1"})

    def test_invalid_sample_window_rejected(self):
        with self.assertRaises(ValueError):
            self.build(max_sample_interval_seconds=0)

    def test_state_reader_rejects_corrupt_or_mismatched_state(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            path.write_text("{broken", encoding="utf-8")
            with self.assertRaises(ValueError):
                read_sample_state(path, "eth0")
            path.write_text('{"schema_version":1,"interface":"eth1","tx_bytes":1,"sampled_at":1}', encoding="utf-8")
            with self.assertRaises(ValueError):
                read_sample_state(path, "eth0")


if __name__ == "__main__":
    unittest.main()
