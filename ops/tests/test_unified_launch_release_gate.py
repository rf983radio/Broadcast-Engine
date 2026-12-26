import hashlib
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

OPS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(OPS))
from unified_launch_release_gate import (
    REQUIRED_OPERATIONAL_ARTIFACTS,
    REQUIRED_OPERATIONAL_CHECKS,
    REQUIRED_TOP_LEVEL,
    SECTION_KEYS,
    evaluate_unified_release,
)
from evidence_bundle_seal import seal_bundle, verify_bundle
from part7_launch_gate import REQUIRED_CHECKS


class UnifiedLaunchReleaseGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / "bundle"
        self.root.mkdir(mode=0o700)
        self.evidence_root = self.root / "evidence"
        self.evidence_root.mkdir(mode=0o700)
        self.key = self.base / "seal.key"
        self.key.write_bytes(bytes(range(32)))
        self.key.chmod(0o600)
        self.now = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(seconds=5)
        self.manifest = {"checks": []}
        for check_id in REQUIRED_CHECKS:
            path = self.evidence_root / (check_id + ".txt")
            path.write_text("evidence:" + check_id, encoding="utf-8")
            path.chmod(0o600)
            self.manifest["checks"].append({
                "check_id": check_id, "status": "PASS",
                "observed_at": self.now.isoformat(),
                "evidence_file": path.name,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "verified_by": "Reviewer " + check_id,
                "verifier_role": "independent_listener" if check_id == "independent_stream_probe" else "authorized_reviewer",
            })

        self.launch = {
            "schema_version": 2,
            "generated_at": self.now.isoformat(),
            "decision": "GO",
            "ok": True,
            "summary": {"passed": 5, "failed": 0, "total": 5},
            "checks": [
                {"name": name, "ok": True, "detail": "synthetic pass"}
                for name in REQUIRED_TOP_LEVEL
            ],
        }
        for key in SECTION_KEYS.values():
            expected = REQUIRED_OPERATIONAL_CHECKS if key == "operational_acceptance" else {key + "_check"}
            checks = [{"name": name, "ok": True, "detail": "synthetic pass"} for name in expected]
            section = {
                "ok": True, "decision": "GO",
                "checked_at": self.now.isoformat(),
                "summary": {"passed": len(checks), "failed": 0, "total": len(checks)},
                "checks": checks,
            }
            if key == "website_deployment":
                section["source_revision"] = "a" * 40
            if key == "operational_acceptance":
                section["artifacts"] = [
                    {"name": name, "bytes": 128, "sha256": "b" * 64}
                    for name in REQUIRED_OPERATIONAL_ARTIFACTS
                ]
            self.launch[key] = section

        self.launch_path = self.root / "launch-report.json"
        self.manifest_path = self.root / "part7-evidence.json"

    def seal_inputs(self):
        self.launch_path.write_text(json.dumps(self.launch), encoding="utf-8")
        self.manifest_path.write_text(json.dumps(self.manifest), encoding="utf-8")
        self.launch_path.chmod(0o600)
        self.manifest_path.chmod(0o600)
        for item in self.manifest["checks"]:
            evidence = self.evidence_root / item["evidence_file"]
            if evidence.is_file() and not evidence.is_symlink():
                evidence.chmod(0o600)
        paths = ["launch-report.json", "part7-evidence.json"] + [
            "evidence/" + item["evidence_file"] for item in self.manifest["checks"]
        ]
        seal_bundle(str(self.root), str(self.key), paths, "evidence-seal.json")

    def evaluate(self):
        self.seal_inputs()
        return evaluate_unified_release(
            self.launch_path, self.manifest_path, self.evidence_root,
            self.root, self.key, at=self.now.isoformat(),
        )

    def test_all_part7_and_part8_evidence_passes_under_hmac_seal(self):
        report = self.evaluate()
        self.assertEqual(report["decision"], "GO", report["blockers"])
        self.assertTrue(report["evidence_seal"]["verified"])
        self.assertFalse(report["blockers"])
        self.assertEqual(report["part7_evidence_summary"]["passed"], len(REQUIRED_CHECKS))

    def test_missing_part7_backup_evidence_is_no_go(self):
        self.manifest["checks"] = [x for x in self.manifest["checks"] if x["check_id"] != "backup_restore"]
        report = self.evaluate()
        self.assertEqual(report["decision"], "NO-GO")

    def test_tampered_part7_evidence_is_no_go(self):
        self.seal_inputs()
        path = self.evidence_root / self.manifest["checks"][0]["evidence_file"]
        path.write_text("tampered", encoding="utf-8")
        report = evaluate_unified_release(
            self.launch_path, self.manifest_path, self.evidence_root,
            self.root, self.key, at=self.now.isoformat(),
        )
        self.assertEqual(report["decision"], "NO-GO")

    def test_unexpected_part7_check_is_no_go(self):
        extra_file = self.evidence_root / "extra.txt"
        extra_file.write_text("unreviewed extra evidence", encoding="utf-8")
        extra_file.chmod(0o600)
        self.manifest["checks"].append({
            "check_id": "unreviewed_extra", "status": "PASS",
            "observed_at": self.now.isoformat(), "evidence_file": "extra.txt",
            "sha256": hashlib.sha256(extra_file.read_bytes()).hexdigest(),
            "verified_by": "reviewer", "verifier_role": "reviewer",
        })
        self.assertEqual(self.evaluate()["decision"], "NO-GO")

    def test_stale_part8_report_is_no_go(self):
        self.launch["generated_at"] = (self.now - timedelta(minutes=31)).isoformat()
        self.assertEqual(self.evaluate()["decision"], "NO-GO")

    def test_future_part8_report_is_no_go(self):
        self.launch["generated_at"] = (self.now + timedelta(minutes=1)).isoformat()
        self.assertEqual(self.evaluate()["decision"], "NO-GO")

    def test_missing_part8_top_level_gate_is_no_go(self):
        self.launch["checks"] = self.launch["checks"][:-1]
        self.launch["summary"] = {"passed": 4, "failed": 0, "total": 4}
        self.assertEqual(self.evaluate()["decision"], "NO-GO")

    def test_part8_top_level_failure_is_no_go(self):
        self.launch["checks"][0]["ok"] = False
        self.launch["summary"] = {"passed": 4, "failed": 1, "total": 5}
        self.launch["decision"] = "NO_GO"
        self.launch["ok"] = False
        self.assertEqual(self.evaluate()["decision"], "NO-GO")

    def test_missing_operational_check_is_no_go(self):
        section = self.launch["operational_acceptance"]
        section["checks"] = section["checks"][:-1]
        section["summary"] = {"passed": 9, "failed": 0, "total": 9}
        self.assertEqual(self.evaluate()["decision"], "NO-GO")

    def test_missing_operational_artifact_is_no_go(self):
        self.launch["operational_acceptance"]["artifacts"].pop()
        self.assertEqual(self.evaluate()["decision"], "NO-GO")

    def test_zero_byte_operational_artifact_is_no_go(self):
        self.launch["operational_acceptance"]["artifacts"][0]["bytes"] = 0
        self.assertEqual(self.evaluate()["decision"], "NO-GO")

    def test_skipped_section_is_no_go(self):
        self.launch["public_live_api"]["skipped"] = True
        self.assertEqual(self.evaluate()["decision"], "NO-GO")

    def test_missing_timezone_is_no_go(self):
        self.launch["public_content_feeds"]["checked_at"] = "2026-12-26T20:00:00"
        self.assertEqual(self.evaluate()["decision"], "NO-GO")

    def test_editor_and_audio_identity_collision_is_no_go(self):
        for item in self.manifest["checks"]:
            if item["check_id"] == "audio_signoff":
                item["verified_by"] = "Reviewer editorial_signoff"
        self.assertEqual(self.evaluate()["decision"], "NO-GO")

    def test_wrong_hmac_key_is_no_go(self):
        self.seal_inputs()
        wrong_key = self.root / "wrong.key"
        wrong_key.write_bytes(b"z" * 32)
        wrong_key.chmod(0o600)
        report = evaluate_unified_release(
            self.launch_path, self.manifest_path, self.evidence_root,
            self.root, wrong_key, at=self.now.isoformat(),
        )
        self.assertEqual(report["decision"], "NO-GO")

    def test_unsealed_report_is_no_go(self):
        self.seal_inputs()
        extra = self.root / "unsealed-report.json"
        extra.write_text("{}", encoding="utf-8")
        report = evaluate_unified_release(
            extra, self.manifest_path, self.evidence_root,
            self.root, self.key, at=self.now.isoformat(),
        )
        self.assertEqual(report["decision"], "NO-GO")


    def test_symlinked_part7_evidence_alias_is_no_go(self):
        first = self.manifest["checks"][0]
        target_item = self.manifest["checks"][1]
        target = self.evidence_root / target_item["evidence_file"]
        alias_name = "evidence-alias.txt"
        alias = self.evidence_root / alias_name
        try:
            alias.symlink_to(target)
        except OSError as exc:
            self.skipTest(f"symlink creation unavailable: {exc}")

        first["evidence_file"] = alias_name
        first["sha256"] = hashlib.sha256(target.read_bytes()).hexdigest()
        self.launch_path.write_text(json.dumps(self.launch), encoding="utf-8")
        self.manifest_path.write_text(json.dumps(self.manifest), encoding="utf-8")
        self.launch_path.chmod(0o600)
        self.manifest_path.chmod(0o600)
        for item in self.manifest["checks"]:
            evidence = self.evidence_root / item["evidence_file"]
            if evidence.is_file() and not evidence.is_symlink():
                evidence.chmod(0o600)
        sealed_evidence = {
            "evidence/" + (
                target_item["evidence_file"] if item is first else item["evidence_file"]
            )
            for item in self.manifest["checks"]
        }
        paths = ["launch-report.json", "part7-evidence.json"] + sorted(sealed_evidence)
        # Seal the underlying target, not the symlink alias. Keep every
        # selected artifact private to satisfy the evidence-seal contract.
        for relative_path in paths:
            (self.root / relative_path).chmod(0o600)
        seal_bundle(str(self.root), str(self.key), paths, "evidence-seal.json")
        report = evaluate_unified_release(
            self.launch_path, self.manifest_path, self.evidence_root,
            self.root, self.key, at=self.now.isoformat(),
        )
        self.assertEqual(report["decision"], "NO-GO")
        self.assertTrue(any("symlink" in blocker.lower() for blocker in report["blockers"]))

    def test_symlinked_seal_root_is_no_go(self):
        self.seal_inputs()
        alias = self.base / "bundle-alias"
        try:
            alias.symlink_to(self.root, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"symlink creation unavailable: {exc}")
        report = evaluate_unified_release(
            self.launch_path, self.manifest_path, self.evidence_root,
            alias, self.key, at=self.now.isoformat(),
        )
        self.assertEqual(report["decision"], "NO-GO")

    def test_symlinked_seal_key_is_no_go(self):
        self.seal_inputs()
        alias = self.base / "key-alias"
        try:
            alias.symlink_to(self.key)
        except OSError as exc:
            self.skipTest(f"symlink creation unavailable: {exc}")
        report = evaluate_unified_release(
            self.launch_path, self.manifest_path, self.evidence_root,
            self.root, alias, at=self.now.isoformat(),
        )
        self.assertEqual(report["decision"], "NO-GO")

    def test_symlinked_evidence_root_is_no_go(self):
        self.seal_inputs()
        alias = self.root / "evidence-alias"
        try:
            alias.symlink_to(self.evidence_root, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"symlink creation unavailable: {exc}")
        report = evaluate_unified_release(
            self.launch_path, self.manifest_path, alias,
            self.root, self.key, at=self.now.isoformat(),
        )
        self.assertEqual(report["decision"], "NO-GO")

    def test_symlinked_sealed_report_is_no_go(self):
        self.seal_inputs()
        alias = self.root / "launch-report-alias.json"
        try:
            alias.symlink_to(self.launch_path)
        except OSError as exc:
            self.skipTest(f"symlink creation unavailable: {exc}")
        report = evaluate_unified_release(
            alias, self.manifest_path, self.evidence_root,
            self.root, self.key, at=self.now.isoformat(),
        )
        self.assertEqual(report["decision"], "NO-GO")


    def test_signing_key_inside_bundle_is_rejected(self):
        internal_key = self.root / "inside.key"
        internal_key.write_bytes(self.key.read_bytes())
        internal_key.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "outside the evidence root"):
            seal_bundle(str(self.root), str(internal_key), ["launch-report.json"], "evidence-seal.json")

    def test_verification_rejects_key_moved_inside_bundle(self):
        self.seal_inputs()
        internal_key = self.root / "inside.key"
        internal_key.write_bytes(self.key.read_bytes())
        internal_key.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "outside the evidence root"):
            verify_bundle(str(self.root), str(internal_key), "evidence-seal.json")

    def test_hard_linked_signing_key_is_rejected(self):
        alias = self.base / "seal-key-alias"
        os.link(self.key, alias)
        with self.assertRaisesRegex(ValueError, "additional hard links"):
            seal_bundle(str(self.root), str(self.key), ["launch-report.json"], "evidence-seal.json")

    def test_fifo_artifact_is_rejected_without_blocking(self):
        self.seal_inputs()
        artifact = self.evidence_root / self.manifest["checks"][0]["evidence_file"]
        artifact.unlink()
        os.mkfifo(artifact, 0o600)
        with self.assertRaises(ValueError):
            verify_bundle(str(self.root), str(self.key), "evidence-seal.json")

    def test_fifo_seal_manifest_is_rejected_without_blocking(self):
        self.seal_inputs()
        seal_manifest = self.root / "evidence-seal.json"
        seal_manifest.unlink()
        os.mkfifo(seal_manifest, 0o600)
        with self.assertRaises(ValueError):
            verify_bundle(str(self.root), str(self.key), "evidence-seal.json")

    def test_fifo_hmac_key_is_rejected_without_blocking(self):
        self.seal_inputs()
        fifo_key = self.base / "fifo-key"
        os.mkfifo(fifo_key, 0o600)
        report = evaluate_unified_release(
            self.launch_path, self.manifest_path, self.evidence_root,
            self.root, fifo_key, at=self.now.isoformat(),
        )
        self.assertEqual(report["decision"], "NO-GO")


if __name__ == "__main__":
    unittest.main()
