import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from launch_day_gate import MAX_REPORT_BYTES, REQUIRED_SECTION_CHECKS, _read_report, validate_launch_report


NOW = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)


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


def section(ok=True, names=("check",)):
    if isinstance(names, str):
        names = (names,)
    checks = [{"name": name, "ok": ok, "detail": "test"} for name in names]
    passed = sum(item["ok"] for item in checks)
    report = {
        "ok": ok,
        "decision": "GO" if ok else "NO_GO",
        "summary": {"passed": passed, "failed": len(checks) - passed, "total": len(checks)},
        "checked_at": (NOW - timedelta(minutes=5)).isoformat(),
        "checks": checks,
    }
    if tuple(names) == tuple(REQUIRED_SECTION_CHECKS["operational_acceptance"]):
        report["artifacts"] = [
            {"name": name, "bytes": 32, "sha256": "a" * 64}
            for name in OPERATIONAL_ARTIFACTS
        ]
    return report


def launch_report(generated=None, website=True, live=True, operational=True,
                  api=True, content=True):
    passed = sum((website, live, api, content, operational))
    return {
        "schema_version": 2,
        "generated_at": (generated or NOW - timedelta(minutes=5)).isoformat(),
        "decision": "GO" if passed == 5 else "NO_GO",
        "ok": passed == 5,
        "summary": {"passed": passed, "failed": 5 - passed, "total": 5},
        "checks": [
            {"name": "deployed_website", "ok": website, "detail": "website"},
            {"name": "public_website_live_reachability", "ok": live, "detail": "live website"},
            {"name": "public_live_api_contract", "ok": api, "detail": "public API"},
            {"name": "public_schedule_and_malayalam_news", "ok": content, "detail": "public content"},
            {"name": "full_operational_acceptance", "ok": operational, "detail": "operations"},
        ],
        "website_deployment": section(website, REQUIRED_SECTION_CHECKS["website_deployment"]),
        "public_website_live": section(live, REQUIRED_SECTION_CHECKS["public_website_live"]),
        "public_live_api": section(api, REQUIRED_SECTION_CHECKS["public_live_api"]),
        "public_content_feeds": section(content, REQUIRED_SECTION_CHECKS["public_content_feeds"]),
        "operational_acceptance": section(operational, REQUIRED_SECTION_CHECKS["operational_acceptance"]),
    }


