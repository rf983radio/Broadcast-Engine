import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import part5_launch_readiness as readiness


class Part5LaunchReadinessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.database = root / "automation.sqlite3"
        self.database.touch()
        self.media = root / "media"
        self.media.mkdir()
        self.rights = root / "rights.json"
        self.rights.write_text('{"schema_version":1,"assets":[]}', encoding="utf-8")
        self.evidence = root / "content-evidence"
        self.evidence.mkdir()
        (self.evidence / "source-permissions.json").write_text('{"schema_version":1,"sources":[]}', encoding="utf-8")
        self.env = {
            "RF983_REQUIRE_MEDIA_RIGHTS": "1",
            "RF983_REQUIRE_CONTENT_GOVERNANCE": "1",
            "RF983_REQUIRE_MEDIA_PROBE": "1",
            "RF983_MEDIA_RIGHTS_REGISTRY": str(self.rights),
            "RF983_MEDIA_ROOT": str(self.media),
            "RF983_MEDIA_RIGHTS_TERRITORY": "IN",
            "RF983_NEWS_CADENCE_FROM": "2026-12-26T18:00:00+05:30",
            "RF983_NEWS_CADENCE_TO": "2026-12-27T00:00:00+05:30",
            "RF983_NEWS_CADENCE_TIMEZONE": "Asia/Kolkata",
        }
        self.patches = [
            patch.object(readiness, "audit_rights", return_value={"ok": True, "summary": {"enabled_assets": 1, "assets_with_rights_records": 1}, "findings": []}),
            patch.object(readiness, "run_preflight", return_value={"ok": True, "checked": 1, "failures": []}),
            patch.object(readiness, "build_expiry_report", return_value={"ok": True, "counts": {}}),
            patch.object(readiness, "run_evidence_preflight", return_value={"ok": True, "checks": [], "failures": []}),
            patch.object(readiness, "run_news_cadence_audit", return_value={"ok": True, "decision": "GO", "summary": {"expected_slots": 12, "scheduled_slots": 12}}),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def run_report(self, env=None, **kwargs):
        return readiness.run_readiness(
            self.database, self.media, self.rights, environ=self.env if env is None else env,
            at="2026-12-22T12:00:00+00:00", evidence_root=self.evidence, **kwargs
        )

    def test_all_part5_checks_pass_but_never_authorises_broadcast(self):
        report = self.run_report()
        self.assertTrue(report["part5_ready"])
        self.assertFalse(report["broadcast_authorized"])
        self.assertEqual(report["decision"], "PART5_CHECKS_PASSED_REQUIRES_WHOLE_PROJECT_APPROVAL")

    def test_malayalam_news_cadence_is_mandatory_for_part5_readiness(self):
        with patch.object(
            readiness, "run_news_cadence_audit",
            return_value={"ok": False, "decision": "NO_GO", "summary": {"missing_slots": 1}},
        ):
            report = self.run_report()
        self.assertFalse(report["part5_ready"])
        self.assertFalse(report["checks"]["malayalam_news_cadence"]["ok"])
        self.assertFalse(report["broadcast_authorized"])

    def test_missing_news_cadence_window_blocks_part5_readiness(self):
        env = dict(self.env)
        env.pop("RF983_NEWS_CADENCE_FROM")
        report = self.run_report(env=env)
        self.assertFalse(report["part5_ready"])
        self.assertEqual(
            report["checks"]["malayalam_news_cadence"]["error"],
            "news_cadence_window_required",
        )

    def test_non_ist_news_cadence_timezone_blocks_part5_and_skips_audit(self):
        env = dict(self.env)
        env["RF983_NEWS_CADENCE_TIMEZONE"] = "UTC"
        with patch.object(readiness, "run_news_cadence_audit") as audit:
            report = self.run_report(env=env)
        self.assertFalse(report["part5_ready"])
        self.assertFalse(report["checks"]["malayalam_news_cadence"]["ok"])
        self.assertEqual(
            report["checks"]["malayalam_news_cadence"]["error"],
            "news_cadence_timezone_must_be_asia_kolkata",
        )
        audit.assert_not_called()

    def test_news_cadence_timezone_defaults_to_ist_when_not_overridden(self):
        env = dict(self.env)
        env.pop("RF983_NEWS_CADENCE_TIMEZONE")
        report = self.run_report(env=env)
        self.assertTrue(report["checks"]["malayalam_news_cadence"]["ok"])
        readiness.run_news_cadence_audit.assert_called_with(
            self.database.resolve(),
            "2026-12-26T18:00:00+05:30",
            "2026-12-27T00:00:00+05:30",
            "Asia/Kolkata",
        )

    def test_news_cadence_audit_receives_exact_launch_window(self):
        report = self.run_report()
        self.assertTrue(report["checks"]["malayalam_news_cadence"]["ok"])
        readiness.run_news_cadence_audit.assert_called_with(
            self.database.resolve(),
            "2026-12-26T18:00:00+05:30",
            "2026-12-27T00:00:00+05:30",
            "Asia/Kolkata",
        )

    def test_empty_enabled_catalogue_cannot_pass_part5_launch_readiness(self):
        with patch.object(
            readiness, "audit_rights",
            return_value={"ok": True, "summary": {
                "enabled_assets": 0, "assets_with_rights_records": 0
            }, "findings": []},
        ):
            report = self.run_report()
        self.assertFalse(report["part5_ready"])
        self.assertFalse(report["checks"]["enabled_catalogue_coverage"]["ok"])
        self.assertEqual(report["checks"]["enabled_catalogue_coverage"]["enabled_assets"], 0)
        self.assertFalse(report["broadcast_authorized"])

    def test_incomplete_enabled_catalogue_rights_coverage_blocks(self):
        with patch.object(
            readiness, "audit_rights",
            return_value={"ok": True, "summary": {
                "enabled_assets": 2, "assets_with_rights_records": 1
            }, "findings": []},
        ):
            report = self.run_report()
        self.assertFalse(report["part5_ready"])
        self.assertFalse(report["checks"]["enabled_catalogue_coverage"]["ok"])

    def test_each_required_runtime_gate_is_mandatory(self):
        for key in ("RF983_REQUIRE_MEDIA_RIGHTS", "RF983_REQUIRE_CONTENT_GOVERNANCE", "RF983_REQUIRE_MEDIA_PROBE"):
            env = dict(self.env)
            env[key] = "0"
            self.assertFalse(self.run_report(env=env)["part5_ready"], key)

    def test_runtime_registry_must_match_cli_registry(self):
        env = dict(self.env)
        env["RF983_MEDIA_RIGHTS_REGISTRY"] = str(self.media / "wrong.json")
        self.assertFalse(self.run_report(env=env)["part5_ready"])

    def test_runtime_media_root_must_match_cli_media_root(self):
        env = dict(self.env)
        env["RF983_MEDIA_ROOT"] = str(self.database)
        self.assertFalse(self.run_report(env=env)["part5_ready"])

    def test_territory_mismatch_blocks(self):
        env = dict(self.env)
        env["RF983_MEDIA_RIGHTS_TERRITORY"] = "US"
        self.assertFalse(self.run_report(env=env)["part5_ready"])

    def test_each_underlying_audit_failure_blocks(self):
        with patch.object(readiness, "audit_rights", return_value={"ok": False, "summary": {}, "findings": []}):
            self.assertFalse(self.run_report()["part5_ready"])
        with patch.object(readiness, "run_preflight", return_value={"ok": False, "failures": ["blocked"]}):
            self.assertFalse(self.run_report()["part5_ready"])
        with patch.object(readiness, "build_expiry_report", return_value={"ok": False, "error": "expired"}):
            self.assertFalse(self.run_report()["part5_ready"])

    def test_missing_evidence_root_blocks_part5_readiness(self):
        report = readiness.run_readiness(
            self.database, self.media, self.rights, environ=self.env,
            at="2026-12-22T12:00:00+00:00")
        self.assertFalse(report["part5_ready"])
        self.assertFalse(report["checks"]["content_evidence_provenance"]["ok"])

    def test_evidence_provenance_failure_blocks_part5_readiness(self):
        with patch.object(readiness, "run_evidence_preflight", return_value={"ok": False, "failures": [{"reason": "tampered"}]}):
            self.assertFalse(self.run_report()["part5_ready"])

    def test_invalid_naive_timestamp_fails_closed(self):
        report = readiness.run_readiness(
            self.database, self.media, self.rights, environ=self.env, at="2026-12-22T12:00:00"
        )
        self.assertFalse(report["part5_ready"])
        self.assertFalse(report["broadcast_authorized"])

    def test_expiry_warnings_can_pass_when_no_expired_records(self):
        with patch.object(readiness, "build_expiry_report",
                          return_value={"ok": True, "expiring_rights": [{"rights_id": "r1"}]}):
            report = self.run_report()
        self.assertTrue(report["part5_ready"])
        self.assertEqual(report["checks"]["rights_news_expiry_watch"]["expiring_rights"][0]["rights_id"], "r1")


if __name__ == "__main__":
    unittest.main()
