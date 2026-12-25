import hashlib, json, os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from verify_operational_acceptance import ARTIFACT_FILES, verify_operational_acceptance

class OperationalAcceptanceEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "acceptance-20261221T120000000000Z"
        self.root.mkdir(mode=0o700)
        if os.name == "posix":
            self.root.chmod(0o700)
        manifest = []
        for name, filename in ARTIFACT_FILES.items():
            path = self.root / filename
            payload = {"name": name, "ok": True}
            if name == "runtime_rights_acceptance":
                payload = {"schema_version": 1, "ok": True, "checks": []}
            elif name == "host_clock_sync":
                payload = {
                    "schema_version": 1, "ok": True,
                    "checks": [{"name": "system_clock_synchronized", "ok": True}],
                }
            elif name == "public_audio_watchdog":
                payload = {
                    "available": True, "stale": False, "state": "healthy",
                    "service": "rf983-stream-watchdog", "probe_ok": True,
                    "age_seconds": 12, "completed_checks": 4,
                    "audio_decoded": True, "silence_checked": True, "decoded_seconds": 8,
                }
            path.write_text(json.dumps(payload), encoding="utf-8")
            if os.name == "posix":
                path.chmod(0o600)
            raw = path.read_bytes()
            manifest.append({"name": name, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()})
        self.report = {
            "schema_version": 1, "generated_at": "2026-12-21T12:00:00+00:00",
            "decision": "GO", "ok": True,
            "summary": {"passed": 10, "failed": 0, "total": 10},
            "checks": [
                {"name": name, "ok": True} for name in (
                    "host_runtime_readiness", "runtime_broadcast_rights", "backup_freshness",
                    "state_backup_recovery", "media_backup_recovery", "operator_audit_integrity",
                    "incident_source_availability", "host_clock_synchronization",
                    "public_audio_watchdog_health", "public_stream_release_gate",
                )
            ],
            "artifacts": manifest, "evidence_directory": str(self.root),
        }
        self.write_report()

    def write_report(self):
        path = self.root / "acceptance-report.json"
        path.write_text(json.dumps(self.report), encoding="utf-8")
        if os.name == "posix":
            path.chmod(0o600)

    def test_valid_go_bundle_verifies_all_fixed_artifacts(self):
        result = verify_operational_acceptance(self.root)
        self.assertTrue(result["verified"])
        self.assertEqual(result["decision"], "GO")
        self.assertEqual(len(result["artifacts"]), 10)

    def test_no_go_bundle_can_be_integrity_verified(self):
        self.report["checks"][2]["ok"] = False
        self.report["decision"] = "NO_GO"
        self.report["ok"] = False
        self.report["summary"] = {"passed": 9, "failed": 1, "total": 10}
        self.write_report()
        result = verify_operational_acceptance(self.root)
        self.assertTrue(result["verified"])
        self.assertEqual(result["decision"], "NO_GO")

    def test_missing_host_clock_evidence_is_rejected(self):
        (self.root / "host-clock-sync.json").unlink()
        with self.assertRaises(OSError):
            verify_operational_acceptance(self.root)

    def test_missing_watchdog_evidence_is_rejected(self):
        (self.root / "public-audio-watchdog.json").unlink()
        with self.assertRaises(OSError):
            verify_operational_acceptance(self.root)

    def test_clock_gate_must_match_clock_evidence(self):
        path = self.root / "host-clock-sync.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["ok"] = False
        path.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "internally inconsistent|check conflicts"):
            verify_operational_acceptance(self.root)

    def test_watchdog_gate_must_match_watchdog_evidence(self):
        path = self.root / "public-audio-watchdog.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["stale"] = True
        path.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "watchdog check conflicts"):
            verify_operational_acceptance(self.root)

    def test_tampered_artifact_is_rejected(self):
        (self.root / "readiness.json").write_text('{"tampered":true}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "integrity"):
            verify_operational_acceptance(self.root)

    def test_missing_artifact_is_rejected(self):
        (self.root / "readiness.json").unlink()
        with self.assertRaises(OSError):
            verify_operational_acceptance(self.root)

    def test_symlink_artifact_is_rejected(self):
        target = self.root / "outside.json"
        target.write_text("{}", encoding="utf-8")
        if os.name == "posix":
            target.chmod(0o600)
        (self.root / "readiness.json").unlink()
        (self.root / "readiness.json").symlink_to(target)
        with self.assertRaises(OSError):
            verify_operational_acceptance(self.root)

    def test_duplicate_manifest_item_is_rejected(self):
        self.report["artifacts"].append(dict(self.report["artifacts"][0]))
        self.write_report()
        with self.assertRaisesRegex(ValueError, "manifest"):
            verify_operational_acceptance(self.root)

    def test_manifest_path_injection_is_rejected(self):
        self.report["artifacts"][0]["name"] = "../outside"
        self.write_report()
        with self.assertRaisesRegex(ValueError, "unknown or duplicate"):
            verify_operational_acceptance(self.root)

    def test_summary_mismatch_is_rejected(self):
        self.report["summary"]["passed"] = 1
        self.write_report()
        with self.assertRaisesRegex(ValueError, "summary"):
            verify_operational_acceptance(self.root)

    def test_decision_mismatch_is_rejected(self):
        self.report["decision"] = "NO_GO"
        self.write_report()
        with self.assertRaisesRegex(ValueError, "decision"):
            verify_operational_acceptance(self.root)

    def test_duplicate_check_names_are_rejected(self):
        self.report["checks"][1]["name"] = "host_runtime_readiness"
        self.write_report()
        with self.assertRaisesRegex(ValueError, "unique"):
            verify_operational_acceptance(self.root)

    def test_naive_timestamp_is_rejected(self):
        self.report["generated_at"] = "2026-12-21T12:00:00"
        self.write_report()
        with self.assertRaisesRegex(ValueError, "timezone"):
            verify_operational_acceptance(self.root)

    def test_group_or_world_readable_evidence_is_rejected(self):
        if os.name != "posix":
            self.skipTest("POSIX permissions")
        (self.root / "readiness.json").chmod(0o644)
        with self.assertRaises(PermissionError):
            verify_operational_acceptance(self.root)

    def test_symlink_evidence_directory_is_rejected(self):
        link = self.root.parent / "linked"
        link.symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "directory"):
            verify_operational_acceptance(link)


    def test_unhashable_manifest_name_is_rejected_cleanly(self):
        self.report["artifacts"][0]["name"] = ["readiness"]
        self.write_report()
        with self.assertRaisesRegex(ValueError, "unknown or duplicate"):
            verify_operational_acceptance(self.root)

    def test_non_string_decision_is_rejected_cleanly(self):
        self.report["decision"] = ["GO"]
        self.write_report()
        with self.assertRaisesRegex(ValueError, "decision"):
            verify_operational_acceptance(self.root)

    def test_boolean_summary_count_is_rejected(self):
        self.report["summary"]["passed"] = True
        self.write_report()
        with self.assertRaisesRegex(ValueError, "summary"):
            verify_operational_acceptance(self.root)

    def test_symlinked_ancestor_of_evidence_directory_is_rejected(self):
        linked_parent = self.root.parent / "linked-parent"
        linked_parent.symlink_to(self.root.parent, target_is_directory=True)
        candidate = linked_parent / self.root.name
        with self.assertRaisesRegex(ValueError, "symbolic links"):
            verify_operational_acceptance(candidate)

if __name__ == "__main__":
    unittest.main()
