import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import content_release_preflight as release


class ContentReleasePreflightTests(unittest.TestCase):
    def run_report(self, part5_ok=True, part6_ok=True):
        part5 = {
            "ok": part5_ok,
            "part5_ready": part5_ok,
            "broadcast_authorized": False,
            "checks": {},
        }
        part6 = {
            "ok": part6_ok,
            "music_library_ready": part6_ok,
            "broadcast_authorized": False,
            "summary": {},
        }
        with patch.object(release, "run_readiness", return_value=part5) as p5, patch.object(
            release, "build_music_library_report", return_value=part6
        ) as p6:
            report = release.run_content_release_preflight(
                "/srv/rf983/automation.sqlite3",
                "/srv/rf983/media",
                "/etc/rf983/rights.json",
                "/etc/rf983/evidence",
                territory="IN",
                at="2026-12-26T12:00:00+00:00",
                environ={"RF983_REQUIRE_MEDIA_RIGHTS": "1"},
            )
        p5.assert_called_once()
        p6.assert_called_once()
        self.assertEqual(p5.call_args.args[0], p6.call_args.args[0])
        self.assertEqual(p5.call_args.args[1], p6.call_args.args[1])
        self.assertEqual(p5.call_args.args[2], p6.call_args.args[2])
        return report

    def test_both_content_gates_must_pass(self):
        report = self.run_report()
        self.assertTrue(report["content_release_ready"])
        self.assertTrue(report["ok"])
        self.assertFalse(report["broadcast_authorized"])
        self.assertEqual(
            report["decision"],
            "CONTENT_CHECKS_PASSED_REQUIRES_WHOLE_PROJECT_APPROVAL",
        )

    def test_part5_failure_blocks_even_when_music_passes(self):
        report = self.run_report(part5_ok=False, part6_ok=True)
        self.assertFalse(report["content_release_ready"])
        self.assertFalse(report["broadcast_authorized"])
        self.assertEqual(report["decision"], "BLOCKED_FIX_PART5_OR_PART6_FINDINGS")

    def test_part6_failure_blocks_even_when_part5_passes(self):
        report = self.run_report(part5_ok=True, part6_ok=False)
        self.assertFalse(report["content_release_ready"])
        self.assertFalse(report["broadcast_authorized"])

    def test_both_failures_are_reported_without_short_circuit(self):
        report = self.run_report(part5_ok=False, part6_ok=False)
        self.assertFalse(report["checks"]["part5_governance_and_news"]["part5_ready"])
        self.assertFalse(report["checks"]["part6_music_library"]["music_library_ready"])

    def test_part5_exception_fails_closed_and_part6_still_runs(self):
        part6 = {"music_library_ready": True}
        with patch.object(release, "run_readiness", side_effect=RuntimeError("private path")), patch.object(
            release, "build_music_library_report", return_value=part6
        ) as p6:
            report = release.run_content_release_preflight(
                "db", "media", "rights", "evidence"
            )
        self.assertFalse(report["content_release_ready"])
        self.assertEqual(
            report["checks"]["part5_governance_and_news"]["error"],
            "part5_readiness_unavailable",
        )
        self.assertEqual(
            report["checks"]["part5_governance_and_news"]["exception_type"],
            "RuntimeError",
        )
        p6.assert_called_once()

    def test_part6_exception_fails_closed_and_part5_result_is_preserved(self):
        part5 = {"part5_ready": True}
        with patch.object(release, "run_readiness", return_value=part5), patch.object(
            release, "build_music_library_report", side_effect=OSError("private path")
        ):
            report = release.run_content_release_preflight(
                "db", "media", "rights", "evidence"
            )
        self.assertFalse(report["content_release_ready"])
        self.assertTrue(report["checks"]["part5_governance_and_news"]["part5_ready"])
        self.assertEqual(
            report["checks"]["part6_music_library"]["error"],
            "part6_music_library_report_unavailable",
        )

    def test_broadcast_authorization_is_never_true_even_when_both_pass(self):
        report = self.run_report(part5_ok=True, part6_ok=True)
        self.assertIs(report["broadcast_authorized"], False)


if __name__ == "__main__":
    unittest.main()
