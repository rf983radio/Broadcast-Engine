import hashlib, json, os, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from release_evidence_verify import ARTIFACT_FILES, REQUIRED_CHECKS, verify_bundle

class ReleaseEvidenceVerifierTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "acceptance-20261222"
        self.root.mkdir(mode=0o700)
        self.now = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
        self.artifacts = []
        for name, filename in ARTIFACT_FILES.items():
            payload = json.dumps({"fixture": name}, sort_keys=True).encode()
            (self.root / filename).write_bytes(payload)
            self.artifacts.append({"name": name, "bytes": len(payload),
                                  "sha256": hashlib.sha256(payload).hexdigest()})
        self.report_path = self.root / "acceptance-report.json"
        self.report = {
            "schema_version": 1, "generated_at": self.now.isoformat(),
            "decision": "GO", "ok": True,
            "summary": {"passed": 8, "failed": 0, "total": 8},
            "checks": [{"name": name, "ok": True} for name in sorted(REQUIRED_CHECKS)],
            "artifacts": self.artifacts, "evidence_directory": str(self.root),
        }
        self.write_report()
    def tearDown(self): self.temp.cleanup()
    def write_report(self):
        self.report_path.write_text(json.dumps(self.report), encoding="utf-8")
        if os.name == "posix":
            os.chmod(self.root, 0o700); os.chmod(self.report_path, 0o600)
            for filename in ARTIFACT_FILES.values(): os.chmod(self.root / filename, 0o600)
    def test_valid_bundle_passes_without_authorising_broadcast(self):
        result = verify_bundle(self.report_path, now=self.now + timedelta(minutes=1))
        self.assertTrue(result["ok"]); self.assertEqual(result["checks_verified"], 8)
        self.assertEqual(result["artifacts_verified"], 8); self.assertFalse(result["broadcast_authorized"])
    def test_stale_bundle_fails(self):
        with self.assertRaisesRegex(ValueError, "stale"):
            verify_bundle(self.report_path, now=self.now + timedelta(days=2))
    def test_future_timestamp_fails(self):
        with self.assertRaisesRegex(ValueError, "future"):
            verify_bundle(self.report_path, now=self.now - timedelta(minutes=2))
    def test_naive_timestamp_fails(self):
        self.report["generated_at"] = "2026-12-22T12:00:00"; self.write_report()
        with self.assertRaisesRegex(ValueError, "timezone"): verify_bundle(self.report_path, now=self.now)
    def test_no_go_report_fails(self):
        self.report["decision"] = "NO_GO"; self.report["ok"] = False; self.write_report()
        with self.assertRaisesRegex(ValueError, "not_go"): verify_bundle(self.report_path, now=self.now)
    def test_failed_gate_fails_even_if_summary_claims_go(self):
        self.report["checks"][0]["ok"] = False; self.write_report()
        with self.assertRaisesRegex(ValueError, "failed_check"): verify_bundle(self.report_path, now=self.now)
    def test_missing_or_duplicate_check_fails(self):
        self.report["checks"].pop(); self.write_report()
        with self.assertRaisesRegex(ValueError, "check_set"): verify_bundle(self.report_path, now=self.now)
    def test_artifact_tampering_fails(self):
        path = self.root / ARTIFACT_FILES["readiness"]; path.write_text("tampered")
        if os.name == "posix": os.chmod(path, 0o600)
        with self.assertRaisesRegex(ValueError, "integrity_mismatch"): verify_bundle(self.report_path, now=self.now)
    def test_duplicate_artifact_name_fails(self):
        self.report["artifacts"][1]["name"] = self.report["artifacts"][0]["name"]; self.write_report()
        with self.assertRaisesRegex(ValueError, "manifest_name_invalid"): verify_bundle(self.report_path, now=self.now)
    def test_manifest_missing_artifact_fails(self):
        self.report["artifacts"].pop(); self.write_report()
        with self.assertRaisesRegex(ValueError, "manifest_incomplete"): verify_bundle(self.report_path, now=self.now)
    def test_report_path_symlink_fails(self):
        link = self.root / "linked-report.json"; link.symlink_to(self.report_path)
        with self.assertRaisesRegex(ValueError, "symlink"): verify_bundle(link, now=self.now)
    def test_artifact_symlink_fails(self):
        target = self.root / ARTIFACT_FILES["readiness"]; replacement = self.root / "outside.json"
        replacement.write_text(target.read_text()); target.unlink(); target.symlink_to(replacement)
        with self.assertRaisesRegex(ValueError, "symlink"): verify_bundle(self.report_path, now=self.now)
    def test_insecure_permissions_fail(self):
        if os.name == "posix":
            os.chmod(self.report_path, 0o644)
            with self.assertRaisesRegex(ValueError, "owner_only"): verify_bundle(self.report_path, now=self.now)
    def test_wrong_evidence_directory_binding_fails(self):
        self.report["evidence_directory"] = str(self.root.parent); self.write_report()
        with self.assertRaisesRegex(ValueError, "binding_mismatch"): verify_bundle(self.report_path, now=self.now)
    def test_duplicate_json_keys_fail(self):
        self.report_path.write_text('{"schema_version":1,"schema_version":1}')
        if os.name == "posix": os.chmod(self.report_path, 0o600)
        with self.assertRaisesRegex(ValueError, "duplicate_json_key"): verify_bundle(self.report_path, now=self.now)

if __name__ == "__main__": unittest.main()
