"""Matrix coverage for malformed and skipped detailed launch evidence markers."""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from launch_day_gate import REQUIRED_SECTION_CHECKS, validate_launch_report


NOW = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)
GATES = {
    "website_deployment": "deployed_website",
    "public_website_live": "public_website_live_reachability",
    "public_live_api": "public_live_api_contract",
    "public_content_feeds": "public_schedule_and_malayalam_news",
    "operational_acceptance": "full_operational_acceptance",
}

OPERATIONAL_ARTIFACTS = (
    "host_clock_sync",
    "readiness",
    "runtime_rights_acceptance",
    "backup_freshness",
    "state_recovery_drill",
    "media_recovery_drill",
    "audit_integrity",
    "incident_sources",
    "public_audio_watchdog",
    "public_stream_acceptance",
)


def _section(section_name):
    checks = [
        {"name": name, "ok": True, "detail": "matrix fixture passed"}
        for name in REQUIRED_SECTION_CHECKS[section_name]
    ]
    report = {
        "ok": True,
        "decision": "GO",
        "summary": {"passed": len(checks), "failed": 0, "total": len(checks)},
        "checked_at": (NOW - timedelta(minutes=5)).isoformat(),
        "checks": checks,
    }
    if section_name == "operational_acceptance":
        report["artifacts"] = [
            {"name": name, "bytes": 32, "sha256": "a" * 64}
            for name in OPERATIONAL_ARTIFACTS
        ]
    return report


def _report():
    names = list(GATES.values())
    return {
        "schema_version": 2,
        "generated_at": (NOW - timedelta(minutes=5)).isoformat(),
        "decision": "GO",
        "ok": True,
        "summary": {"passed": 5, "failed": 0, "total": 5},
        "checks": [
            {"name": name, "ok": True, "detail": "matrix fixture passed"}
            for name in names
        ],
        **{name: _section(name) for name in GATES},
    }


class LaunchDaySkipMarkerMatrixTests(unittest.TestCase):
    def test_invalid_skip_marker_types_are_rejected_for_every_gate(self):
        for section_name in GATES:
            for value in ("false", 0, 1, None, [], {}):
                with self.subTest(section=section_name, value=value):
                    report = _report()
                    report[section_name]["skipped"] = value
                    with self.assertRaisesRegex(
                        ValueError, "skipped marker must be boolean"
                    ):
                        validate_launch_report(report, now=NOW)

    def test_skipped_gate_is_no_go_for_every_detailed_gate(self):
        for section_name, check_name in GATES.items():
            with self.subTest(section=section_name):
                report = _report()
                report[section_name]["skipped"] = True
                report[section_name]["ok"] = False
                report[section_name]["decision"] = "NO_GO"
                for item in report[section_name]["checks"]:
                    item["ok"] = False
                report[section_name]["summary"] = {
                    "passed": 0,
                    "failed": len(report[section_name]["checks"]),
                    "total": len(report[section_name]["checks"]),
                }
                for check in report["checks"]:
                    if check["name"] == check_name:
                        check["ok"] = False
                report["ok"] = False
                report["decision"] = "NO_GO"
                report["summary"] = {"passed": 4, "failed": 1, "total": 5}
                result = validate_launch_report(report, now=NOW)
                self.assertEqual(result["decision"], "NO_GO")
                self.assertFalse(result["ok"])

    def test_explicit_false_skip_marker_preserves_valid_go(self):
        for section_name in GATES:
            with self.subTest(section=section_name):
                report = _report()
                report[section_name]["skipped"] = False
                result = validate_launch_report(report, now=NOW)
                self.assertEqual(result["decision"], "GO")
                self.assertTrue(result["ok"])

    def test_missing_required_probe_cannot_be_hidden_by_green_section(self):
        for section_name, required_names in REQUIRED_SECTION_CHECKS.items():
            with self.subTest(section=section_name):
                report = _report()
                missing_name = sorted(required_names)[0]
                report[section_name]["checks"] = [
                    item for item in report[section_name]["checks"]
                    if item["name"] != missing_name
                ]
                remaining = report[section_name]["checks"]
                report[section_name]["summary"] = {
                    "passed": len(remaining), "failed": 0, "total": len(remaining)
                }
                with self.assertRaisesRegex(ValueError, "missing required acceptance checks"):
                    validate_launch_report(report, now=NOW)
