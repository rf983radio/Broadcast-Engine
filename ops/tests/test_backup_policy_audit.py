import io
import json
import sys
import tarfile
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from media_backup import create_media_backup
from backup_policy_audit import audit_backup_policy


class BackupPolicyAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.media = self.root / "media"
        self.media.mkdir()
        (self.media / "track.mp3").write_bytes(b"RF983 fixture audio")
        self.backups = self.root / "backups"
        self.backups.mkdir()
        self.now = datetime.now(timezone.utc)

    def tearDown(self):
        self.tmp.cleanup()

    def _backup(self):
        return create_media_backup(self.media, self.backups)

    def _rewrite_manifest_time(self, archive_path, created_at):
        replacement = archive_path.with_name("replacement.tar")
        with tarfile.open(archive_path, "r:") as source:
            members = [(member, source.extractfile(member).read())
                       for member in source.getmembers()]
        with tarfile.open(replacement, "w:") as target:
            for member, payload in members:
                if member.name == "manifest.json":
                    manifest = json.loads(payload.decode("utf-8"))
                    manifest["created_at"] = created_at.isoformat()
                    payload = json.dumps(manifest).encode("utf-8")
                    member.size = len(payload)
                target.addfile(member, io.BytesIO(payload))
        replacement.replace(archive_path)

    def test_valid_archive_passes_integrity_and_freshness(self):
        self._backup()
        # Archive manifests use their own creation timestamp. Capture the audit
        # clock afterwards so the test never labels a just-created archive as
        # future-dated due solely to sub-second test setup ordering.
        self.now = datetime.now(timezone.utc)
        report = audit_backup_policy(self.backups, now=self.now)
        self.assertTrue(report["ready"])
        self.assertEqual(report["summary"]["valid"], 1)
        self.assertTrue(next(c for c in report["checks"]
                             if c["name"] == "archive_integrity")["ok"])

    def test_empty_directory_fails_minimum_and_freshness(self):
        report = audit_backup_policy(self.backups, now=self.now)
        self.assertFalse(report["ready"])
        self.assertEqual(report["summary"]["discovered"], 0)

    def test_corrupt_archive_fails_integrity(self):
        (self.backups / "rf983-media-corrupt.tar").write_bytes(b"not a tar")
        report = audit_backup_policy(self.backups, now=self.now)
        self.assertFalse(report["ready"])
        self.assertEqual(report["summary"]["invalid"], 1)

    def test_symlink_archive_is_rejected(self):
        target = self.backups / "outside.tar"
        target.write_bytes(b"not used")
        link = self.backups / "rf983-media-link.tar"
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        report = audit_backup_policy(self.backups, now=self.now)
        self.assertFalse(report["ready"])
        self.assertFalse(report["archives"][0]["valid"])

    def test_missing_directory_fails_closed(self):
        report = audit_backup_policy(self.root / "missing", now=self.now)
        self.assertFalse(report["ready"])
        self.assertIn("missing", report["checks"][0]["detail"])

    def test_backup_directory_symlink_fails_closed(self):
        link = self.root / "backup-link"
        try:
            link.symlink_to(self.backups, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        report = audit_backup_policy(link, now=self.now)
        self.assertFalse(report["ready"])

    def test_retention_target_is_reported_as_warning(self):
        self._backup()
        report = audit_backup_policy(self.backups, target_retention=3, now=self.now)
        item = next(c for c in report["checks"] if c["name"] == "retention_target")
        self.assertFalse(item["ok"])
        self.assertTrue(item["warning"])

    def test_stale_backup_does_not_satisfy_freshness(self):
        archive = self._backup()
        self._rewrite_manifest_time(archive, self.now - timedelta(days=20))
        report = audit_backup_policy(self.backups, maximum_age_days=7, now=self.now)
        self.assertFalse(next(c for c in report["checks"]
                              if c["name"] == "fresh_backup_available")["ok"])
        self.assertEqual(report["summary"]["valid"], 1)

    def test_small_creation_clock_skew_is_treated_as_fresh(self):
        archive = self._backup()
        self._rewrite_manifest_time(archive, self.now + timedelta(seconds=20))
        report = audit_backup_policy(self.backups, maximum_age_days=7, now=self.now)
        self.assertTrue(next(c for c in report["checks"]
                             if c["name"] == "fresh_backup_available")["ok"])
        self.assertTrue(report["ready"], report["checks"])

    def test_materially_future_dated_backup_does_not_satisfy_freshness(self):
        archive = self._backup()
        self._rewrite_manifest_time(archive, self.now + timedelta(seconds=31))
        report = audit_backup_policy(self.backups, maximum_age_days=7, now=self.now)
        item = report["archives"][0]
        self.assertEqual(item["warning"], "archive_creation_time_is_in_the_future")
        self.assertFalse(next(c for c in report["checks"]
                              if c["name"] == "fresh_backup_available")["ok"])

    def test_future_dated_backup_does_not_satisfy_freshness(self):
        archive = self._backup()
        self._rewrite_manifest_time(archive, self.now + timedelta(days=2))
        report = audit_backup_policy(self.backups, maximum_age_days=7, now=self.now)
        self.assertFalse(next(c for c in report["checks"]
                              if c["name"] == "fresh_backup_available")["ok"])

    def test_small_creation_clock_skew_is_treated_as_fresh(self):
        archive = self._backup()
        self._rewrite_manifest_time(archive, self.now + timedelta(seconds=20))
        report = audit_backup_policy(self.backups, maximum_age_days=7, now=self.now)
        item = next(c for c in report["checks"]
                    if c["name"] == "fresh_backup_available")
        self.assertTrue(item["ok"], report["checks"])
        self.assertTrue(report["ready"], report["checks"])

    def test_materially_future_dated_backup_does_not_satisfy_freshness(self):
        archive = self._backup()
        self._rewrite_manifest_time(archive, self.now + timedelta(seconds=31))
        report = audit_backup_policy(self.backups, maximum_age_days=7, now=self.now)
        self.assertEqual(
            report["archives"][0]["warning"],
            "archive_creation_time_is_in_the_future",
        )
        self.assertFalse(next(c for c in report["checks"]
                              if c["name"] == "fresh_backup_available")["ok"])

    def test_policy_values_are_validated(self):
        for kwargs in ({"minimum_archives": -1}, {"maximum_age_days": -1},
                       {"target_retention": 0}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                audit_backup_policy(self.backups, now=self.now, **kwargs)

    def test_naive_clock_is_rejected(self):
        with self.assertRaises(ValueError):
            audit_backup_policy(self.backups, now=datetime.now())


if __name__ == "__main__":
    unittest.main()
