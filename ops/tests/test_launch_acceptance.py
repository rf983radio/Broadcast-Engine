import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from launch_acceptance import run_launch_acceptance, _summary


def site_report(ok=True):
    return {
        "ok": ok,
        "decision": "GO" if ok else "NO_GO",
        "summary": {"passed": 1 if ok else 0, "failed": 0 if ok else 1, "total": 1},
        "checks": [{"name": "website_resource_integrity", "ok": ok, "detail": "static check"}],
        "source_revision": "a" * 40,
        "scope": "static website test",
    }


OPERATIONAL_CHECKS = (
    "host_clock_synchronization",
    "host_runtime_readiness",
    "runtime_broadcast_rights",
    "backup_freshness",
    "state_backup_recovery",
    "media_backup_recovery",
    "operator_audit_integrity",
    "incident_source_availability",
    "public_audio_watchdog_health",
    "public_stream_release_gate",
)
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


def operational_report(ok=True):
    return {
        "ok": ok,
        "decision": "GO" if ok else "NO_GO",
        "summary": {
            "passed": len(OPERATIONAL_CHECKS) if ok else 0,
            "failed": 0 if ok else len(OPERATIONAL_CHECKS),
            "total": len(OPERATIONAL_CHECKS),
        },
        "checks": [
            {"name": name, "ok": ok, "detail": "operational check"}
            for name in OPERATIONAL_CHECKS
        ],
        "artifacts": [
            {"name": name, "bytes": 12, "sha256": "a" * 64}
            for name in OPERATIONAL_ARTIFACTS
        ],
        "evidence_directory": "/private/path/that/must/not/leak",
    }


class LaunchAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.env_patch = patch.dict("os.environ", {
            "RF983_PUBLIC_STREAM_URL": "https://radio.rf983.in/stream",
            "RF983_PUBLIC_API_BASE_URL": "https://radio.rf983.in",
            "RF983_PUBLIC_WEBSITE_URL": "https://radio.rf983.in/",
            "RF983_EXPECTED_WEBSITE_SOURCE_REVISION": "a" * 40,
        })
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.api_probe_patch = patch("launch_acceptance.probe_public_api", return_value=site_report(True))
        self.api_probe_patch.start()
        self.addCleanup(self.api_probe_patch.stop)
        self.content_probe_patch = patch("launch_acceptance.probe_public_content", return_value=site_report(True))
        self.content_probe_patch.start()
        self.addCleanup(self.content_probe_patch.stop)
        self.site = Path("/srv/rf983/site")
        self.media = Path("/srv/rf983/media")
        self.output = Path("/var/lib/rf983/acceptance")

    def test_launch_thresholds_reject_short_or_invalid_live_checks_before_site_audit(self):
        site_audit = Mock(return_value=site_report(True))
        operational = Mock(return_value=operational_report(True))
        invalid = (
            {"soak_seconds": 299}, {"listeners": 4}, {"audio_seconds": 29},
            {"soak_seconds": True}, {"listeners": 5.0}, {"audio_seconds": "30"},
        )
        for override in invalid:
            with self.subTest(override=override):
                with self.assertRaises(ValueError):
                    run_launch_acceptance(
                        site_root=self.site, media_root=self.media, output_dir=self.output,
                        site_audit_fn=site_audit, operational_fn=operational, **override,
                    )
        site_audit.assert_not_called()
        operational.assert_not_called()

    def test_site_no_go_skips_all_live_operational_work(self):
        operational = Mock()
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            site_audit_fn=lambda _root, **_kwargs: site_report(False),
            operational_fn=operational,
        )
        self.assertEqual(report["decision"], "NO_GO")
        self.assertFalse(report["ok"])
        self.assertTrue(report["operational_acceptance"]["skipped"])
        operational.assert_not_called()

    def test_site_and_operational_go_produce_go(self):
        operational = Mock(return_value=operational_report(True))
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            env={"RF983_PUBLIC_STREAM_URL": "https://public.example/stream", "RF983_PUBLIC_API_BASE_URL": "https://radio.rf983.in", "RF983_PUBLIC_WEBSITE_URL": "https://radio.rf983.in/"},
            site_audit_fn=lambda root, **_kwargs: site_report(root == self.site),
            website_probe_fn=lambda _url: site_report(True),
            operational_fn=operational,
        )
        self.assertEqual(report["decision"], "GO")
        self.assertTrue(report["ok"])
        for section_name in (
            "website_deployment", "public_website_live", "public_live_api",
            "public_content_feeds", "operational_acceptance",
        ):
            self.assertIsInstance(report[section_name].get("checked_at"), str)
        operational.assert_called_once()
        self.assertEqual(operational.call_args.kwargs["stream_url"], "https://public.example/stream")
        self.assertNotIn("/private/path", str(report))

    def test_website_source_revision_must_match_approved_release_commit(self):
        live_probe = Mock(return_value=site_report(True))
        operational = Mock(return_value=operational_report(True))
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            env={
                "RF983_PUBLIC_STREAM_URL": "https://radio.rf983.in/stream",
                "RF983_PUBLIC_API_BASE_URL": "https://radio.rf983.in",
                "RF983_PUBLIC_WEBSITE_URL": "https://radio.rf983.in/",
                "RF983_EXPECTED_WEBSITE_SOURCE_REVISION": "b" * 40,
            },
            site_audit_fn=lambda _root, **_kwargs: site_report(True),
            website_probe_fn=live_probe,
            operational_fn=operational,
        )
        self.assertEqual(report["decision"], "NO_GO")
        self.assertFalse(report["website_deployment"]["ok"])
        self.assertEqual(report["website_deployment"]["source_revision"], "a" * 40)
        self.assertFalse(report["website_deployment"]["checks"][-1]["ok"])
        live_probe.assert_not_called()
        operational.assert_not_called()

    def test_stream_url_mismatch_blocks_live_and_operational_acceptance(self):
        live_probe = Mock(return_value=site_report(True))
        operational = Mock(return_value=operational_report(True))
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            env={
                "RF983_PUBLIC_STREAM_URL": "https://wrong.rf983.in/stream",
                "RF983_PUBLIC_API_BASE_URL": "https://radio.rf983.in",
                "RF983_PUBLIC_WEBSITE_URL": "https://radio.rf983.in/",
            },
            site_audit_fn=lambda _root, expected_stream_url, expected_api_base_url: site_report(
                expected_stream_url == "https://radio.rf983.in/stream"
                and expected_api_base_url == "https://radio.rf983.in"
            ),
            website_probe_fn=live_probe,
            operational_fn=operational,
        )
        self.assertEqual(report["decision"], "NO_GO")
        live_probe.assert_not_called()
        operational.assert_not_called()

    def test_missing_public_website_url_blocks_operational_acceptance(self):
        operational = Mock()
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            env={"RF983_PUBLIC_STREAM_URL": "https://public.example/stream",
                 "RF983_PUBLIC_API_BASE_URL": "https://radio.rf983.in"},
            site_audit_fn=lambda _root: site_report(True),
            operational_fn=operational,
        )
        self.assertEqual(report["decision"], "NO_GO")
        self.assertFalse(report["public_website_live"]["ok"])
        self.assertTrue(report["operational_acceptance"]["skipped"])
        operational.assert_not_called()

    def test_live_website_no_go_blocks_operational_acceptance(self):
        operational = Mock()
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            env={"RF983_PUBLIC_STREAM_URL": "https://radio.rf983.in/stream",
                 "RF983_PUBLIC_API_BASE_URL": "https://radio.rf983.in",
                 "RF983_PUBLIC_WEBSITE_URL": "https://radio.rf983.in/"},
            site_audit_fn=lambda _root: site_report(True),
            website_probe_fn=lambda _url: site_report(False),
            operational_fn=operational,
        )
        self.assertEqual(report["decision"], "NO_GO")
        self.assertTrue(report["operational_acceptance"]["skipped"])
        operational.assert_not_called()

    def test_live_probe_exception_is_redacted_and_fails_closed(self):
        operational = Mock()
        def broken(_url):
            raise RuntimeError("private host and secret")
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            env={"RF983_PUBLIC_STREAM_URL": "https://radio.rf983.in/stream",
                 "RF983_PUBLIC_API_BASE_URL": "https://radio.rf983.in",
                 "RF983_PUBLIC_WEBSITE_URL": "https://radio.rf983.in/"},
            site_audit_fn=lambda _root: site_report(True),
            website_probe_fn=broken,
            operational_fn=operational,
        )
        self.assertEqual(report["decision"], "NO_GO")
        self.assertNotIn("private host", str(report))
        self.assertNotIn("secret", str(report))
        operational.assert_not_called()

    def test_operational_no_go_blocks_launch(self):
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            site_audit_fn=lambda _root: site_report(True),
            website_probe_fn=lambda _url: site_report(True),
            operational_fn=lambda **_kwargs: operational_report(False),
        )
        self.assertEqual(report["decision"], "NO_GO")
        self.assertFalse(report["checks"][4]["ok"])

    def test_site_audit_exception_fails_closed_and_skips_live_work(self):
        operational = Mock()
        def broken(_root, **_kwargs):
            raise PermissionError("private deployment path")
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            site_audit_fn=broken, operational_fn=operational,
        )
        self.assertEqual(report["decision"], "NO_GO")
        self.assertIn("PermissionError", report["website_deployment"]["checks"][0]["detail"])
        self.assertNotIn("private deployment path", str(report))
        operational.assert_not_called()

    def test_operational_exception_fails_closed_without_leaking_exception_text(self):
        def broken(**_kwargs):
            raise RuntimeError("private stream URL and password")
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            site_audit_fn=lambda _root: site_report(True),
            website_probe_fn=lambda _url: site_report(True),
            operational_fn=broken,
        )
        self.assertEqual(report["decision"], "NO_GO")
        self.assertNotIn("private stream URL", str(report))
        self.assertNotIn("password", str(report))

    def test_malformed_operational_report_fails_closed(self):
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            site_audit_fn=lambda _root: site_report(True),
            website_probe_fn=lambda _url: site_report(True),
            operational_fn=lambda **_kwargs: {"ok": True, "decision": "GO"},
        )
        self.assertEqual(report["decision"], "NO_GO")

    def test_missing_required_operational_check_fails_closed(self):
        malformed = operational_report(True)
        malformed["checks"] = [
            item for item in malformed["checks"]
            if item["name"] != "runtime_broadcast_rights"
        ]
        malformed["summary"] = {
            "passed": len(malformed["checks"]),
            "failed": 0,
            "total": len(malformed["checks"]),
        }
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            site_audit_fn=lambda _root, **_kwargs: site_report(True),
            website_probe_fn=lambda _url: site_report(True),
            operational_fn=lambda **_kwargs: malformed,
        )
        self.assertEqual(report["decision"], "NO_GO")
        self.assertFalse(report["operational_acceptance"]["ok"])

    def test_missing_required_operational_artifact_fails_closed(self):
        malformed = operational_report(True)
        malformed["artifacts"] = [
            item for item in malformed["artifacts"]
            if item["name"] != "state_recovery_drill"
        ]
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            site_audit_fn=lambda _root, **_kwargs: site_report(True),
            website_probe_fn=lambda _url: site_report(True),
            operational_fn=lambda **_kwargs: malformed,
        )
        self.assertEqual(report["decision"], "NO_GO")
        self.assertFalse(report["operational_acceptance"]["ok"])

    def test_empty_required_operational_artifact_fails_closed(self):
        malformed = operational_report(True)
        malformed["artifacts"][0]["bytes"] = 0
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            site_audit_fn=lambda _root, **_kwargs: site_report(True),
            website_probe_fn=lambda _url: site_report(True),
            operational_fn=lambda **_kwargs: malformed,
        )
        self.assertEqual(report["decision"], "NO_GO")
        self.assertFalse(report["operational_acceptance"]["ok"])

    def test_unexpected_operational_check_fails_closed(self):
        malformed = operational_report(True)
        malformed["checks"][0]["name"] = "synthetic_green"
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            site_audit_fn=lambda _root, **_kwargs: site_report(True),
            website_probe_fn=lambda _url: site_report(True),
            operational_fn=lambda **_kwargs: malformed,
        )
        self.assertEqual(report["decision"], "NO_GO")
        self.assertFalse(report["operational_acceptance"]["ok"])

    def test_noncanonical_check_names_fail_closed(self):
        invalid_names = ("", " leading", "trailing ", "line\\nbreak", "tab\\tname",
                         "x" * 129, "UpperCase", "name/with/slash")
        for invalid_name in invalid_names:
            with self.subTest(name=invalid_name):
                malformed = operational_report(True)
                malformed["checks"][0]["name"] = invalid_name
                report = run_launch_acceptance(
                    site_root=self.site, media_root=self.media, output_dir=self.output,
                    site_audit_fn=lambda _root, **_kwargs: site_report(True),
                    website_probe_fn=lambda _url: site_report(True),
                    operational_fn=lambda **_kwargs: malformed,
                )
                self.assertEqual(report["decision"], "NO_GO")
                self.assertFalse(report["operational_acceptance"]["ok"])

    def test_noncanonical_website_check_name_blocks_live_work(self):
        for invalid_name in (" leading", "trailing ", "line\\nbreak", "x" * 129):
            with self.subTest(name=invalid_name):
                malformed = site_report(True)
                malformed["checks"][0]["name"] = invalid_name
                live_probe = Mock(return_value=site_report(True))
                operational = Mock(return_value=operational_report(True))
                report = run_launch_acceptance(
                    site_root=self.site, media_root=self.media, output_dir=self.output,
                    site_audit_fn=lambda _root, **_kwargs: malformed,
                    website_probe_fn=live_probe,
                    operational_fn=operational,
                )
                self.assertEqual(report["decision"], "NO_GO")
                live_probe.assert_not_called()
                operational.assert_not_called()

    def test_duplicate_operational_check_names_fail_closed(self):
        malformed = operational_report(True)
        malformed["checks"].append(dict(malformed["checks"][0]))
        malformed["summary"] = {"passed": 2, "failed": 0, "total": 2}
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            site_audit_fn=lambda _root: site_report(True),
            website_probe_fn=lambda _url: site_report(True),
            operational_fn=lambda **_kwargs: malformed,
        )
        self.assertEqual(report["decision"], "NO_GO")
        self.assertFalse(report["operational_acceptance"]["ok"])

    def test_duplicate_website_check_names_fail_closed_before_live_probes(self):
        malformed = site_report(True)
        malformed["checks"].append(dict(malformed["checks"][0]))
        malformed["summary"] = {"passed": 2, "failed": 0, "total": 2}
        live_probe = Mock(return_value=site_report(True))
        operational = Mock(return_value=operational_report(True))
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            site_audit_fn=lambda _root, **_kwargs: malformed,
            website_probe_fn=live_probe,
            operational_fn=operational,
        )
        self.assertEqual(report["decision"], "NO_GO")
        self.assertFalse(report["website_deployment"]["ok"])
        live_probe.assert_not_called()
        operational.assert_not_called()

    def test_inconsistent_check_summary_fails_closed(self):
        malformed = operational_report(True)
        malformed["checks"][0]["ok"] = False
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            site_audit_fn=lambda _root: site_report(True),
            website_probe_fn=lambda _url: site_report(True),
            operational_fn=lambda **_kwargs: malformed,
        )
        self.assertEqual(report["decision"], "NO_GO")

    def test_malformed_artifact_digest_fails_closed(self):
        malformed = operational_report(True)
        malformed["artifacts"][0]["sha256"] = "not-a-digest"
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            site_audit_fn=lambda _root: site_report(True),
            website_probe_fn=lambda _url: site_report(True),
            operational_fn=lambda **_kwargs: malformed,
        )
        self.assertEqual(report["decision"], "NO_GO")


    def test_missing_canonical_public_stream_url_blocks_all_probes(self):
        site_audit = Mock(return_value=site_report(True))
        live_probe = Mock(return_value=site_report(True))
        operational = Mock(return_value=operational_report(True))
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            env={"STREAM_URL": "https://radio.rf983.in/stream",
                 "RF983_PUBLIC_WEBSITE_URL": "https://radio.rf983.in/"},
            site_audit_fn=site_audit, website_probe_fn=live_probe,
            operational_fn=operational,
        )
        self.assertEqual(report["decision"], "NO_GO")
        self.assertEqual(report["website_deployment"]["checks"][0]["name"],
                         "public_stream_environment_alignment")
        site_audit.assert_not_called()
        live_probe.assert_not_called()
        operational.assert_not_called()

    def test_missing_public_api_base_url_blocks_all_probes(self):
        site_audit = Mock(return_value=site_report(True))
        live_probe = Mock(return_value=site_report(True))
        operational = Mock(return_value=operational_report(True))
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            env={
                "RF983_PUBLIC_STREAM_URL": "https://radio.rf983.in/stream",
                "RF983_PUBLIC_WEBSITE_URL": "https://radio.rf983.in/",
            },
            site_audit_fn=site_audit, website_probe_fn=live_probe,
            operational_fn=operational,
        )
        self.assertEqual(report["decision"], "NO_GO")
        site_audit.assert_not_called()
        live_probe.assert_not_called()
        operational.assert_not_called()

    def test_legacy_stream_url_must_match_canonical_public_url(self):
        site_audit = Mock(return_value=site_report(True))
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            env={
                "RF983_PUBLIC_STREAM_URL": "https://radio.rf983.in/stream",
                "RF983_PUBLIC_API_BASE_URL": "https://radio.rf983.in",
                "STREAM_URL": "https://other.rf983.in/stream",
                "RF983_PUBLIC_WEBSITE_URL": "https://radio.rf983.in/",
            },
            site_audit_fn=site_audit,
        )
        self.assertEqual(report["decision"], "NO_GO")
        site_audit.assert_not_called()

    def test_public_api_no_go_blocks_operational_acceptance(self):
        operational = Mock(return_value=operational_report(True))
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            site_audit_fn=lambda _root, **_kwargs: site_report(True),
            website_probe_fn=lambda _url: site_report(True),
            public_api_probe_fn=lambda _url: site_report(False),
            operational_fn=operational,
        )
        self.assertEqual(report["decision"], "NO_GO")
        self.assertFalse(report["public_live_api"]["ok"])
        self.assertTrue(report["operational_acceptance"]["skipped"])
        operational.assert_not_called()

    def test_public_api_probe_exception_is_redacted_and_fails_closed(self):
        operational = Mock()
        def broken(_url):
            raise RuntimeError("private API hostname and token")
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            site_audit_fn=lambda _root, **_kwargs: site_report(True),
            website_probe_fn=lambda _url: site_report(True),
            public_api_probe_fn=broken,
            operational_fn=operational,
        )
        self.assertEqual(report["decision"], "NO_GO")
        self.assertNotIn("private API hostname", str(report))
        self.assertNotIn("token", str(report))
        operational.assert_not_called()

    def test_public_api_probe_runs_before_operational_acceptance(self):
        order = []
        def api(_url):
            order.append("api")
            return site_report(True)
        def operational(**_kwargs):
            order.append("operational")
            return operational_report(True)
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            site_audit_fn=lambda _root, **_kwargs: site_report(True),
            website_probe_fn=lambda _url: site_report(True),
            public_api_probe_fn=api,
            operational_fn=operational,
        )
        self.assertTrue(report["ok"])
        self.assertEqual(order, ["api", "operational"])

    def test_public_content_no_go_blocks_operational_acceptance(self):
        operational = Mock(return_value=operational_report(True))
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            site_audit_fn=lambda _root, **_kwargs: site_report(True),
            website_probe_fn=lambda _url: site_report(True),
            public_api_probe_fn=lambda _url: site_report(True),
            public_content_probe_fn=lambda _url: site_report(False),
            operational_fn=operational,
        )
        self.assertEqual(report["decision"], "NO_GO")
        self.assertFalse(report["public_content_feeds"]["ok"])
        self.assertTrue(report["operational_acceptance"]["skipped"])
        operational.assert_not_called()

    def test_public_content_probe_runs_before_operational_acceptance(self):
        order = []
        def content(_url):
            order.append("content")
            return site_report(True)
        def operational(**_kwargs):
            order.append("operational")
            return operational_report(True)
        report = run_launch_acceptance(
            site_root=self.site, media_root=self.media, output_dir=self.output,
            site_audit_fn=lambda _root, **_kwargs: site_report(True),
            website_probe_fn=lambda _url: site_report(True),
            public_api_probe_fn=lambda _url: site_report(True),
            public_content_probe_fn=content,
            operational_fn=operational,
        )
        self.assertTrue(report["ok"])
        self.assertEqual(order, ["content", "operational"])

    def test_launch_command_preflights_all_three_public_urls(self):
        launch_doc = Path(__file__).resolve().parents[1] / "LAUNCH-ACCEPTANCE.md"
        content = launch_doc.read_text(encoding="utf-8")
        for required in (
            'test -n "${RF983_PUBLIC_STREAM_URL:-}"',
            'test -n "${RF983_PUBLIC_API_BASE_URL:-}"',
            'test -n "${RF983_PUBLIC_WEBSITE_URL:-}"',
            "all three public URLs",
            'test -n "${RF983_EXPECTED_WEBSITE_SOURCE_REVISION:-}"',
        ):
            with self.subTest(required=required):
                self.assertIn(required, content)

    def test_summary_omits_private_evidence_directory(self):
        rendered = str(_summary(operational_report(True)))
        self.assertNotIn("evidence_directory", rendered)
        self.assertNotIn("/private/path", rendered)


if __name__ == "__main__":
    unittest.main()
