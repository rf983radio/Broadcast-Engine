import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from content_evidence_preflight import run_preflight


class ContentEvidencePreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.evidence = self.root / "evidence"
        self.evidence.mkdir()
        self.db = self.root / "governance.sqlite3"
        self.now = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
        self.rights_bytes = b"actual licence evidence"
        self.news_bytes = b"actual news source capture"
        self.source_bytes = b"written source permission"
        for name, data in (("rights.pdf", self.rights_bytes), ("news.html", self.news_bytes),
                           ("source-permission.pdf", self.source_bytes)):
            (self.evidence / name).write_bytes(data)
        with sqlite3.connect(self.db) as db:
            db.executescript("""
                CREATE TABLE content_rights(rights_id TEXT,asset_id TEXT,evidence_ref TEXT,evidence_sha256 TEXT,status TEXT);
                CREATE TABLE news_items(news_id TEXT,source_id TEXT,source_url TEXT,evidence_ref TEXT,evidence_sha256 TEXT);
                CREATE TABLE news_sources(source_id TEXT,publisher TEXT,canonical_domain TEXT,official_url TEXT,reuse_basis TEXT,reviewer TEXT,identity_verified INTEGER,reviewed_at TEXT,review_expires_at TEXT,enabled INTEGER);
                INSERT INTO content_rights VALUES('r1','a1','rights.pdf','%s','approved');
                INSERT INTO news_items VALUES('n1','s1','https://publisher.example/news/1','news.html','%s');
                INSERT INTO news_sources VALUES('s1','Publisher','publisher.example','https://publisher.example/','written_permission','source-rights-reviewer',1,'2026-12-20T10:00:00+00:00','2027-01-01T00:00:00+00:00',1);
            """ % (hashlib.sha256(self.rights_bytes).hexdigest(), hashlib.sha256(self.news_bytes).hexdigest()))
        self.manifest = {
            "schema_version": 2,
            "sources": [{
                "source_id": "s1", "publisher": "Publisher",
                "canonical_domain": "publisher.example", "official_url": "https://publisher.example/",
                "reuse_basis": "written_permission", "evidence_ref": "source-permission.pdf",
                "evidence_sha256": hashlib.sha256(self.source_bytes).hexdigest(),
                "reviewer": "source-rights-reviewer",
                "reviewed_at": "2026-12-20T10:00:00+00:00",
                "valid_until": "2027-01-01T00:00:00+00:00"
            }]
        }
        (self.evidence / "source-permissions.json").write_text(json.dumps(self.manifest), encoding="utf-8")
        if hasattr(os, "geteuid"):
            for item in self.evidence.iterdir():
                item.chmod(0o600)
            self.evidence.chmod(0o700)

    def run_check(self):
        return run_preflight(self.db, self.evidence, at=self.now.isoformat())

    def test_matching_rights_news_and_source_evidence_pass(self):
        report = self.run_check()
        self.assertTrue(report["ok"])
        self.assertEqual(report["counts"]["rights_records"], 1)
        self.assertEqual(report["counts"]["news_records"], 1)
        self.assertEqual(report["counts"]["enabled_sources"], 1)
        self.assertFalse(report["broadcast_authorized"])

    def test_rights_evidence_tampering_blocks(self):
        (self.evidence / "rights.pdf").write_bytes(b"tampered")
        report = self.run_check()
        self.assertFalse(report["ok"])
        self.assertIn("evidence_sha256_mismatch", [x.get("reason") for x in report["failures"]])

    def test_missing_news_evidence_blocks(self):
        (self.evidence / "news.html").unlink()
        self.assertFalse(self.run_check()["ok"])

    def test_symlinked_evidence_is_rejected(self):
        target = self.root / "outside.pdf"
        target.write_bytes(self.rights_bytes)
        (self.evidence / "rights.pdf").unlink()
        (self.evidence / "rights.pdf").symlink_to(target)
        self.assertIn("evidence_symlink_forbidden", [x.get("reason") for x in self.run_check()["failures"]])

    def test_path_traversal_is_rejected(self):
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE content_rights SET evidence_ref='../outside.pdf'")
        self.assertIn("evidence_reference_unsafe_path", [x.get("reason") for x in self.run_check()["failures"]])

    def test_unverified_source_identity_blocks(self):
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE news_sources SET identity_verified=0")
        self.assertIn("source_identity_not_verified", [x.get("reason") for x in self.run_check()["failures"]])

    def test_missing_source_permission_manifest_entry_blocks(self):
        self.manifest["sources"] = []
        (self.evidence / "source-permissions.json").write_text(json.dumps(self.manifest), encoding="utf-8")
        self.assertIn("source_permission_manifest_coverage_mismatch", self.run_check()["error"])

    def test_expired_source_permission_blocks(self):
        self.manifest["sources"][0]["valid_until"] = "2026-12-22T00:00:00+00:00"
        (self.evidence / "source-permissions.json").write_text(json.dumps(self.manifest), encoding="utf-8")
        self.assertIn("source_permission_not_current", self.run_check()["error"])

    def test_source_review_timestamp_mismatch_blocks(self):
        self.manifest["sources"][0]["reviewed_at"] = "2026-12-21T10:00:00+00:00"
        (self.evidence / "source-permissions.json").write_text(json.dumps(self.manifest), encoding="utf-8")
        self.assertIn("source_permission_review_timestamp_mismatch", [x.get("reason") for x in self.run_check()["failures"]])

    def test_news_source_url_must_match_enabled_reviewed_source_domain(self):
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE news_items SET source_url='https://unrelated.example/story'")
        report = self.run_check()
        self.assertIn("news_source_url_outside_reviewed_domain",
                      [item.get("reason") for item in report["failures"]])

    def test_news_from_unregistered_or_disabled_source_is_rejected(self):
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE news_items SET source_id='unreviewed-source'")
        report = self.run_check()
        self.assertIn("news_source_not_enabled_or_permission_reviewed",
                      [item.get("reason") for item in report["failures"]])

    def test_official_url_must_be_https_and_match_canonical_domain(self):
        for url in ("http://publisher.example/", "https://other.example/", "https://user@publisher.example/"):
            with self.subTest(url=url):
                self.manifest["sources"][0]["official_url"] = url
                (self.evidence / "source-permissions.json").write_text(json.dumps(self.manifest), encoding="utf-8")
                report = self.run_check()
                self.assertEqual(report["error"], "source_permission_official_url_invalid")
        self.manifest["sources"][0]["official_url"] = "https://publisher.example/"

    def test_source_permission_manifest_is_bound_to_registered_source_identity(self):
        cases = (
            ("publisher", "Different Publisher"),
            ("canonical_domain", "other.example"),
            ("official_url", "https://other.example/"),
            ("reuse_basis", "public_domain"),
            ("reviewer", "different-reviewer"),
        )
        expected = {
            "publisher": "Publisher",
            "canonical_domain": "publisher.example",
            "official_url": "https://publisher.example/",
            "reuse_basis": "written_permission",
            "reviewer": "source-rights-reviewer",
        }
        baseline = dict(self.manifest["sources"][0])
        for field, value in cases:
            with self.subTest(field=field):
                self.manifest["sources"][0] = dict(baseline)
                self.manifest["sources"][0][field] = value
                expected_reason = "source_permission_identity_mismatch"
                if field == "canonical_domain":
                    self.manifest["sources"][0]["official_url"] = "https://other.example/"
                elif field == "official_url":
                    expected_reason = "source_permission_official_url_invalid"
                (self.evidence / "source-permissions.json").write_text(json.dumps(self.manifest), encoding="utf-8")
                report = self.run_check()
                if expected_reason == "source_permission_identity_mismatch":
                    self.assertIn(expected_reason, [item.get("reason") for item in report["failures"]])
                else:
                    self.assertEqual(report["error"], expected_reason)
        self.manifest["sources"][0] = baseline

    def test_legacy_source_permission_manifest_schema_fails_closed(self):
        self.manifest["schema_version"] = 1
        (self.evidence / "source-permissions.json").write_text(json.dumps(self.manifest), encoding="utf-8")
        report = self.run_check()
        self.assertFalse(report["ok"])
        self.assertEqual(report["error"], "source_permissions_manifest_schema_invalid")

    def test_source_permission_domain_must_be_normalized(self):
        self.manifest["sources"][0]["canonical_domain"] = "Publisher.Example"
        (self.evidence / "source-permissions.json").write_text(json.dumps(self.manifest), encoding="utf-8")
        report = self.run_check()
        self.assertEqual(report["error"], "source_permission_canonical_domain_not_normalized")

    def test_source_permission_digest_mismatch_blocks(self):
        self.manifest["sources"][0]["evidence_sha256"] = "0" * 64
        (self.evidence / "source-permissions.json").write_text(json.dumps(self.manifest), encoding="utf-8")
        self.assertIn("evidence_sha256_mismatch", [x.get("reason") for x in self.run_check()["failures"]])

    def test_missing_database_and_schema_fail_closed(self):
        self.assertFalse(run_preflight(self.root / "missing.sqlite3", self.evidence)["ok"])
        empty = self.root / "empty.sqlite3"
        empty.touch()
        self.assertFalse(run_preflight(empty, self.evidence)["ok"])

    def test_naive_review_timestamp_is_rejected(self):
        self.manifest["sources"][0]["reviewed_at"] = "2026-12-20T10:00:00"
        (self.evidence / "source-permissions.json").write_text(json.dumps(self.manifest), encoding="utf-8")
        self.assertIn("timezone_missing", self.run_check()["error"])

    def test_world_accessible_evidence_root_is_rejected(self):
        import os
        if not hasattr(os, "geteuid"):
            self.skipTest("POSIX ownership and mode checks are required")
        self.evidence.chmod(0o755)
        report = self.run_check()
        self.assertFalse(report["ok"])
        self.assertEqual(report["error"], "evidence_root_permissions_unsafe")

    def test_world_accessible_evidence_file_is_rejected(self):
        import os
        if not hasattr(os, "geteuid"):
            self.skipTest("POSIX ownership and mode checks are required")
        (self.evidence / "rights.pdf").chmod(0o644)
        report = self.run_check()
        self.assertFalse(report["ok"])
        self.assertIn("evidence_file_permissions_unsafe", [x.get("reason") for x in report["failures"]])

    def test_read_only_does_not_modify_database(self):
        before = self.db.stat().st_mtime_ns
        self.run_check()
        self.assertEqual(before, self.db.stat().st_mtime_ns)

    def test_symlinked_parent_directory_is_rejected(self):
        nested = self.evidence / "nested"
        nested.mkdir(mode=0o700)
        (nested / "rights.pdf").write_bytes(self.rights_bytes)
        (nested / "rights.pdf").chmod(0o600)
        linked = self.evidence / "linked"
        linked.symlink_to(nested, target_is_directory=True)
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE content_rights SET evidence_ref='linked/rights.pdf'")
        self.assertIn("evidence_symlink_forbidden",
                      [item.get("reason") for item in self.run_check()["failures"]])

    def test_hardlinked_evidence_is_rejected(self):
        outside = self.root / "outside.pdf"
        outside.write_bytes(self.rights_bytes)
        outside.chmod(0o600)
        target = self.evidence / "rights.pdf"
        target.unlink()
        target.hardlink_to(outside)
        self.assertIn("evidence_hardlink_forbidden",
                      [item.get("reason") for item in self.run_check()["failures"]])

    def test_evidence_append_during_hash_is_rejected(self):
        import os
        from unittest.mock import patch
        target = self.evidence / "rights.pdf"
        target_inode = target.stat().st_ino
        original_read = os.read
        appended = False

        def append_then_read(descriptor, size):
            nonlocal appended
            if os.fstat(descriptor).st_ino == target_inode and not appended:
                with target.open("ab") as handle:
                    handle.write(b"-concurrent-change")
                appended = True
            return original_read(descriptor, size)

        with patch("content_evidence_preflight.os.read", side_effect=append_then_read):
            report = self.run_check()
        self.assertTrue(appended)
        self.assertIn("evidence_changed_during_hash",
                      [item.get("reason") for item in report["failures"]])

    def test_evidence_root_symlink_component_is_rejected(self):
        linked_parent = self.root / "linked-parent"
        linked_parent.symlink_to(self.root, target_is_directory=True)
        report = run_preflight(self.db, linked_parent / "evidence", at=self.now.isoformat())
        self.assertFalse(report["ok"])
        self.assertEqual(report["error"], "evidence_path_component_unsafe")

    def test_intermediate_directory_swap_to_symlink_is_blocked(self):
        import os
        from unittest.mock import patch

        nested = self.evidence / "nested"
        nested.mkdir(mode=0o700)
        (nested / "rights.pdf").write_bytes(self.rights_bytes)
        (nested / "rights.pdf").chmod(0o600)
        outside = self.root / "outside"
        outside.mkdir(mode=0o700)
        (outside / "rights.pdf").write_bytes(self.rights_bytes)
        (outside / "rights.pdf").chmod(0o600)
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE content_rights SET evidence_ref='nested/rights.pdf'")

        original_open = os.open
        swapped = False

        def swap_before_open(path, flags, *args, **kwargs):
            nonlocal swapped
            if (os.fsdecode(path) == "nested" and kwargs.get("dir_fd") is not None
                    and not swapped):
                nested.rename(self.evidence / "nested-original")
                nested.symlink_to(outside, target_is_directory=True)
                swapped = True
            return original_open(path, flags, *args, **kwargs)

        # Replace the directory after the no-follow stat check but before the
        # descriptor-relative O_NOFOLLOW open. The open must fail closed.
        with patch("content_evidence_preflight.os.open", side_effect=swap_before_open) as mocked_open:
            # The secure-open capability check compares the active os.open
            # callable against this platform's dir_fd support set.
            with patch("content_evidence_preflight.os.supports_dir_fd",
                       os.supports_dir_fd | {mocked_open}):
                report = self.run_check()
        self.assertTrue(swapped)
        # Linux may report ENOTDIR rather than ELOOP for O_NOFOLLOW on a
        # directory symlink; either way the evidence must fail closed.
        self.assertFalse(report["ok"])
        self.assertTrue(report["failures"])

    def test_reopened_evidence_root_permissions_are_revalidated(self):
        import os
        from unittest.mock import patch

        unsafe = self.root / "replacement-evidence"
        unsafe.mkdir(mode=0o755)
        (unsafe / "source-permissions.json").write_text(
            json.dumps({"schema_version": 1, "sources": []}), encoding="utf-8")
        (unsafe / "source-permissions.json").chmod(0o600)
        original_open_path = __import__("content_evidence_preflight")._open_directory_path
        calls = 0

        def replace_root_on_reopen(path):
            nonlocal calls
            calls += 1
            if calls == 1:
                return original_open_path(path)  # _root() validates the original directory
            return original_open_path(unsafe)    # simulate a replaced path on file access

        with patch("content_evidence_preflight._open_directory_path",
                   side_effect=replace_root_on_reopen):
            report = self.run_check()
        self.assertFalse(report["ok"])
        self.assertEqual(report["error"], "evidence_root_permissions_unsafe")

    def test_nested_evidence_directory_must_be_owner_only(self):
        nested = self.evidence / "nested"
        nested.mkdir(mode=0o700)
        (nested / "rights.pdf").write_bytes(self.rights_bytes)
        (nested / "rights.pdf").chmod(0o600)
        nested.chmod(0o755)
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE content_rights SET evidence_ref='nested/rights.pdf'")
        self.assertIn("evidence_directory_permissions_unsafe",
                      [item.get("reason") for item in self.run_check()["failures"]])

    def test_evidence_file_owned_by_another_user_is_rejected(self):
        import os
        from unittest.mock import patch
        target = self.evidence / "rights.pdf"
        inode = target.stat().st_ino
        original_fstat = os.fstat

        def wrong_owner(descriptor):
            result = original_fstat(descriptor)
            if result.st_ino != inode:
                return result
            values = list(result)
            values[4] = result.st_uid + 1
            return os.stat_result(values)

        with patch("content_evidence_preflight.os.fstat", side_effect=wrong_owner):
            report = self.run_check()
        self.assertIn("evidence_file_permissions_unsafe",
                      [item.get("reason") for item in report["failures"]])

    def test_null_rights_record_identifier_returns_fail_closed_report(self):
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE content_rights SET rights_id=NULL")
        report = self.run_check()
        self.assertFalse(report["ok"])
        self.assertEqual(report["error"], "rights_record_id_invalid")

    def test_duplicate_news_record_identifiers_return_fail_closed_report(self):
        with sqlite3.connect(self.db) as db:
            db.execute(
                "INSERT INTO news_items VALUES(?,?,?,?,?)",
                ("n1", "s1", "https://publisher.example/news/duplicate",
                 "news.html", hashlib.sha256(self.news_bytes).hexdigest()),
            )
        report = self.run_check()
        self.assertFalse(report["ok"])
        self.assertEqual(report["error"], "news_record_id_duplicate")

    def test_null_enabled_source_identifier_returns_fail_closed_report(self):
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE news_sources SET source_id=NULL")
        report = self.run_check()
        self.assertFalse(report["ok"])
        self.assertEqual(report["error"], "news_source_id_invalid")

    def test_null_news_source_reference_returns_fail_closed_report(self):
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE news_items SET source_id=NULL")
        report = self.run_check()
        self.assertFalse(report["ok"])
        self.assertEqual(report["error"], "news_source_reference_id_invalid")

    def test_duplicate_enabled_source_identifiers_return_fail_closed_report(self):
        with sqlite3.connect(self.db) as db:
            db.execute(
                "INSERT INTO news_sources VALUES(?,?,?,?,?,?,?,?,?,?)",
                ("s1", "Publisher", "publisher.example", "https://publisher.example/",
                 "written_permission", "source-rights-reviewer", 1,
                 "2026-12-20T10:00:00+00:00", "2027-01-01T00:00:00+00:00", 1),
            )
        report = self.run_check()
        self.assertFalse(report["ok"])
        self.assertEqual(report["error"], "news_source_id_duplicate")


if __name__ == "__main__":
    unittest.main()
