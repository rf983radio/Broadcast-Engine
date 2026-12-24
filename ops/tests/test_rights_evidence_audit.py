import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rights_evidence_audit import audit_evidence_files


class RightsEvidenceAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.evidence = self.root / "evidence"
        self.evidence.mkdir()
        if os.name == "posix":
            self.evidence.chmod(0o700)
        self.document = self.evidence / "agreements" / "licence.pdf"
        self.document.parent.mkdir()
        if os.name == "posix":
            self.document.parent.chmod(0o700)
        self.document.write_bytes(b"%PDF-1.7\nRF983 private licence evidence\n")
        if os.name == "posix":
            self.document.chmod(0o600)
        self.registry = self.root / "rights.json"
        self.write_registry()

    def write_registry(self, **changes):
        entry = {
            "path": "music/song.mp3",
            "evidence_file": "agreements/licence.pdf",
            "evidence_sha256": hashlib.sha256(self.document.read_bytes()).hexdigest(),
        }
        entry.update(changes)
        self.registry.write_text(json.dumps({
            "schema_version": 1, "assets": [entry],
        }), encoding="utf-8")
        if os.name == "posix":
            self.registry.chmod(0o600)

    def audit(self):
        return audit_evidence_files(self.registry, self.evidence)

    def test_valid_private_evidence_and_digest_pass(self):
        report = self.audit()
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["summary"], {"passed": 1, "failed": 0, "total": 1})

    def test_modified_evidence_fails_digest(self):
        self.document.write_bytes(b"changed evidence")
        if os.name == "posix":
            self.document.chmod(0o600)
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertEqual(report["checks"][0]["code"], "sha256_mismatch")

    def test_missing_evidence_fails_closed(self):
        self.document.unlink()
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertEqual(report["checks"][0]["code"], "evidence_unavailable")

    def test_missing_hash_or_file_reference_fails_closed(self):
        self.write_registry(evidence_sha256="")
        self.assertFalse(self.audit()["ok"])
        self.write_registry(evidence_file="")
        self.assertFalse(self.audit()["ok"])

    def test_path_traversal_is_rejected(self):
        self.write_registry(evidence_file="../outside.pdf")
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertEqual(report["checks"][0]["code"], "evidence_unavailable")

    def test_symlinked_evidence_file_is_rejected(self):
        target = self.root / "outside.pdf"
        target.write_bytes(self.document.read_bytes())
        self.document.unlink()
        self.document.symlink_to(target)
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertEqual(report["checks"][0]["code"], "evidence_unavailable")

    def test_group_or_world_readable_evidence_is_rejected(self):
        if os.name != "posix":
            self.skipTest("POSIX permissions are not available")
        self.document.chmod(0o644)
        self.assertFalse(self.audit()["ok"])

    def test_service_group_readable_registry_is_accepted(self):
        if os.name != "posix":
            self.skipTest("POSIX permissions are not available")
        self.registry.chmod(0o640)
        self.assertTrue(self.audit()["ok"])

    def test_world_readable_registry_is_rejected(self):
        if os.name != "posix":
            self.skipTest("POSIX permissions are not available")
        self.registry.chmod(0o644)
        with self.assertRaises(PermissionError):
            self.audit()

    def test_non_private_evidence_root_is_rejected(self):
        if os.name != "posix":
            self.skipTest("POSIX permissions are not available")
        self.evidence.chmod(0o755)
        with self.assertRaises(PermissionError):
            self.audit()

    def test_backslash_paths_are_rejected(self):
        self.write_registry(evidence_file="agreements\\\\licence.pdf")
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertEqual(report["checks"][0]["code"], "evidence_unavailable")

    def test_symlinked_evidence_root_ancestor_is_rejected(self):
        alias = self.root / "alias"
        try:
            alias.symlink_to(self.root, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("directory symlinks are unavailable")
        with self.assertRaises(OSError):
            audit_evidence_files(self.registry, alias / "evidence")

    def test_symlinked_registry_is_rejected(self):
        target = self.root / "actual-rights.json"
        target.write_bytes(self.registry.read_bytes())
        if os.name == "posix":
            target.chmod(0o600)
        linked = self.root / "linked-rights.json"
        linked.symlink_to(target)
        with self.assertRaises(OSError):
            audit_evidence_files(linked, self.evidence)

    def test_duplicate_registry_keys_are_rejected(self):
        self.registry.write_text(
            '{"schema_version":1,"schema_version":1,"assets":[]}',
            encoding="utf-8",
        )
        if os.name == "posix":
            self.registry.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "duplicate JSON object key"):
            self.audit()

    def test_duplicate_asset_entries_fail(self):
        data = json.loads(self.registry.read_text(encoding="utf-8"))
        data["assets"].append(dict(data["assets"][0]))
        self.registry.write_text(json.dumps(data), encoding="utf-8")
        if os.name == "posix":
            self.registry.chmod(0o600)
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertEqual(report["summary"]["failed"], 1)


if __name__ == "__main__":
    unittest.main()