class LaunchDayGateTests(unittest.TestCase):
    def test_fresh_consistent_go_passes(self):
        result = validate_launch_report(launch_report(), now=NOW)
        self.assertEqual(result["decision"], "GO")
        self.assertEqual(result["evidence_age_seconds"], 300)

    def test_every_detailed_section_requires_its_concrete_acceptance_checks(self):
        for section_name, required_names in REQUIRED_SECTION_CHECKS.items():
            with self.subTest(section=section_name):
                report = launch_report()
                report[section_name]["checks"] = [
                    item for item in report[section_name]["checks"]
                    if item["name"] != next(iter(required_names))
                ]
                checks = report[section_name]["checks"]
                passed = sum(item["ok"] for item in checks)
                report[section_name]["summary"] = {
                    "passed": passed, "failed": len(checks) - passed, "total": len(checks)
                }
                with self.assertRaisesRegex(ValueError, "missing required acceptance checks"):
                    validate_launch_report(report, now=NOW)

    def test_operational_gate_requires_complete_artifact_manifest(self):
        mutations = ("missing", "empty", "zero_bytes", "bad_digest", "unexpected", "duplicate")
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                report = launch_report()
                artifacts = report["operational_acceptance"]["artifacts"]
                if mutation == "missing":
                    report["operational_acceptance"].pop("artifacts")
                elif mutation == "empty":
                    report["operational_acceptance"]["artifacts"] = []
                elif mutation == "zero_bytes":
                    artifacts[0]["bytes"] = 0
                elif mutation == "bad_digest":
                    artifacts[0]["sha256"] = "not-a-sha256"
                elif mutation == "unexpected":
                    artifacts[0]["name"] = "synthetic_green"
                else:
                    artifacts[1]["name"] = artifacts[0]["name"]
                with self.assertRaises(ValueError):
                    validate_launch_report(report, now=NOW)

    def test_single_green_operational_check_cannot_stand_in_for_full_acceptance(self):
        report = launch_report()
        report["operational_acceptance"] = section(True, ("public_stream_release_gate",))
        with self.assertRaisesRegex(ValueError, "missing required acceptance checks"):
            validate_launch_report(report, now=NOW)

    def test_stale_report_fails(self):
        old = NOW - timedelta(hours=3)
        with self.assertRaisesRegex(ValueError, "stale"):
            validate_launch_report(launch_report(old), now=NOW)

    def test_top_level_checks_reject_unknown_or_missing_fields(self):
        for mutation in ("extra", "missing_detail", "empty_detail", "wrong_type"):
            with self.subTest(mutation=mutation):
                report = launch_report()
                if mutation == "extra":
                    report["checks"][0]["unexpected"] = True
                elif mutation == "missing_detail":
                    report["checks"][0].pop("detail")
                elif mutation == "empty_detail":
                    report["checks"][0]["detail"] = " "
                else:
                    report["checks"][0]["ok"] = 1
                with self.assertRaisesRegex(ValueError, "check is malformed"):
                    validate_launch_report(report, now=NOW)

    def test_top_level_summary_rejects_unknown_or_missing_fields(self):
        for mutation in ("extra", "missing"):
            with self.subTest(mutation=mutation):
                report = launch_report()
                if mutation == "extra":
                    report["summary"]["unexpected"] = 0
                else:
                    report["summary"].pop("failed")
                with self.assertRaisesRegex(ValueError, "summary fields are invalid"):
                    validate_launch_report(report, now=NOW)

    def test_schema_version_must_be_an_integer(self):
        for value in (2.0, "2", True, None):
            with self.subTest(value=value):
                report = launch_report()
                report["schema_version"] = value
                with self.assertRaisesRegex(ValueError, "schema is unsupported"):
                    validate_launch_report(report, now=NOW)

    def test_each_detailed_gate_must_have_fresh_evidence(self):
        for section_name in (
            "website_deployment", "public_website_live", "public_live_api",
            "public_content_feeds", "operational_acceptance",
        ):
            with self.subTest(section=section_name):
                report = launch_report()
                report[section_name]["checked_at"] = (NOW - timedelta(hours=3)).isoformat()
                with self.assertRaisesRegex(ValueError, "evidence is stale"):
                    validate_launch_report(report, now=NOW)

    def test_detailed_evidence_cannot_postdate_report_generation(self):
        report = launch_report()
        generated = datetime.fromisoformat(report["generated_at"])
        report["public_live_api"]["checked_at"] = (generated + timedelta(minutes=2)).isoformat()
        with self.assertRaisesRegex(ValueError, "dated after report generation"):
            validate_launch_report(report, now=NOW)

    def test_each_detailed_gate_rejects_future_or_missing_timestamp(self):
        for value in (None, (NOW + timedelta(minutes=2)).isoformat()):
            with self.subTest(value=value):
                report = launch_report()
                if value is None:
                    report["public_live_api"].pop("checked_at")
                else:
                    report["public_live_api"]["checked_at"] = value
                with self.assertRaises(ValueError):
                    validate_launch_report(report, now=NOW)

    def test_future_report_beyond_tolerance_fails(self):
        future = NOW + timedelta(minutes=2)
        with self.assertRaisesRegex(ValueError, "future"):
            validate_launch_report(launch_report(future), now=NOW)

    def test_naive_timestamp_fails(self):
        report = launch_report()
        report["generated_at"] = "2026-12-26T09:55:00"
        with self.assertRaisesRegex(ValueError, "timezone"):
            validate_launch_report(report, now=NOW)

    def test_live_website_no_go_remains_no_go(self):
        result = validate_launch_report(launch_report(live=False), now=NOW)
        self.assertEqual(result["decision"], "NO_GO")

    def test_operational_no_go_remains_no_go(self):
        result = validate_launch_report(launch_report(operational=False), now=NOW)
        self.assertEqual(result["decision"], "NO_GO")

    def test_public_api_no_go_remains_no_go(self):
        result = validate_launch_report(launch_report(api=False), now=NOW)
        self.assertEqual(result["decision"], "NO_GO")

    def test_public_content_no_go_remains_no_go(self):
        result = validate_launch_report(launch_report(content=False), now=NOW)
        self.assertEqual(result["decision"], "NO_GO")

    def test_skipped_public_api_cannot_pass(self):
        report = launch_report()
        report["public_live_api"]["skipped"] = True
        with self.assertRaisesRegex(ValueError, "contradict"):
            validate_launch_report(report, now=NOW)

    def test_skipped_public_content_cannot_pass(self):
        report = launch_report()
        report["public_content_feeds"]["skipped"] = True
        with self.assertRaisesRegex(ValueError, "contradict"):
            validate_launch_report(report, now=NOW)

    def test_non_boolean_skipped_marker_is_rejected(self):
        for value in ("false", 0, 1, None, [], {}):
            with self.subTest(value=value):
                report = launch_report()
                report["public_live_api"]["skipped"] = value
                with self.assertRaisesRegex(ValueError, "skipped marker must be boolean"):
                    validate_launch_report(report, now=NOW)

    def test_skipped_gate_is_no_go_even_when_its_checks_are_green(self):
        report = launch_report(api=False)
        report["public_live_api"]["skipped"] = True
        result = validate_launch_report(report, now=NOW)
        self.assertEqual(result["decision"], "NO_GO")
        self.assertFalse(result["ok"])

    def test_public_api_detail_must_match_top_level(self):
        report = launch_report()
        report["public_live_api"] = section(False, REQUIRED_SECTION_CHECKS["public_live_api"])
        with self.assertRaisesRegex(ValueError, "contradict"):
            validate_launch_report(report, now=NOW)

    def test_public_content_detail_must_match_top_level(self):
        report = launch_report()
        report["public_content_feeds"] = section(False, REQUIRED_SECTION_CHECKS["public_content_feeds"])
        with self.assertRaisesRegex(ValueError, "contradict"):
            validate_launch_report(report, now=NOW)

    def test_skipped_static_website_gate_cannot_pass(self):
        report = launch_report()
        report["website_deployment"]["skipped"] = True
        with self.assertRaisesRegex(ValueError, "contradict"):
            validate_launch_report(report, now=NOW)

    def test_skipped_live_website_gate_cannot_pass(self):
        report = launch_report()
        report["public_website_live"]["skipped"] = True
        with self.assertRaisesRegex(ValueError, "contradict"):
            validate_launch_report(report, now=NOW)

    def test_legacy_two_check_report_is_rejected(self):
        report = launch_report()
        report["checks"] = [report["checks"][0], report["checks"][2]]
        report["summary"] = {"passed": 2, "failed": 0, "total": 2}
        with self.assertRaisesRegex(ValueError, "top-level launch acceptance checks"):
            validate_launch_report(report, now=NOW)

    def test_skipped_operational_gate_cannot_pass(self):
        report = launch_report()
        report["operational_acceptance"]["skipped"] = True
        with self.assertRaisesRegex(ValueError, "contradict"):
            validate_launch_report(report, now=NOW)

    def test_non_boolean_skipped_flag_is_rejected(self):
        report = launch_report()
        report["operational_acceptance"]["skipped"] = "true"
        with self.assertRaisesRegex(ValueError, "skipped marker must be boolean"):
            validate_launch_report(report, now=NOW)

    def test_nested_check_requires_nonempty_detail_and_exact_fields(self):
        report = launch_report()
        report["public_live_api"]["checks"][0].pop("detail")
        with self.assertRaisesRegex(ValueError, "invalid check"):
            validate_launch_report(report, now=NOW)

    def test_nested_summary_rejects_unrecognized_fields(self):
        report = launch_report()
        report["public_live_api"]["summary"]["warning"] = 0
        with self.assertRaisesRegex(ValueError, "summary fields are invalid"):
            validate_launch_report(report, now=NOW)

    def test_contradictory_top_level_summary_fails(self):
        report = launch_report()
        report["summary"]["failed"] = 1
        with self.assertRaisesRegex(ValueError, "contradicts"):
            validate_launch_report(report, now=NOW)

    def test_detail_report_must_match_top_level(self):
        report = launch_report()
        report["website_deployment"] = section(False, REQUIRED_SECTION_CHECKS["website_deployment"])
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

    def test_reader_accepts_regular_absolute_json_report(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "launch.json"
            path.write_text(json.dumps(launch_report()), encoding="utf-8")
            path.chmod(0o600)
            self.assertEqual(_read_report(path)["schema_version"], 2)

    def test_reader_rejects_report_owned_by_another_user(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "launch.json"
            path.write_text(json.dumps(launch_report()), encoding="utf-8")
            with patch("launch_day_gate.os.geteuid", return_value=os.geteuid() + 1):
                with self.assertRaisesRegex(ValueError, "owned by the current operator"):
                    _read_report(path)

    def test_reader_rejects_group_or_world_accessible_report(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "launch.json"
            path.write_text(json.dumps(launch_report()), encoding="utf-8")
            for mode in (0o640, 0o604, 0o620, 0o602, 0o644, 0o622):
                with self.subTest(mode=oct(mode)):
                    path.chmod(mode)
                    with self.assertRaisesRegex(ValueError, "private to the current operator"):
                        _read_report(path)
            path.chmod(0o600)

    def test_reader_rejects_hard_linked_report(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "launch.json"
            target.write_text(json.dumps(launch_report()), encoding="utf-8")
            target.chmod(0o600)
            alias = root / "launch-alias.json"
            try:
                os.link(target, alias)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"hard links are unavailable: {exc}")
            with self.assertRaisesRegex(ValueError, "additional hard links"):
                _read_report(target)

    def test_reader_rejects_relative_path(self):
        with self.assertRaisesRegex(ValueError, "absolute"):
            _read_report(Path("launch.json"))

    def test_reader_rejects_final_symlink(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "target.json"
            target.write_text(json.dumps(launch_report()), encoding="utf-8")
            link = root / "link.json"
            try:
                link.symlink_to(target)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks are unavailable")
            with self.assertRaisesRegex(ValueError, "symbolic links"):
                _read_report(link)

    def test_reader_rejects_symlinked_parent(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            real = root / "real"
            real.mkdir()
            (real / "launch.json").write_text(json.dumps(launch_report()), encoding="utf-8")
            link = root / "linked"
            try:
                link.symlink_to(real, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks are unavailable")
            with self.assertRaisesRegex(ValueError, "symbolic links"):
                _read_report(link / "launch.json")

    def test_reader_open_is_race_resistant_if_symlink_appears_after_precheck(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            real = root / "real"
            real.mkdir()
            (real / "launch.json").write_text(json.dumps(launch_report()), encoding="utf-8")
            link = root / "linked"
            try:
                link.symlink_to(real, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks are unavailable")
            with patch.object(Path, "is_symlink", return_value=False):
                with self.assertRaises(OSError):
                    _read_report(link / "launch.json")

    def test_reader_rejects_oversized_report(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "large.json"
            path.write_bytes(b" " * (MAX_REPORT_BYTES + 1))
            path.chmod(0o600)
            with self.assertRaisesRegex(ValueError, "1 MiB"):
                _read_report(path)

    def test_reader_rejects_non_regular_target(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, "regular file"):
                _read_report(Path(temp))

    def test_reader_rejects_malformed_json_and_non_object(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "launch.json"
            for content in ("{bad", "[]"):
                with self.subTest(content=content):
                    path.write_text(content, encoding="utf-8")
                    path.chmod(0o600)
                    with self.assertRaises((ValueError, json.JSONDecodeError)):
                        _read_report(path)


    def test_reader_rejects_duplicate_top_level_json_keys(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "launch.json"
            path.write_text("{\"schema_version\":2,\"schema_version\":1}", encoding="utf-8")
            path.chmod(0o600)
            with self.assertRaisesRegex(ValueError, "duplicate JSON object key"):
                _read_report(path)

    def test_reader_rejects_duplicate_nested_json_keys(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "launch.json"
            path.write_text("{\"outer\":{\"ok\":true,\"ok\":false}}", encoding="utf-8")
            path.chmod(0o600)
            with self.assertRaisesRegex(ValueError, "duplicate JSON object key"):
                _read_report(path)


if __name__ == "__main__":
    unittest.main()
