import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from website_release_manifest import MANIFEST_NAME, build_manifest, verify_manifest, write_manifest


REVISION = "a" * 40


class WebsiteReleaseManifestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "index.html").write_text("<html>RF983</html>", encoding="utf-8")
        (self.root / "assets").mkdir()
        (self.root / "assets" / "app.js").write_text("console.log('RF983');", encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def test_write_and_verify_release_snapshot(self):
        result = write_manifest(self.root, REVISION)
        self.assertTrue(result["ok"])
        report = verify_manifest(self.root)
        self.assertTrue(report["ok"])
        self.assertEqual(report["source_revision"], REVISION)
        self.assertEqual(report["file_count"], 2)

    def _rewrite_manifest(self, mutate):
        path = self.root / MANIFEST_NAME
        document = json.loads(path.read_text(encoding="utf-8"))
        mutate(document)
        path.write_text(json.dumps(document), encoding="utf-8")

    def test_rejects_boolean_float_and_string_schema_versions(self):
        for value in (True, 1.0, "1", None):
            with self.subTest(schema_version=value):
                write_manifest(self.root, REVISION)
                self._rewrite_manifest(lambda doc: doc.update(schema_version=value))
                self.assertFalse(verify_manifest(self.root)["ok"])

    def test_rejects_naive_malformed_and_future_generation_timestamps(self):
        for value in ("not-a-date", "2026-12-23T10:00:00", "2999-01-01T00:00:00Z"):
            with self.subTest(generated_at=value):
                write_manifest(self.root, REVISION)
                self._rewrite_manifest(lambda doc: doc.update(generated_at=value))
                self.assertFalse(verify_manifest(self.root)["ok"])

    def test_rejects_unknown_manifest_and_entry_fields(self):
        write_manifest(self.root, REVISION)
        self._rewrite_manifest(lambda doc: doc.update(unreviewed=True))
        self.assertFalse(verify_manifest(self.root)["ok"])
        write_manifest(self.root, REVISION)
        self._rewrite_manifest(lambda doc: doc["files"][0].update(unreviewed=True))
        self.assertFalse(verify_manifest(self.root)["ok"])

    def test_rejects_duplicate_json_object_keys(self):
        write_manifest(self.root, REVISION)
        path = self.root / MANIFEST_NAME
        encoded = path.read_text(encoding="utf-8")
        encoded = encoded.replace('"schema_version": 1', '"schema_version": 1, "schema_version": 1', 1)
        path.write_text(encoded, encoding="utf-8")
        self.assertFalse(verify_manifest(self.root)["ok"])

    def test_can_require_exact_approved_source_revision(self):
        write_manifest(self.root, REVISION)
        self.assertTrue(verify_manifest(self.root, REVISION)["ok"])
        self.assertFalse(verify_manifest(self.root, "b" * 40)["ok"])
        self.assertFalse(verify_manifest(self.root, "main")["ok"])

    def test_detects_modified_file(self):
        write_manifest(self.root, REVISION)
        (self.root / "index.html").write_text("<html>changed</html>", encoding="utf-8")
        self.assertFalse(verify_manifest(self.root)["ok"])

    def test_detects_missing_file(self):
        write_manifest(self.root, REVISION)
        (self.root / "assets" / "app.js").unlink()
        self.assertFalse(verify_manifest(self.root)["ok"])

    def test_detects_untracked_extra_file(self):
        write_manifest(self.root, REVISION)
        (self.root / "extra.js").write_text("unexpected", encoding="utf-8")
        self.assertFalse(verify_manifest(self.root)["ok"])

    def test_rejects_bad_source_revision(self):
        with self.assertRaises(ValueError):
            build_manifest(self.root, "main")

    def test_rejects_manifest_symlink(self):
        outside = self.root.parent / (self.root.name + "-manifest")
        outside.write_text("{}", encoding="utf-8")
        try:
            (self.root / MANIFEST_NAME).symlink_to(outside)
        except (OSError, NotImplementedError):
            outside.unlink(missing_ok=True)
            self.skipTest("symlinks are unavailable")
        try:
            self.assertFalse(verify_manifest(self.root)["ok"])
        finally:
            outside.unlink(missing_ok=True)

    def test_rejects_symlinked_deployment_asset(self):
        outside = self.root.parent / (self.root.name + "-asset")
        outside.write_text("outside", encoding="utf-8")
        link = self.root / "linked.js"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            outside.unlink(missing_ok=True)
            self.skipTest("symlinks are unavailable")
        try:
            with self.assertRaises(PermissionError):
                build_manifest(self.root, REVISION)
        finally:
            outside.unlink(missing_ok=True)

    def test_rejects_unsorted_or_duplicate_manifest_entries(self):
        write_manifest(self.root, REVISION)
        path = self.root / MANIFEST_NAME
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["files"].append(doc["files"][0])
        path.write_text(json.dumps(doc), encoding="utf-8")
        self.assertFalse(verify_manifest(self.root)["ok"])

    def test_manifest_does_not_include_itself(self):
        write_manifest(self.root, REVISION)
        doc = json.loads((self.root / MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertNotIn(MANIFEST_NAME, [item["path"] for item in doc["files"]])

    def test_manifest_file_is_written_with_restricted_non_executable_mode(self):
        write_manifest(self.root, REVISION)
        if os.name == "posix":
            mode = (self.root / MANIFEST_NAME).stat().st_mode & 0o777
            self.assertEqual(mode, 0o644)


if __name__ == "__main__":
    unittest.main()
