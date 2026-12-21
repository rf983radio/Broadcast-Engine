import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backup_bundle import create_bundle
from media_backup import create_media_backup
from recovery_replica_audit import audit_recovery_replica


class RecoveryReplicaAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = self.root / "state"
        self.media = self.root / "media"
        self.replica = self.root / "replica"
        self.state.mkdir()
        self.media.mkdir()
        self.replica.mkdir()
        if os.name == "posix":
            self.replica.chmod(0o700)
        self.data = self.root / "data"
        self.data.mkdir()
        self.library = self.root / "library"
        self.library.mkdir()
        state_file = self.data / "state.json"
        state_file.write_text('{"now_playing": {}}', encoding="utf-8")
        database = self.data / "automation.sqlite3"
        with sqlite3.connect(database) as db:
            db.execute("CREATE TABLE tracks (id TEXT PRIMARY KEY, title TEXT)")
            db.execute("INSERT INTO tracks VALUES ('one', 'Fixture')")
        (self.library / "track.mp3").write_bytes(b"RF983 media fixture")
        self.state_archive = create_bundle(state_file, database, self.state)
        self.media_archive = create_media_backup(self.library, self.media)
        self.now = datetime.now(timezone.utc)
        for source in (self.state_archive, self.media_archive):
            target = self.replica / source.name
            target.write_bytes(source.read_bytes())
            if os.name == "posix":
                target.chmod(0o600)

    def audit(self, **kwargs):
        options = dict(
            now=self.now,
            is_mount_fn=lambda path: True,
            device_id_fn=lambda path: 2 if Path(path) == self.replica else 1,
        )
        options.update(kwargs)
        return audit_recovery_replica(self.state, self.media, self.replica, **options)

    def check(self, report, name):
        return next(item for item in report["checks"] if item["name"] == name)

    def test_matching_fresh_valid_archives_on_separate_mount_pass(self):
        report = self.audit()
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["decision"], "GO")
        self.assertEqual(report["summary"], {"passed": 9, "failed": 0, "total": 9})

    def test_unmounted_replica_fails_closed(self):
        report = self.audit(is_mount_fn=lambda path: False)
        self.assertFalse(report["ok"])
        self.assertFalse(self.check(report, "replica_is_mountpoint")["ok"])

    @unittest.skipUnless(os.name == "posix", "POSIX permission semantics required")
    def test_world_accessible_replica_root_fails_closed(self):
        self.replica.chmod(0o755)
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertFalse(self.check(report, "replica_root_private")["ok"])

    def test_same_device_fails_closed(self):
        report = self.audit(device_id_fn=lambda path: 1)
        self.assertFalse(report["ok"])
        self.assertFalse(self.check(report, "replica_device_separation")["ok"])

    def test_missing_state_replica_fails_closed(self):
        (self.replica / self.state_archive.name).unlink()
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertFalse(self.check(report, "state_replica_match")["ok"])

    def test_tampered_media_replica_fails_checksum(self):
        (self.replica / self.media_archive.name).write_bytes(b"tampered")
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertFalse(self.check(report, "media_replica_match")["ok"])

    @unittest.skipUnless(os.name == "posix", "POSIX permission semantics required")
    def test_group_readable_replica_root_fails_closed(self):
        self.replica.chmod(0o750)
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertFalse(self.check(report, "replica_root_private")["ok"])

    @unittest.skipUnless(os.name == "posix", "POSIX permission semantics required")
    def test_group_readable_source_archive_fails_closed(self):
        self.state_archive.chmod(0o640)
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertFalse(self.check(report, "state_source_archive")["ok"])

    def test_source_mutation_during_integrity_verification_fails_closed(self):
        from recovery_replica_audit import _verified_manifest_time
        def mutate_after_verify(path, role):
            created = _verified_manifest_time(path, role)
            if role == "state":
                path.write_bytes(path.read_bytes() + b"changed during verification")
            return created
        with patch("recovery_replica_audit._verified_manifest_time", side_effect=mutate_after_verify):
            report = self.audit()
        self.assertFalse(report["ok"])
        self.assertFalse(self.check(report, "state_source_archive")["ok"])
        self.assertFalse(self.check(report, "state_replica_match")["ok"])

    def test_sqlite_verifier_errors_fail_closed(self):
        import sqlite3
        with patch("recovery_replica_audit._verified_manifest_time", side_effect=sqlite3.DatabaseError("fixture")):
            report = self.audit()
        self.assertFalse(report["ok"])
        self.assertFalse(self.check(report, "state_source_archive")["ok"])
    def test_corrupt_source_state_archive_fails_even_when_replica_matches(self):
        corrupt = b"not a valid RF983 state ZIP"
        self.state_archive.write_bytes(corrupt)
        (self.replica / self.state_archive.name).write_bytes(corrupt)
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertFalse(self.check(report, "state_source_archive")["ok"])
        self.assertFalse(self.check(report, "state_replica_match")["ok"])

    def test_corrupt_source_media_archive_fails_even_when_replica_matches(self):
        corrupt = b"not a valid RF983 media TAR"
        self.media_archive.write_bytes(corrupt)
        (self.replica / self.media_archive.name).write_bytes(corrupt)
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertFalse(self.check(report, "media_source_archive")["ok"])
        self.assertFalse(self.check(report, "media_replica_match")["ok"])

    def test_stale_manifest_fails_freshness(self):
        report = self.audit(now=self.now + timedelta(hours=200))
        self.assertFalse(report["ok"])
        self.assertFalse(self.check(report, "state_freshness")["ok"])
        self.assertFalse(self.check(report, "media_freshness")["ok"])

    def test_future_dated_manifest_fails_freshness(self):
        report = self.audit(now=self.now - timedelta(minutes=2))
        self.assertFalse(report["ok"])
        self.assertFalse(self.check(report, "state_freshness")["ok"])
        self.assertFalse(self.check(report, "media_freshness")["ok"])

    @unittest.skipUnless(os.name == "posix", "POSIX permission semantics required")
    def test_world_readable_replica_fails_closed(self):
        target = self.replica / self.state_archive.name
        target.chmod(0o644)
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertFalse(self.check(report, "state_replica_match")["ok"])

    @unittest.skipUnless(os.name == "posix", "POSIX named pipes required")
    def test_non_regular_replica_target_fails_closed(self):
        target = self.replica / self.state_archive.name
        target.unlink()
        os.mkfifo(target)
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertFalse(self.check(report, "state_replica_match")["ok"])
    def test_symlinked_replica_file_fails_closed(self):
        target = self.replica / self.state_archive.name
        target.unlink()
        target.symlink_to(self.state_archive)
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertFalse(self.check(report, "state_replica_match")["ok"])

    def test_missing_source_fails_closed(self):
        self.media_archive.unlink()
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertFalse(self.check(report, "media_source_archive")["ok"])

    def test_invalid_freshness_window_is_rejected(self):
        with self.assertRaises(ValueError):
            self.audit(max_age_hours=0)


if __name__ == "__main__":
    unittest.main()
