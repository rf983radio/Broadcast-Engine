import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stream_capacity_audit import audit_stream_capacity

class StreamCapacityAuditTests(unittest.TestCase):
    def test_calculates_safe_listener_limit_with_overhead_and_reserve(self):
        report = audit_stream_capacity(stream_bitrate_kbps=128, target_listeners=25,
            usable_uplink_kbps=5000, protocol_overhead_percent=5, reserve_percent=20)
        self.assertTrue(report["ready"])
        self.assertEqual(report["estimate"]["maximum_safe_listeners"], 29)
        self.assertEqual(report["estimate"]["reserved_uplink_kbps"], 4000.0)
        self.assertEqual(report["estimate"]["estimated_egress_per_listener_kbps"], 134.4)

    def test_capacity_shortfall_blocks_target(self):
        report = audit_stream_capacity(stream_bitrate_kbps=128, target_listeners=25,
                                       usable_uplink_kbps=1000)
        self.assertFalse(report["ready"])
        self.assertEqual(report["estimate"]["maximum_safe_listeners"], 5)

    def test_missing_measured_uplink_never_certifies_capacity(self):
        report = audit_stream_capacity(target_listeners=1)
        self.assertFalse(report["ready"])
        self.assertIsNone(report["estimate"]["maximum_safe_listeners"])
        self.assertIsNone(report["estimate"]["estimated_target_utilization_percent"])

    def test_invalid_numeric_inputs_are_rejected(self):
        for kwargs in ({"stream_bitrate_kbps": 0}, {"target_listeners": 0},
                       {"usable_uplink_kbps": 0}, {"usable_uplink_kbps": float("nan")},
                       {"protocol_overhead_percent": 100}, {"reserve_percent": -1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                audit_stream_capacity(**kwargs)

    def test_booleans_are_not_accepted_as_numeric_values(self):
        with self.assertRaises(ValueError):
            audit_stream_capacity(stream_bitrate_kbps=True)
        with self.assertRaises(ValueError):
            audit_stream_capacity(usable_uplink_kbps=True)

    def test_exact_capacity_boundary_passes(self):
        report = audit_stream_capacity(stream_bitrate_kbps=100, target_listeners=10,
                                       usable_uplink_kbps=1312.5)
        self.assertTrue(report["ready"])
        self.assertEqual(report["estimate"]["maximum_safe_listeners"], 10)

if __name__ == "__main__":
    unittest.main()
