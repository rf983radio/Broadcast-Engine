import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from evidence_bundle_seal import seal_bundle, verify_bundle


class EvidenceBundleSealTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "evidence"
        self.root.mkdir(mode=0o700)
        self.key = self.base / "seal.key"
        self.key.write_bytes(bytes(range(32)))
        self.key.chmod(0o600)
        (self.root / "host.json").write_text('{"host":"pass"}', encoding="utf-8")
        (self.root / "host.json").chmod(0o600)
        (self.root / "stream").mkdir()
        (self.root / "stream" / "audio.json").write_text('{"decoded":true}', encoding="utf-8")
        (self.root / "stream" / "audio.json").chmod(0o600)

    def seal(self, *paths):
        return seal_bundle(str(self.root), str(self.key), list(paths), "evidence-seal.json")

    def verify(self):
        return verify_bundle(str(self.root), str(self.key), "evidence-seal.json")

    def test_seal_and_verify_multiple_artifacts(self):
        result = self.seal("host.json", "stream/audio.json")
        self.assertEqual(result["decision"], "SEALED")
        self.assertEqual(self.verify()["decision"], "VERIFIED")
        manifest = json.loads((self.root / "evidence-seal.json").read_text())
        self.assertEqual([item["path"] for item in manifest["files"]], ["host.json", "stream/audio.json"])
        self.assertEqual(stat.S_IMODE((self.root / "evidence-seal.json").stat().st_mode), 0o600)

    def test_group_or_world_accessible_artifact_is_rejected_when_sealing(self):
        artifact = self.root / "host.json"
        for mode in (0o640, 0o604, 0o644):
            with self.subTest(mode=oct(mode)):
                artifact.chmod(mode)
                with self.assertRaisesRegex(ValueError, "operator-owned and private"):
                    self.seal("host.json")
        artifact.chmod(0o600)

    def test_read_artifact_bytes_rejects_hard_linked_artifact(self):
        from evidence_bundle_seal import read_artifact_bytes
        alias = self.root / "host-alias.json"
        os.link(self.root / "host.json", alias)
        with self.assertRaisesRegex(ValueError, "additional hard links"):
            read_artifact_bytes(str(self.root), "host.json")

    def test_group_or_world_accessible_artifact_is_rejected_when_reading(self):
        from evidence_bundle_seal import read_artifact_bytes
        artifact = self.root / "host.json"
        artifact.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "operator-owned and private"):
            read_artifact_bytes(str(self.root), "host.json")

    def test_artifact_tampering_fails_verification(self):
        self.seal("host.json")
        (self.root / "host.json").write_text('{"host":"changed"}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.verify()

    def test_manifest_tampering_fails_signature(self):
        self.seal("host.json")
        path = self.root / "evidence-seal.json"
        document = json.loads(path.read_text())
        document["created_at"] = "2026-12-24T00:00:00+00:00"
        path.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "signature does not match"):
            self.verify()

    def test_wrong_key_fails_verification(self):
        self.seal("host.json")
        wrong = self.base / "wrong.key"
        wrong.write_bytes(b"z" * 32)
        wrong.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "signature does not match"):
            verify_bundle(str(self.root), str(wrong), "evidence-seal.json")

    def test_duplicate_artifact_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.seal("host.json", "host.json")

    def test_empty_bundle_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "at least one"):
            self.seal()

    def test_unsafe_artifact_paths_are_rejected(self):
        for path in ("../secret", "/etc/passwd", "host\\..\\secret", "stream/../host.json"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.seal(path)

    def test_manifest_cannot_seal_itself(self):
        with self.assertRaisesRegex(ValueError, "own artifact"):
            self.seal("evidence-seal.json")

    def test_symlink_artifact_is_rejected(self):
        target = self.base / "outside.json"
        target.write_text("secret", encoding="utf-8")
        (self.root / "link.json").symlink_to(target)
        with self.assertRaisesRegex(ValueError, "symlink"):
            self.seal("link.json")

    def test_symlinked_parent_directory_is_rejected(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "report.json").write_text("private", encoding="utf-8")
        (self.root / "linked-dir").symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlink"):
            self.seal("linked-dir/report.json")

    def test_non_regular_and_empty_artifacts_are_rejected(self):
        (self.root / "empty").write_bytes(b"")
        (self.root / "empty").chmod(0o600)
        with self.assertRaisesRegex(ValueError, "empty"):
            self.seal("empty")
        with self.assertRaises(ValueError):
            self.seal("stream")

    def test_group_or_world_readable_key_is_rejected(self):
        self.key.chmod(0o640)
        with self.assertRaisesRegex(ValueError, "permissions"):
            self.seal("host.json")

    def test_short_key_is_rejected(self):
        self.key.write_bytes(b"short")
        self.key.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "32 to 4096"):
            self.seal("host.json")

    def test_symlinked_key_is_rejected(self):
        link = self.base / "key-link"
        link.symlink_to(self.key)
        with self.assertRaisesRegex(ValueError, "symlink"):
            seal_bundle(str(self.root), str(link), ["host.json"], "evidence-seal.json")

    def test_symlinked_evidence_root_is_rejected(self):
        link = self.base / "root-link"
        link.symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlink or non-directory"):
            seal_bundle(str(link), str(self.key), ["host.json"], "evidence-seal.json")

    def test_group_accessible_evidence_root_is_rejected(self):
        self.root.chmod(0o750)
        with self.assertRaisesRegex(ValueError, "private"):
            self.seal("host.json")

    def test_manifest_symlink_is_rejected_on_verify(self):
        self.seal("host.json")
        real = self.root / "evidence-seal.json"
        backup = self.root / "real-seal.json"
        real.rename(backup)
        real.symlink_to(backup)
        with self.assertRaisesRegex(ValueError, "symlink"):
            self.verify()

    def test_artifact_replaced_with_symlink_after_sealing_is_rejected(self):
        self.seal("host.json")
        target = self.base / "replacement.json"
        target.write_text('{"replacement":true}', encoding="utf-8")
        artifact = self.root / "host.json"
        artifact.unlink()
        artifact.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "symlink"):
            self.verify()

    def test_group_readable_manifest_is_rejected(self):
        self.seal("host.json")
        (self.root / "evidence-seal.json").chmod(0o640)
        with self.assertRaisesRegex(ValueError, "private"):
            self.verify()

    def test_unlisted_artifacts_do_not_change_the_seal(self):
        self.seal("host.json")
        (self.root / "unlisted.txt").write_text("not part of bundle")
        self.assertEqual(self.verify()["decision"], "VERIFIED")


    def test_signing_key_inside_evidence_root_is_rejected(self):
        internal_key = self.root / "inside.key"
        internal_key.write_bytes(bytes(range(32)))
        internal_key.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "outside the evidence root"):
            seal_bundle(str(self.root), str(internal_key), ["host.json"], "evidence-seal.json")

    def test_verification_rejects_key_moved_inside_evidence_root(self):
        self.seal("host.json")
        internal_key = self.root / "inside.key"
        internal_key.write_bytes(self.key.read_bytes())
        internal_key.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "outside the evidence root"):
            verify_bundle(str(self.root), str(internal_key), "evidence-seal.json")

    def test_hard_linked_artifact_is_rejected_when_sealing(self):
        alias = self.root / "host-alias.json"
        os.link(self.root / "host.json", alias)
        with self.assertRaisesRegex(ValueError, "additional hard links"):
            self.seal("host.json")

    def test_hard_linked_artifact_is_rejected_when_verifying(self):
        self.seal("host.json")
        alias = self.root / "host-alias.json"
        os.link(self.root / "host.json", alias)
        with self.assertRaisesRegex(ValueError, "additional hard links"):
            self.verify()

    def test_hard_linked_manifest_is_rejected_when_verifying(self):
        self.seal("host.json")
        alias = self.root / "seal-alias.json"
        os.link(self.root / "evidence-seal.json", alias)
        with self.assertRaisesRegex(ValueError, "additional hard links"):
            self.verify()

    def test_hard_linked_signing_key_is_rejected(self):
        alias = self.root / "key-alias"
        os.link(self.key, alias)
        with self.assertRaisesRegex(ValueError, "additional hard links"):
            self.seal("host.json")

if __name__ == "__main__":
    unittest.main()
