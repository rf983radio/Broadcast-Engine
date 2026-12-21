import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from launch_day_gate import validate_launch_report


NOW = datetime(2026, 12, 27, 10, 0, tzinfo=timezone.utc)


def section(ok=True, name="check"):
    return {
        "ok": ok,
        "decision": "GO" if ok else "NO_GO",
        "summary": {"passed": 1 if ok else 0, "failed": 0 if ok else 1, "total": 1},
        "checks": [{"name": name, "ok": ok, "detail": "test"}],
    }


def launch_report(generated=None, website=True, operational=True):
    passed = int(website) + int(operational)
    return {
        "schema_version": 1,
        "generated_at": (generated or NOW - timedelta(minutes=5)).isoformat(),
        "decision": "GO" if passed == 2 else "NO_GO",
        "ok": passed == 2,
        "summary": {"passed": passed, "failed": 2 - passed, "total": 2},
        "checks": [
            {"name": "deployed_website", "ok": website, "detail": "website"},
            {"name": "full_operational_acceptance", "ok": operational, "detail": "operations"},
        ],
        "website_deployment": section(website, "website_resource_integrity"),
        "operational_acceptance": section(operational, "public_stream_release_gate"),
    }


class LaunchDayGateTests(unittest.TestCase):
    def test_fresh_consistent_go_passes(self):
        result = validate_launch_report(launch_report(), now=NOW)
        self.assertEqual(result["decision"], "GO")
        self.assertEqual(result["evidence_age_seconds"], 300)

    def test_stale_report_fails(self):
        old = NOW - timedelta(hours=3)
        with self.assertRaisesRegex(ValueError, "stale"):
            validate_launch_report(launch_report(old), now=NOW)

    def test_future_report_beyond_tolerance_fails(self):
        future = NOW + timedelta(minutes=2)
        with self.assertRaisesRegex(ValueError, "future"):
            validate_launch_report(launch_report(future), now=NOW)

    def test_naive_timestamp_fails(self):
        report = launch_report()
        report["generated_at"] = "2026-12-27T09:55:00"
        with self.assertRaisesRegex(ValueError, "timezone"):
            validate_launch_report(report, now=NOW)

    def test_operational_no_go_remains_no_go(self):
        result = validate_launch_report(launch_report(operational=False), now=NOW)
        self.assertEqual(result["decision"], "NO_GO")

    def test_skipped_operational_gate_cannot_pass(self):
        report = launch_report(operational=False)
        report["operational_acceptance"]["skipped"] = True
        result = validate_launch_report(report, now=NOW)
        self.assertEqual(result["decision"], "NO_GO")

    def test_contradictory_top_level_summary_fails(self):
        report = launch_report()
        report["summary"]["failed"] = 1
        with self.assertRaisesRegex(ValueError, "contradicts"):
            validate_launch_report(report, now=NOW)

    def test_detail_report_must_match_top_level(self):
        report = launch_report()
        report["website_deployment"] = section(False, "website_resource_integrity")
        with self.assertRaisesRegex(ValueError, "contradict"):
            validate_launch_report(report, now=NOW)

    def test_duplicate_and_unexpected_top_level_checks_fail(self):
        report = launch_report()
        report["checks"][1]["name"] = "deployed_website"
        with self.assertRaisesRegex(ValueError, "unexpected or duplicated"):
            validate_launch_report(report, now=NOW)

    def test_private_paths_are_never_copied(self):
        report = launch_report()
        report["evidence_directory"] = "/private/rf983/path"
        result = validate_launch_report(report, now=NOW)
        self.assertNotIn("/private/rf983/path", str(result))

    def test_age_policy_bounds_are_enforced(self):
        with self.assertRaisesRegex(ValueError, "between"):
            validate_launch_report(launch_report(), now=NOW, max_age_seconds=30)


if __name__ == "__main__":
    unittest.main()
