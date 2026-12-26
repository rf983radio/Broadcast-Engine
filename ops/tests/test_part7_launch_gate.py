import hashlib
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ops"))
from part7_launch_gate import REQUIRED_CHECKS, evaluate_manifest


class LaunchGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.now = datetime.fromisoformat("2026-12-26T20:00:00+05:30")
        self.manifest = {"checks": []}
        for check_id in REQUIRED_CHECKS:
            file = self.root / f"{check_id}.txt"
            file.write_text(f"synthetic evidence for {check_id}", encoding="utf-8")
            file.chmod(0o600)
            file.chmod(0o600)
            self.manifest["checks"].append({
                "check_id": check_id,
                "status": "PASS",
                "observed_at": self.now.isoformat(),
                "evidence_file": file.name,
                "sha256": hashlib.sha256(file.read_bytes()).hexdigest(),
                "verified_by": f"Reviewer {check_id}",
                "verifier_role": "independent_listener" if check_id == "independent_stream_probe" else "authorized_reviewer",
            })
        self.by_id = {item["check_id"]: item for item in self.manifest["checks"]}

    def tearDown(self):
        self.tmp.cleanup()

    def evaluate(self):
        return evaluate_manifest(self.manifest, self.root, at=self.now.isoformat())

    def test_complete_fresh_evidence_can_return_go(self):
        report = self.evaluate()
        self.assertEqual(report["decision"], "GO")
        self.assertEqual(report["passed_checks"], len(REQUIRED_CHECKS))
        self.assertFalse(report["blockers"])

    def test_missing_required_evidence_is_no_go(self):
        self.manifest["checks"] = [x for x in self.manifest["checks"] if x["check_id"] != "backup_restore"]
        report = self.evaluate()
        self.assertEqual(report["decision"], "NO-GO")
        self.assertIn("backup_restore:required_evidence_missing", report["blockers"])

    def test_failed_check_is_no_go(self):
        self.by_id["ci"]["status"] = "FAIL"
        self.assertEqual(self.evaluate()["decision"], "NO-GO")

    def test_stale_stream_probe_is_no_go(self):
        self.by_id["independent_stream_probe"]["observed_at"] = (self.now - timedelta(minutes=16)).isoformat()
        self.assertIn("independent_stream_probe:evidence_expired", self.evaluate()["blockers"])

    def test_future_evidence_is_no_go(self):
        self.by_id["ci"]["observed_at"] = (self.now + timedelta(minutes=1)).isoformat()
        self.assertIn("ci:evidence_timestamp_in_future", self.evaluate()["blockers"])

    def test_naive_timestamp_is_no_go(self):
        self.by_id["ci"]["observed_at"] = "2026-12-26T20:00:00"
        self.assertEqual(self.evaluate()["decision"], "NO-GO")

    def test_tampered_evidence_file_is_no_go(self):
        (self.root / self.by_id["ci"]["evidence_file"]).write_text("changed", encoding="utf-8")
        self.assertIn("ci:evidence_digest_mismatch", self.evaluate()["blockers"])

    def test_path_traversal_is_no_go(self):
        self.by_id["ci"]["evidence_file"] = "../outside.txt"
        self.assertIn("ci:evidence_path_outside_root", self.evaluate()["blockers"])

    def test_symlinked_evidence_file_is_no_go(self):
        target = self.root / self.by_id["ci"]["evidence_file"]
        alias = self.root / "ci-alias.txt"
        try:
            alias.symlink_to(target)
        except OSError as exc:
            self.skipTest(f"symlink creation unavailable: {exc}")
        self.by_id["ci"]["evidence_file"] = alias.name
        self.assertIn("ci:evidence_file_unsafe_or_unreadable", self.evaluate()["blockers"])

    def test_symlinked_evidence_directory_is_no_go(self):
        real_dir = self.root / "real"
        real_dir.mkdir()
        target = real_dir / "ci.txt"
        target.write_text("nested evidence", encoding="utf-8")
        target.chmod(0o600)
        target.chmod(0o600)
        alias_dir = self.root / "alias"
        try:
            alias_dir.symlink_to(real_dir, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"symlink creation unavailable: {exc}")
        self.by_id["ci"]["evidence_file"] = "alias/ci.txt"
        self.by_id["ci"]["sha256"] = hashlib.sha256(target.read_bytes()).hexdigest()
        self.assertIn("ci:evidence_file_unsafe_or_unreadable", self.evaluate()["blockers"])

    def test_editor_and_audio_reviewers_must_differ(self):
        self.by_id["audio_signoff"]["verified_by"] = self.by_id["editorial_signoff"]["verified_by"]
        self.assertIn("editorial_and_audio_reviewers_must_be_independent", self.evaluate()["blockers"])

    def test_stream_probe_must_be_independent_listener(self):
        self.by_id["independent_stream_probe"]["verifier_role"] = "broadcast_operator"
        self.assertIn("independent_stream_probe_requires_independent_listener_role", self.evaluate()["blockers"])

    def test_duplicate_check_ids_are_rejected(self):
        self.manifest["checks"].append(dict(self.by_id["ci"]))
        self.assertIn("ci:duplicate_check", self.evaluate()["blockers"])

    def test_unexpected_check_id_is_rejected(self):
        self.manifest["checks"].append({
            "check_id": "unreviewed_extra",
            "status": "PASS",
            "observed_at": self.now.isoformat(),
            "evidence_file": "extra.txt",
            "sha256": "c" * 64,
            "verified_by": "reviewer",
            "verifier_role": "reviewer",
        })
        self.assertIn("unreviewed_extra:unexpected_check_id", self.evaluate()["blockers"])
    def test_missing_manifest_checks_is_no_go(self):
        report = evaluate_manifest({}, self.root, at=self.now.isoformat())
        self.assertEqual(report["decision"], "NO-GO")
        self.assertIn("checks_must_be_a_list", report["blockers"])


if __name__ == "__main__":
    unittest.main()
