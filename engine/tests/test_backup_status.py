import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backup_status import read_backup_status


class BackupStatusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state = self.root / "state"
        self.media = self.root / "media"
        self.state.mkdir()
        self.media.mkdir()
        self.now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, directory, name, age_hours=1):
        path = directory / name
        path.write_bytes(b"RF983 backup fixture")
        stamp = (self.now - timedelta(hours=age_hours)).timestamp()
        import os
        os.utime(path, (stamp, stamp))
        return path

    def test_fresh_state_and_media_backups_are_reported_without_paths(self):
        self.write(self.state, "rf983-backup-20261220T110000000000Z.zip")
        self.write(self.media, "rf983-media-20261220T110000000000Z.tar")
        result = read_backup_status(state_dir=self.state, media_dir=self.media, now=self.now)
        self.assertEqual(result["state"], "healthy")
        self.assertEqual(result["summary"], {"fresh": 2, "attention": 0, "total": 2})
        self.assertTrue(all(item["available"] for item in result["items"]))
        self.assertTrue(all(item["integrity"] == "not_checked" for item in result["items"]))
        self.assertNotIn(str(self.root), str(result))

    def test_missing_backups_fail_closed(self):
        result = read_backup_status(state_dir=self.state, media_dir=self.media, now=self.now)
        self.assertEqual(result["state"], "degraded")
        self.assertEqual([item["status"] for item in result["items"]], ["missing", "missing"])

    def test_stale_backup_is_reported(self):
        self.write(self.state, "rf983-backup-20261218T000000000000Z.zip", age_hours=48)
        result = read_backup_status(state_dir=self.state, media_dir=self.media, now=self.now)
        self.assertEqual(result["items"][0]["status"], "stale")
        self.assertEqual(result["items"][1]["status"], "missing")

    def test_newest_backup_is_selected_by_file_timestamp(self):
        self.write(self.state, "rf983-backup-20261219T000000000000Z.zip", age_hours=24)
        self.write(self.state, "rf983-backup-20261220T110000000000Z.zip", age_hours=1)
        result = read_backup_status(state_dir=self.state, media_dir=self.media, now=self.now)
        self.assertEqual(result["items"][0]["age_seconds"], 3600)

    def test_symlink_backup_directory_is_rejected(self):
        link = self.root / "state-link"
        link.symlink_to(self.state, target_is_directory=True)
        result = read_backup_status(state_dir=link, media_dir=self.media, now=self.now)
        self.assertEqual(result["items"][0]["status"], "invalid")

    def test_future_backup_timestamp_is_rejected(self):
        path = self.state / "rf983-backup-20261220T130000000000Z.zip"
        path.write_bytes(b"future")
        future = (self.now + timedelta(hours=1)).timestamp()
        import os
        os.utime(path, (future, future))
        result = read_backup_status(state_dir=self.state, media_dir=self.media, now=self.now)
        self.assertEqual(result["items"][0]["status"], "invalid")

    def test_invalid_freshness_threshold_fails_closed(self):
        result = read_backup_status(state_dir=self.state, media_dir=self.media,
                                    state_max_age_hours=float("inf"), now=self.now)
        self.assertEqual(result["items"][0]["status"], "invalid")
        self.assertEqual(result["items"][1]["status"], "missing")

    def test_symlink_archive_is_not_counted(self):
        target = self.write(self.media, "rf983-media-20261220T110000000000Z.tar")
        (self.media / "rf983-media-20261220T120000000000Z.tar").symlink_to(target)
        result = read_backup_status(state_dir=self.state, media_dir=self.media, now=self.now)
        self.assertEqual(result["items"][1]["status"], "fresh")
        self.assertEqual(result["items"][1]["age_seconds"], 3600)


if __name__ == "__main__":
    unittest.main()
