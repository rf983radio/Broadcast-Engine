import json
import os
import sqlite3
import sys
import tarfile
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "engine"))
from backup_bundle import create_bundle
from media_backup import create_media_backup
from unified_disaster_recovery_audit import audit_disaster_recovery


class UnifiedDisasterRecoveryAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = self.root / "state-backups"
        self.media_backups = self.root / "media-backups"
        self.data = self.root / "data"
        self.media = self.root / "media"
        for path in (self.state, self.media_backups, self.data, self.media):
            path.mkdir()
        self.state_file = self.data / "state.json"
        self.state_file.write_text(json.dumps({"now_playing": {}}), encoding="utf-8")
        self.database = self.data / "automation.sqlite3"
        with sqlite3.connect(self.database) as db:
            db.execute("CREATE TABLE tracks (id TEXT PRIMARY KEY, title TEXT)")
            db.execute("INSERT INTO tracks VALUES ('one', 'Fixture')")
        (self.media / "track.mp3").write_bytes(b"RF983 fixture media")
        self.now = datetime.now(timezone.utc)
        self.state_archive = create_bundle(self.state_file, self.database, self.state)
        self.media_archive = create_media_backup(self.media, self.media_backups)
        self.now = datetime.now(timezone.utc)

    def audit(self, **kwargs):
        options = {"data_directory": self.data, "media_root": self.media, "now": self.now}
        options.update(kwargs)
        return audit_disaster_recovery(self.state, self.media_backups, **options)

    def test_valid_state_and_media_archives_pass(self):
        result = self.audit()
        self.assertEqual(result["decision"], "GO", result)
        self.assertTrue(result["ready"])
        self.assertEqual(result["summary"]["state_archives"]["valid"], 1)
        self.assertEqual(result["summary"]["media_archives"]["valid"], 1)

    def test_state_bundle_checksum_tampering_fails(self):
        bad = self.state / "rf983-backup-20261221T120000000000Z.zip"
        with zipfile.ZipFile(self.state_archive) as source, zipfile.ZipFile(bad, "w") as target:
            for name in source.namelist():
                payload = source.read(name)
                if name == "state.json":
                    payload = b'{"tampered":true}'
                target.writestr(name, payload)
        bad.chmod(0o600)
        result = self.audit()
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(result["summary"]["state_archives"]["invalid"], 1)

    def test_media_checksum_tampering_fails(self):
        import io
        bad = self.media_backups / "rf983-media-20261221T120000000000Z.tar"
        with tarfile.open(self.media_archive, "r:") as source, tarfile.open(bad, "w:") as target:
            for member in source.getmembers():
                payload = source.extractfile(member).read() if member.isfile() else b""
                if member.name == "media/track.mp3":
                    payload = b"tampered payload"
                info = tarfile.TarInfo(member.name)
                info.size = len(payload)
                target.addfile(info, io.BytesIO(payload) if member.isfile() else None)
        bad.chmod(0o600)
        result = self.audit()
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(result["summary"]["media_archives"]["invalid"], 1)


    def test_malformed_named_archive_is_counted_invalid(self):
        malformed = self.state / "rf983-backup-not-a-timestamp.zip"
        malformed.write_bytes(b"invalid")
        malformed.chmod(0o600)
        result = self.audit()
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(result["summary"]["state_archives"]["invalid"], 1)

    def test_missing_backup_directories_fail_closed(self):
        result = audit_disaster_recovery(self.root / "missing-state", self.root / "missing-media", now=self.now)
        self.assertEqual(result["decision"], "NO_GO")

    def test_directory_symlink_fails_closed(self):
        link = self.root / "state-link"
        link.symlink_to(self.state, target_is_directory=True)
        result = audit_disaster_recovery(link, self.media_backups, now=self.now)
        self.assertEqual(result["decision"], "NO_GO")
        self.assertFalse(result["state"]["directory_available"])

    def test_symlink_archive_is_counted_invalid(self):
        link = self.state / "rf983-backup-20261221T120000000000Z.zip"
        link.symlink_to(self.state_archive)
        result = self.audit()
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(result["summary"]["state_archives"]["invalid"], 1)

    def test_non_private_archive_is_rejected(self):
        if os.name != "posix":
            self.skipTest("POSIX permissions")
        self.state_archive.chmod(0o644)
        result = self.audit()
        self.assertEqual(result["decision"], "NO_GO")
        self.assertFalse(result["state"]["archives"][0]["valid"])

    def test_stale_archives_do_not_satisfy_freshness(self):
        old = self.now - timedelta(days=10)
        replacement = self.state / "rf983-backup-20261220T120000000000Z.zip"
        with zipfile.ZipFile(self.state_archive) as source, zipfile.ZipFile(replacement, "w") as target:
            for name in source.namelist():
                payload = source.read(name)
                if name == "manifest.json":
                    manifest = json.loads(payload)
                    manifest["created_at"] = old.isoformat()
                    payload = json.dumps(manifest).encode()
                target.writestr(name, payload)
        replacement.chmod(0o600)
        self.state_archive.unlink()
        result = self.audit()
        self.assertEqual(result["decision"], "NO_GO")
        self.assertEqual(result["summary"]["state_archives"]["fresh"], 0)

    def test_materially_future_dated_manifest_is_invalid(self):
        replacement = self.state / "rf983-backup-20261222T120000000000Z.zip"
        with zipfile.ZipFile(self.state_archive) as source, zipfile.ZipFile(replacement, "w") as target:
            for name in source.namelist():
                payload = source.read(name)
                if name == "manifest.json":
                    manifest = json.loads(payload)
                    manifest["created_at"] = (self.now + timedelta(hours=1)).isoformat()
                    payload = json.dumps(manifest).encode()
                target.writestr(name, payload)
        replacement.chmod(0o600)
        result = self.audit()
        self.assertEqual(result["decision"], "NO_GO")
        self.assertGreaterEqual(result["summary"]["state_archives"]["invalid"], 1)

    def test_retention_shortfall_is_warning_not_hard_failure(self):
        result = self.audit(state_target_retention=3, media_target_retention=3)
        self.assertEqual(result["decision"], "GO")
        self.assertGreaterEqual(result["summary"]["warnings"], 2)

    def test_separate_filesystem_requirement_fails_when_same_device(self):
        result = self.audit(require_separate_filesystems=True)
        self.assertEqual(result["decision"], "NO_GO")
        self.assertTrue(any("filesystem_separation" in c["name"] and not c["ok"]
                            for c in result["filesystem_separation"]))

    def test_separate_filesystem_is_reported_as_warning_by_default(self):
        result = self.audit()
        self.assertTrue(any(c.get("warning") for c in result["filesystem_separation"]))

    def test_minimum_archive_policy_is_enforced(self):
        result = self.audit(state_minimum_archives=2)
        self.assertEqual(result["decision"], "NO_GO")

    def test_boolean_policy_values_are_rejected(self):
        with self.assertRaises(ValueError):
            self.audit(state_minimum_archives=True)

    def test_naive_clock_is_rejected(self):
        with self.assertRaises(ValueError):
            self.audit(now=datetime.now())

    def test_retention_target_cannot_be_lower_than_minimum(self):
        with self.assertRaises(ValueError):
            self.audit(state_minimum_archives=3, state_target_retention=2)


if __name__ == "__main__":
    unittest.main()
