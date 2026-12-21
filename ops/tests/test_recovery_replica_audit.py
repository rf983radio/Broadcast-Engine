import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from recovery_replica_audit import audit_recovery_replica


class RecoveryReplicaAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state = self.root / "state"
        self.media = self.root / "media"
        self.replica = self.root / "replica"
        for path in (self.state, self.media, self.replica):
            path.mkdir()
        self.now = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)
        self.state_name = "rf983-backup-20261221T110000000000Z.zip"
        self.media_name = "rf983-media-20261221T110000000000Z.tar"
        (self.state / self.state_name).write_bytes(b"state archive bytes")
        (self.media / self.media_name).write_bytes(b"media archive bytes")
        for source in (self.state / self.state_name, self.media / self.media_name):
            os.utime(source, (self.now.timestamp() - 3600, self.now.timestamp() - 3600))
            target = self.replica / source.name
            target.write_bytes(source.read_bytes())
            if os.name == "posix":
                target.chmod(0o600)

    def tearDown(self):
        self.tmp.cleanup()

    def audit(self, **kwargs):
        options = dict(
            now=self.now,
            is_mount_fn=lambda path: True,
            device_id_fn=lambda path: 2 if Path(path) == self.replica else 1,
        )
        options.update(kwargs)
        return audit_recovery_replica(self.state, self.media, self.replica, **options)

    def test_matching_fresh_archives_on_separate_mount_pass(self):
        report = self.audit()
        self.assertTrue(report["ok"])
        self.assertEqual(report["decision"], "GO")
        self.assertEqual(report["summary"], {"passed": 7, "failed": 0, "total": 7})

    def test_unmounted_replica_fails_closed(self):
        report = self.audit(is_mount_fn=lambda path: False)
        self.assertFalse(report["ok"])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "replica_is_mountpoint")["ok"])

    def test_same_device_fails_closed(self):
        report = self.audit(device_id_fn=lambda path: 1)
        self.assertFalse(report["ok"])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "replica_device_separation")["ok"])

    def test_missing_state_replica_fails_closed(self):
        (self.replica / self.state_name).unlink()
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "state_replica_match")["ok"])

    def test_tampered_media_replica_fails_checksum(self):
        (self.replica / self.media_name).write_bytes(b"tampered")
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "media_replica_match")["ok"])

    def test_stale_source_fails_freshness(self):
        source = self.state / self.state_name
        old = self.now.timestamp() - 200 * 3600
        os.utime(source, (old, old))
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "state_freshness")["ok"])

    def test_future_dated_source_fails_freshness(self):
        source = self.media / self.media_name
        future = self.now.timestamp() + 120
        os.utime(source, (future, future))
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "media_freshness")["ok"])

    @unittest.skipUnless(os.name == "posix", "POSIX permission semantics required")
    def test_world_readable_replica_fails_closed(self):
        target = self.replica / self.state_name
        target.chmod(0o644)
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "state_replica_match")["ok"])

    def test_symlinked_replica_file_fails_closed(self):
        target = self.replica / self.state_name
        target.unlink()
        target.symlink_to(self.state / self.state_name)
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "state_replica_match")["ok"])

    def test_missing_source_fails_closed(self):
        (self.media / self.media_name).unlink()
        report = self.audit()
        self.assertFalse(report["ok"])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "media_source_archive")["ok"])

    def test_invalid_freshness_window_is_rejected(self):
        with self.assertRaises(ValueError):
            self.audit(max_age_hours=0)


if __name__ == "__main__":
    unittest.main()
