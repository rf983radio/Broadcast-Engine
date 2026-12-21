import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from network_egress_monitor import (
    build_egress_report, load_state, read_tx_bytes, save_state, validate_interface,
)


class NetworkEgressMonitorTests(unittest.TestCase):
    def test_first_sample_creates_baseline_without_claiming_usage_rate(self):
        report, state = build_egress_report(interface="eth0", tx_bytes=1000, sampled_at=100)
        self.assertEqual(report["status"], "baseline")
        self.assertIsNone(report["interval"]["average_egress_kbps"])
        self.assertIsNone(report["projection"]["thirty_day_egress_gb"])
        self.assertEqual(state["tx_bytes"], 1000)

    def test_second_sample_calculates_rate_and_thirty_day_projection(self):
        report, _ = build_egress_report(
            interface="eth0", tx_bytes=1_000_000, sampled_at=1100,
            previous_state={"interface": "eth0", "tx_bytes": 0, "sampled_at": 100},
        )
        self.assertEqual(report["status"], "measured")
        self.assertEqual(report["interval"]["transmitted_bytes"], 1_000_000)
        self.assertEqual(report["interval"]["average_egress_kbps"], 8.0)
        self.assertAlmostEqual(report["projection"]["thirty_day_egress_gb"], 2.592, places=3)

    def test_budget_threshold_warns_without_claiming_billing_usage(self):
        report, _ = build_egress_report(
            interface="eth0", tx_bytes=1_000_000, sampled_at=1100,
            previous_state={"interface": "eth0", "tx_bytes": 0, "sampled_at": 100},
            monthly_budget_gb=2, warning_threshold_percent=80,
        )
        self.assertTrue(report["projection"]["budget_warning"])

    def test_counter_reset_requires_new_baseline(self):
        report, _ = build_egress_report(
            interface="eth0", tx_bytes=50, sampled_at=200,
            previous_state={"interface": "eth0", "tx_bytes": 500, "sampled_at": 100},
        )
        self.assertEqual(report["status"], "counter_reset")
        self.assertIsNone(report["interval"]["transmitted_bytes"])
        self.assertIsNone(report["projection"]["thirty_day_egress_gb"])

    def test_rejects_state_interface_mismatch_and_nonmonotonic_time(self):
        with self.assertRaises(ValueError):
            build_egress_report(interface="eth1", tx_bytes=5, sampled_at=200,
                previous_state={"interface": "eth0", "tx_bytes": 1, "sampled_at": 100})
        with self.assertRaises(ValueError):
            build_egress_report(interface="eth0", tx_bytes=5, sampled_at=100,
                previous_state={"interface": "eth0", "tx_bytes": 1, "sampled_at": 100})

    def test_rejects_invalid_inputs_and_interface_traversal(self):
        for interface in ("", ".", "..", "../eth0", "eth0/../../tmp", "bad name"):
            with self.subTest(interface=interface), self.assertRaises(ValueError):
                validate_interface(interface)
        for kwargs in ({"tx_bytes": -1}, {"sampled_at": float("nan")},
                       {"monthly_budget_gb": 0}, {"warning_threshold_percent": 0}):
            args = {"interface": "eth0", "tx_bytes": 1, "sampled_at": 100}
            args.update(kwargs)
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                build_egress_report(**args)

    def test_sysfs_reader_and_atomic_state_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            counter = root / "eth0" / "statistics" / "tx_bytes"
            counter.parent.mkdir(parents=True)
            counter.write_text("12345\n", encoding="ascii")
            self.assertEqual(read_tx_bytes("eth0", root), 12345)
            state_path = root / "state" / "egress.json"
            state = {"schema_version": 1, "interface": "eth0", "tx_bytes": 12345, "sampled_at": 100}
            save_state(state_path, state)
            self.assertEqual(load_state(state_path), state)
            self.assertEqual(state_path.stat().st_mode & 0o777, 0o600)

    def test_corrupt_state_is_not_silently_reset(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            path.write_text("{broken", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_state(path)


if __name__ == "__main__":
    unittest.main()
