"""Matrix coverage for malformed and skipped detailed launch evidence markers."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from launch_day_gate import validate_launch_report


NOW = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)
GATES = {
    "website_deployment": "deployed_website",
    "public_website_live": "public_website_live_reachability",
    "public_live_api": "public_live_api_contract",
    "public_content_feeds": "public_schedule_and_malayalam_news",
    "operational_acceptance": "full_operational_acceptance",
}


def _section():
    return {
        "ok": True,
        "decision": "GO",
        "summary": {"passed": 1, "failed": 0, "total": 1},
        "checked_at": (NOW - timedelta(minutes=5)).isoformat(),
        "checks": [{"name": "matrix_check", "ok": True}],
    }


def _report():
    names = list(GATES.values())
    return {
        "schema_version": 2,
        "generated_at": (NOW - timedelta(minutes=5)).isoformat(),
        "decision": "GO",
        "ok": True,
        "summary": {"passed": 5, "failed": 0, "total": 5},
        "checks": [{"name": name, "ok": True} for name in names],
        **{name: _section() for name in GATES},
    }


class LaunchDaySkipMarkerMatrixTests:
    def test_invalid_skip_marker_types_are_rejected_for_every_gate(self):
        for section_name in GATES:
            for value in ("false", 0, 1, None, [], {}):
                with self.subTest(section=section_name, value=value):
                    report = _report()
                    report[section_name]["skipped"] = value
                    try:
                        validate_launch_report(report, now=NOW)
                    except ValueError as exc:
                        assert "skipped marker must be boolean" in str(exc)
                    else:
                        raise AssertionError(
                            f"{section_name} accepted malformed skipped={value!r}"
                        )

    def test_skipped_gate_is_no_go_for_every_detailed_gate(self):
        for section_name, check_name in GATES.items():
            with self.subTest(section=section_name):
                report = _report()
                report[section_name]["skipped"] = True
                for check in report["checks"]:
                    if check["name"] == check_name:
                        check["ok"] = False
                report["ok"] = False
                report["decision"] = "NO_GO"
                report["summary"] = {"passed": 4, "failed": 1, "total": 5}
                result = validate_launch_report(report, now=NOW)
                assert result["decision"] == "NO_GO"
                assert result["ok"] is False

    def test_explicit_false_skip_marker_preserves_valid_go(self):
        for section_name in GATES:
            with self.subTest(section=section_name):
                report = _report()
                report[section_name]["skipped"] = False
                result = validate_launch_report(report, now=NOW)
                assert result["decision"] == "GO"
                assert result["ok"] is True


# unittest discovers only TestCase subclasses; keep the suite portable.
try:
    import unittest
    LaunchDaySkipMarkerMatrixTests = type(
        "LaunchDaySkipMarkerMatrixTests",
        (unittest.TestCase,),
        {
            name: value
            for name, value in LaunchDaySkipMarkerMatrixTests.__dict__.items()
            if name.startswith("test_")
        },
    )
except ImportError:  # pragma: no cover - Python always ships unittest
    pass
