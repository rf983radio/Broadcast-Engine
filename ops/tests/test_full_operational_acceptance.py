import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backup_bundle import create_bundle
from backup_recovery_drill import run_recovery_drill
from full_operational_acceptance import STATE_NAME, _api_get, _backup_classes_fresh, _newest, main, run_operational_acceptance


class FullOperationalAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.state = self.root / "state"
        self.media_backups = self.root / "media-backups"
        self.media = self.root / "media"
        self.output = self.root / "evidence"
        for path in (self.state, self.media_backups, self.media):
            path.mkdir()
        (self.state / "rf983-backup-20261220T120000000000Z.zip").write_bytes(b"state fixture")
        (self.media_backups / "rf983-media-20261220T120000000000Z.tar").write_bytes(b"media fixture")
        self.env = {
            "RF983_BACKUP_DIR": str(self.state),
            "RF983_MEDIA_BACKUP_DIR": str(self.media_backups),
            "RF983_OPERATOR_TOKEN": "x" * 48,
        }
        self.readiness_arguments = {}
        self.readiness = lambda **kwargs: (
            self.readiness_arguments.update(kwargs) or {
                "ready": True, "passed": 10, "failed": 0,
                "sections": {
                    "persistent_storage": {"ready": True, "checks": []},
                    "disaster_recovery": {"ready": True, "checks": []},
                },
            }
        )
        self.backups = lambda **kwargs: {
            "state": "healthy",
            "items": [{"kind": "engine_state", "status": "fresh"},
                      {"kind": "media_library", "status": "fresh"}],
        }
        self.state_drill = lambda archive: {"ok": True, "checks": [{"name": "isolated_restore", "ok": True}]}
        self.media_drill = lambda archive: {"ok": True, "checks": [{"name": "restore", "ok": True}]}
        self.api = lambda base, token, path: (
            {"valid": True, "entries": 12, "head_hash": "sensitive-hash", "checked_at": "2026-12-20T12:00:00Z"}
            if path == "/api/v2/audit/verify" else
            {"summary": {"sources": {"engine_health": True,
                                     "independent_monitor": True,
                                     "public_audio_watchdog": True}}}
        )
        self.release = Mock(return_value={"ok": True, "gate_exit_code": 0})
        self.runtime_rights = lambda **kwargs: {"schema_version": 1, "ok": True, "summary": {"passed": 8, "failed": 0, "total": 8}, "checks": []}
        self.watchdog_status = lambda **kwargs: {"available": True, "stale": False, "state": "healthy", "service": "rf983-stream-watchdog", "checks": 4, "age_seconds": 12, "last_probe": {"ok": True, "audio_decoded": True, "silence_checked": True, "decoded_seconds": 8}}

    def tearDown(self):
        self.temp.cleanup()

    def run_gate(self, **overrides):
        args = dict(
            stream_url="https://listener.invalid/live",
            media_root=self.media,
            output_dir=self.output,
            env=self.env,
            readiness_fn=self.readiness,
            backup_status_fn=self.backups,
            state_drill_fn=self.state_drill,
            media_drill_fn=self.media_drill,
            api_get_fn=self.api,
            release_fn=self.release,
            runtime_rights_fn=self.runtime_rights,
            clock_sync_fn=lambda: {
                "schema_version": 1, "ok": True, "source": "timedatectl",
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "checks": [{"name": "system_clock_synchronized", "ok": True}],
            },
            watchdog_status_fn=self.watchdog_status,
        )
        args.update(overrides)
        return run_operational_acceptance(**args)

    def test_all_ten_operational_gates_must_pass_for_go(self):
        result = self.run_gate()
        self.assertEqual(result["decision"], "GO")
        self.assertEqual(result["summary"], {"passed": 10, "failed": 0, "total": 10})
        self.assertEqual(self.release.call_count, 1)
        report = json.loads((Path(result["evidence_directory"]) / "acceptance-report.json").read_text())
        self.assertEqual(report["decision"], "GO")
        self.assertEqual(len(report["artifacts"]), 10)
        self.assertIn("state_recovery_drill", {item["name"] for item in report["artifacts"]})


    def test_launch_readiness_requires_storage_and_separate_backup_filesystems(self):
        result = self.run_gate()
        self.assertEqual(result["decision"], "GO")
        self.assertTrue(self.readiness_arguments["audit_storage"])
        self.assertTrue(self.readiness_arguments["audit_disaster_recovery_enabled"])
        self.assertTrue(self.readiness_arguments["require_separate_backup_filesystems"])
        self.assertEqual(self.readiness_arguments["state_backup_directory"], self.state)
        self.assertEqual(self.readiness_arguments["backup_directory"], self.media_backups)
        self.assertEqual(self.readiness_arguments["storage_paths"]["media"], self.media)
        self.assertEqual(self.readiness_arguments["process_env"]["RF983_MEDIA_ROOT"], str(self.media))
        self.assertEqual(self.readiness_arguments["process_env"]["RF983_BACKUP_DIR"], str(self.state))
        self.assertEqual(self.readiness_arguments["process_env"]["RF983_MEDIA_BACKUP_DIR"], str(self.media_backups))

    def test_missing_disaster_recovery_evidence_blocks_public_release(self):
        self.readiness = lambda **kwargs: {
            "ready": True, "passed": 10, "failed": 0,
            "sections": {"persistent_storage": {"ready": True, "checks": []}},
        }
        result = self.run_gate()
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(self.release.call_count, 0)
        readiness_check = next(
            item for item in result["checks"] if item["name"] == "host_runtime_readiness"
        )
        self.assertFalse(readiness_check["ok"])

    def test_relative_backup_path_blocks_public_release(self):
        self.env["RF983_BACKUP_DIR"] = "relative-backups"
        result = self.run_gate()
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(self.release.call_count, 0)
        readiness_check = next(
            item for item in result["checks"] if item["name"] == "host_runtime_readiness"
        )
        self.assertFalse(readiness_check["ok"])

    def test_same_filesystem_backup_evidence_blocks_public_release(self):
        self.readiness = lambda **kwargs: {
            "ready": False, "passed": 1, "failed": 1,
            "sections": {
                "persistent_storage": {"ready": True, "checks": []},
                "disaster_recovery": {"ready": False, "decision": "NO_GO",
                    "checks": [{"name": "state_backup_filesystem_separation", "ok": False}]},
            },
        }
        result = self.run_gate()
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(self.release.call_count, 0)

    def test_unsynchronized_host_clock_blocks_public_release_checks(self):
        result = self.run_gate(clock_sync_fn=lambda: {
            "schema_version": 1, "ok": False, "source": "timedatectl",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "checks": [{"name": "system_clock_synchronized", "ok": False,
                        "detail": "system clock is not synchronized"}],
        })
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(self.release.call_count, 0)
        check = next(x for x in result["checks"] if x["name"] == "host_clock_synchronization")
        self.assertFalse(check["ok"])
        evidence = Path(result["evidence_directory"]) / "host-clock-sync.json"
        self.assertFalse(json.loads(evidence.read_text())["ok"])


    def test_clock_audit_malformed_success_fails_closed(self):
        result = self.run_gate(clock_sync_fn=lambda: {"schema_version": 1, "ok": True, "checks": []})
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(self.release.call_count, 0)
        check = next(x for x in result["checks"] if x["name"] == "host_clock_synchronization")
        self.assertFalse(check["ok"])

    def test_stale_clock_evidence_blocks_public_release_checks(self):
        report = {
            "schema_version": 1, "ok": True, "source": "timedatectl",
            "generated_at": (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat(),
            "checks": [{"name": "system_clock_synchronized", "ok": True}],
        }
        result = self.run_gate(clock_sync_fn=lambda: report)
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(self.release.call_count, 0)
        self.assertFalse(next(x for x in result["checks"] if x["name"] == "host_clock_synchronization")["ok"])

    def test_future_dated_clock_evidence_blocks_public_release_checks(self):
        report = {
            "schema_version": 1, "ok": True, "source": "timedatectl",
            "generated_at": (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat(),
            "checks": [{"name": "system_clock_synchronized", "ok": True}],
        }
        result = self.run_gate(clock_sync_fn=lambda: report)
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(self.release.call_count, 0)

    def test_naive_or_missing_clock_timestamp_blocks_public_release_checks(self):
        base = {
            "schema_version": 1, "ok": True, "source": "timedatectl",
            "checks": [{"name": "system_clock_synchronized", "ok": True}],
        }
        cases = (
            {**base, "generated_at": datetime.now().replace(tzinfo=None).isoformat()},
            dict(base),
        )
        for report in cases:
            with self.subTest(report=report):
                result = self.run_gate(clock_sync_fn=lambda report=report: report)
                self.assertEqual(result["decision"], "NO_GO")
                self.assertEqual(self.release.call_count, 0)

    def test_clock_report_source_and_check_contract_must_match(self):
        report = {
            "schema_version": 1, "ok": True, "source": "chrony",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "checks": [{"name": "system_clock_synchronized", "ok": True}],
        }
        result = self.run_gate(clock_sync_fn=lambda: report)
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(self.release.call_count, 0)

    def test_non_finite_watchdog_evidence_fails_closed(self):
        invalid = {
            "available": True, "stale": False, "state": "healthy",
            "service": "rf983-stream-watchdog", "checks": 4, "age_seconds": float("nan"),
            "last_probe": {"ok": True, "audio_decoded": True,
                           "silence_checked": True, "decoded_seconds": 8},
        }
        result = self.run_gate(watchdog_status_fn=lambda **kwargs: invalid)
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(self.release.call_count, 0)
        check = next(x for x in result["checks"] if x["name"] == "public_audio_watchdog_health")
        self.assertFalse(check["ok"])
        evidence = Path(result["evidence_directory"]) / "public-audio-watchdog.json"
        safe = json.loads(evidence.read_text())
        self.assertIsNone(safe["age_seconds"])
        self.assertEqual(safe["completed_checks"], 4)

    def test_clock_audit_exception_fails_closed_without_leaking_details(self):
        def broken():
            raise RuntimeError("private host details")
        result = self.run_gate(clock_sync_fn=broken)
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(self.release.call_count, 0)
        evidence = Path(result["evidence_directory"]) / "host-clock-sync.json"
        report = json.loads(evidence.read_text())
        self.assertFalse(report["ok"])
        self.assertNotIn("private host details", str(report))

    def test_runtime_rights_failure_blocks_public_release_checks(self):
        self.runtime_rights = lambda **kwargs: {
            "schema_version": 1, "ok": False,
            "summary": {"passed": 7, "failed": 1, "total": 8},
            "checks": [{"name": "runtime_rights_enforcement_enabled", "ok": False,
                        "detail": "runtime rights enforcement is disabled"}],
        }
        result = self.run_gate()
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(self.release.call_count, 0)
        self.assertFalse(next(x for x in result["checks"] if x["name"] == "runtime_broadcast_rights")["ok"])
        evidence = Path(result["evidence_directory"]) / "runtime-rights-acceptance.json"
        self.assertFalse(json.loads(evidence.read_text())["ok"])

    def test_stale_backup_blocks_live_release_gate(self):
        def stale(**kwargs):
            return {"state": "degraded", "items": [{"status": "stale"}, {"status": "fresh"}]}
        result = self.run_gate(backup_status_fn=stale)
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(self.release.call_count, 0)
        self.assertFalse(next(x for x in result["checks"] if x["name"] == "backup_freshness")["ok"])

    def test_backup_freshness_requires_exactly_one_of_each_backup_class(self):
        invalid_reports = [
            {"state": "healthy", "items": [
                {"kind": "engine_state", "status": "fresh"},
                {"kind": "engine_state", "status": "fresh"},
            ]},
            {"state": "healthy", "items": [
                {"kind": "engine_state", "status": "fresh"},
                {"kind": "unknown", "status": "fresh"},
            ]},
            {"state": "healthy", "items": [
                {"kind": "engine_state", "status": "fresh"},
            ]},
            {"state": "healthy", "items": [
                {"kind": "engine_state", "status": "fresh"},
                {"kind": "media_library", "status": "stale"},
            ]},
            {"state": "degraded", "items": [
                {"kind": "engine_state", "status": "fresh"},
                {"kind": "media_library", "status": "fresh"},
            ]},
        ]
        for report in invalid_reports:
            with self.subTest(report=report):
                self.assertFalse(_backup_classes_fresh(report))
                result = self.run_gate(backup_status_fn=lambda **kwargs: report)
                self.assertEqual(result["decision"], "NO_GO")
                self.assertEqual(self.release.call_count, 0)

    def test_backup_freshness_accepts_exact_state_and_media_classes(self):
        self.assertTrue(_backup_classes_fresh({
            "state": "healthy",
            "items": [
                {"kind": "engine_state", "status": "fresh"},
                {"kind": "media_library", "status": "fresh"},
            ],
        }))

    def test_missing_state_archive_fails_even_if_freshness_api_claims_healthy(self):
        next(self.state.iterdir()).unlink()
        result = self.run_gate()
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(self.release.call_count, 0)
        self.assertFalse(next(x for x in result["checks"] if x["name"] == "state_backup_recovery")["ok"])

    def test_real_state_bundle_is_restored_in_isolated_acceptance_run(self):
        next(self.state.iterdir()).unlink()
        state_source = self.root / "source-state.json"
        database_source = self.root / "source-automation.sqlite3"
        state_source.write_text(json.dumps({"now_playing": {"title": "Fixture"}}), encoding="utf-8")
        with sqlite3.connect(database_source) as connection:
            connection.execute("CREATE TABLE tracks (id TEXT PRIMARY KEY, title TEXT)")
            connection.execute("INSERT INTO tracks VALUES ('track-1', 'Fixture track')")
        create_bundle(state_source, database_source, self.state)
        result = self.run_gate(state_drill_fn=run_recovery_drill)
        self.assertEqual(result["decision"], "GO")
        self.assertEqual(self.release.call_count, 1)
        report = json.loads(
            (Path(result["evidence_directory"]) / "state-recovery-drill.json").read_text()
        )
        self.assertTrue(report["ok"])
        self.assertEqual(report["scope"], "isolated_temporary_restore")

    def test_state_drill_exception_is_redacted_and_blocks_release(self):
        result = self.run_gate(
            state_drill_fn=lambda archive: (_ for _ in ()).throw(OSError("private backup path"))
        )
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(self.release.call_count, 0)
        report_path = Path(result["evidence_directory"]) / "state-recovery-drill.json"
        rendered = report_path.read_text()
        self.assertNotIn("private backup path", rendered)
        self.assertFalse(json.loads(rendered)["ok"])

    def test_corrupt_state_bundle_blocks_release(self):
        self.state_drill = lambda archive: {"ok": False, "checks": [{"name": "isolated_restore", "ok": False}]}
        result = self.run_gate()
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(self.release.call_count, 0)

    def test_failed_isolated_state_restore_blocks_release(self):
        result = self.run_gate(
            state_drill_fn=lambda archive: {"ok": False, "checks": [{"name": "restore", "ok": False}]}
        )
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(self.release.call_count, 0)
        report = json.loads(
            (Path(result["evidence_directory"]) / "state-recovery-drill.json").read_text()
        )
        self.assertFalse(report["ok"])

    def test_failed_isolated_media_restore_blocks_release(self):
        result = self.run_gate(media_drill_fn=lambda path: {"ok": False, "checks": []})
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(self.release.call_count, 0)

    def test_invalid_audit_chain_blocks_release(self):
        api = lambda base, token, path: (
            {"valid": False} if path == "/api/v2/audit/verify" else
            {"summary": {"sources": {"engine_health": True,
                                     "independent_monitor": True,
                                     "public_audio_watchdog": True}}}
        )
        result = self.run_gate(api_get_fn=api)
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(self.release.call_count, 0)

    def test_missing_incident_source_blocks_release(self):
        api = lambda base, token, path: (
            {"valid": True} if path == "/api/v2/audit/verify" else
            {"summary": {"sources": {"engine_health": True,
                                     "independent_monitor": False,
                                     "public_audio_watchdog": True}}}
        )
        result = self.run_gate(api_get_fn=api)
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(self.release.call_count, 0)

    def test_host_readiness_failure_blocks_release(self):
        result = self.run_gate(readiness_fn=lambda **kwargs: {"ready": False})
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(self.release.call_count, 0)


    def test_stale_watchdog_blocks_public_release_even_when_event_source_exists(self):
        self.watchdog_status = lambda **kwargs: {
            "available": True, "stale": True, "state": "healthy",
            "service": "rf983-stream-watchdog", "checks": 4, "age_seconds": 900,
            "last_probe": {"ok": True, "audio_decoded": True, "silence_checked": True, "decoded_seconds": 8},
        }
        result = self.run_gate()
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(self.release.call_count, 0)
        self.assertFalse(next(x for x in result["checks"] if x["name"] == "public_audio_watchdog_health")["ok"])

    def test_unhealthy_or_incomplete_watchdog_evidence_blocks_release(self):
        invalid = [
            {"available": True, "stale": False, "state": "offline",
             "service": "rf983-stream-watchdog", "checks": 4,
             "last_probe": {"ok": False, "audio_decoded": False, "silence_checked": False, "decoded_seconds": 0}},
            {"available": True, "stale": False, "state": "healthy",
             "service": "rf983-stream-watchdog", "checks": 4,
             "last_probe": {"ok": True, "audio_decoded": False, "silence_checked": True, "decoded_seconds": 8}},
            {"available": True, "stale": False, "state": "healthy",
             "service": "rf983-stream-watchdog", "checks": 4,
             "last_probe": {"ok": True, "audio_decoded": True, "silence_checked": False, "decoded_seconds": 8}},
            {"available": True, "stale": False, "state": "healthy",
             "service": "unexpected-service", "checks": 4,
             "last_probe": {"ok": True, "audio_decoded": True, "silence_checked": True, "decoded_seconds": 8}},
            {"available": True, "stale": False, "state": "healthy",
             "service": "rf983-stream-watchdog", "checks": 0,
             "last_probe": {"ok": True, "audio_decoded": True, "silence_checked": True, "decoded_seconds": 8}},
            {"available": False, "stale": True, "state": "unknown", "last_probe": {}},
        ]
        for report in invalid:
            with self.subTest(report=report):
                self.watchdog_status = lambda **kwargs: report
                result = self.run_gate()
                self.assertEqual(result["decision"], "NO_GO")
                self.assertEqual(self.release.call_count, 0)

    def test_public_stream_no_go_propagates(self):
        self.release.return_value = {"ok": False, "gate_exit_code": 1}
        result = self.run_gate()
        self.assertEqual(result["decision"], "NO_GO")
        self.assertFalse(next(x for x in result["checks"] if x["name"] == "public_stream_release_gate")["ok"])

    def test_acceptance_reports_are_owner_only_and_do_not_copy_secrets(self):
        result = self.run_gate()
        root = Path(result["evidence_directory"])
        report_text = (root / "acceptance-report.json").read_text()
        self.assertNotIn("x" * 48, report_text)
        self.assertNotIn("listener.invalid", report_text)
        if os.name == "posix":
            import stat
            self.assertEqual(stat.S_IMODE((root / "acceptance-report.json").stat().st_mode), 0o600)

    def test_api_helper_rejects_non_loopback_control_endpoint(self):
        with self.assertRaises(ValueError):
            _api_get("https://example.com", "x" * 48, "/api/v2/audit/verify")

    def test_newest_backup_ignores_symlink_archives(self):
        link = self.state / "rf983-backup-20261220T130000000000Z.zip"
        link.symlink_to(next(self.state.iterdir()))
        selected = _newest(self.state, STATE_NAME)
        self.assertEqual(selected.name, "rf983-backup-20261220T120000000000Z.zip")

    def test_acceptance_rejects_symlinked_parent_output_directory(self):
        real_parent = self.root / "real-parent"
        real_parent.mkdir()
        linked_parent = self.root / "linked-parent"
        linked_parent.symlink_to(real_parent, target_is_directory=True)
        with self.assertRaisesRegex(PermissionError, "symbolic links"):
            self.run_gate(output_dir=linked_parent / "evidence")


    def test_cli_prefers_canonical_public_stream_url_and_supports_legacy_fallback(self):
        cases = (
            (
                {"RF983_PUBLIC_STREAM_URL": "https://radio.rf983.in/stream"},
                "https://radio.rf983.in/stream",
            ),
            (
                {"STREAM_URL": "https://legacy.rf983.in/stream"},
                "https://legacy.rf983.in/stream",
            ),
            (
                {
                    "RF983_PUBLIC_STREAM_URL": "https://radio.rf983.in/stream",
                    "STREAM_URL": "https://legacy.rf983.in/stream",
                },
                "https://radio.rf983.in/stream",
            ),
        )
        for environment, expected in cases:
            with self.subTest(environment=environment):
                with patch.dict(os.environ, environment, clear=True), patch("sys.argv", ["full_operational_acceptance.py"]), patch(
                    "full_operational_acceptance.run_operational_acceptance",
                    return_value={"ok": True, "decision": "GO"},
                ) as runner:
                    self.assertEqual(main(), 0)
                    self.assertEqual(runner.call_args.kwargs["stream_url"], expected)


    def test_launch_acceptance_document_describes_mandatory_clock_gate(self):
        launch_doc = Path(__file__).resolve().parents[1] / "LAUNCH-ACCEPTANCE.md"
        content = launch_doc.read_text(encoding="utf-8")
        for required in (
            "## Mandatory host clock synchronization gate",
            "`host_clock_synchronization`",
            "`host-clock-sync.json`",
            "NO_GO",
            "HOST-CLOCK-SYNCHRONIZATION.md",
        ):
            with self.subTest(required=required):
                self.assertIn(required, content)


if __name__ == "__main__":
    unittest.main()
