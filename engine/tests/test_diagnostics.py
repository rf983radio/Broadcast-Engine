import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from automation import AutomationStore
from diagnostics import build_report
from playout_status import RuntimeStatus


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.media = self.root / "media"
        self.media.mkdir()
        (self.media / "song.mp3").write_bytes(b"fixture-audio")
        self.store = AutomationStore(self.root / "automation.sqlite3", self.media)
        self.track = self.store.add_track("Song", "Artist", "ml", "music", "song.mp3", 180)
        self.runtime = self.root / "runtime.json"
        RuntimeStatus(self.runtime).update("playing", item_id=self.track.id, title="Song")
        self.monitor = self.root / "monitor.json"
        stamp = datetime.now(timezone.utc).isoformat()
        self.monitor.write_text(
            '{"ok":true,"status":"healthy","checked_at":"' + stamp +
            '","checks":[{"name":"runtime_heartbeat","ok":true},'
            '{"name":"control_api","ok":true},{"name":"public_stream","ok":true}]}',
            encoding="utf-8")
        self.watchdog = self.root / "watchdog.json"
        self.media_backups = self.root / "media-backups"
        self.media_backups.mkdir()
        (self.media_backups / "rf983-media-test.tar").write_bytes(b"archive-fixture")
        self.watchdog.write_text(
            '{"state":"healthy","updated_at":"' + stamp + '"}', encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def report(self, configured=True):
        return build_report(self.store, runtime_path=self.runtime,
                            monitor_path=self.monitor, watchdog_path=self.watchdog,
                            media_backup_path=self.media_backups,
                            public_stream_configured=configured)

    def test_healthy_local_snapshot_remains_degraded_until_listener_is_verified(self):
        report = self.report()
        self.assertEqual(report["state"], "degraded")
        self.assertEqual(report["summary"]["failed"], 0)
        self.assertGreaterEqual(report["summary"]["warnings"], 1)
        self.assertTrue(any("not proof" in item for item in report["limitations"]))

    def test_missing_media_backup_blocks_readiness(self):
        for archive in self.media_backups.glob("rf983-media-*.tar"):
            archive.unlink()
        report = self.report()
        item = next(x for x in report["checks"] if x["key"] == "media_backup")
        self.assertEqual(item["state"], "fail")
        self.assertEqual(report["state"], "blocked")

    def test_stale_media_backup_blocks_readiness(self):
        import os
        archive = next(self.media_backups.glob("rf983-media-*.tar"))
        old = (datetime.now(timezone.utc) - timedelta(days=9)).timestamp()
        os.utime(archive, (old, old))
        report = self.report()
        item = next(x for x in report["checks"] if x["key"] == "media_backup")
        self.assertEqual(item["state"], "fail")
        self.assertEqual(report["state"], "blocked")

    def test_recent_media_backup_is_reported_without_claiming_integrity(self):
        report = self.report()
        item = next(x for x in report["checks"] if x["key"] == "media_backup")
        self.assertEqual(item["state"], "pass")
        self.assertIn("verification is separate", item["detail"])

    def test_unconfigured_stream_blocks_readiness(self):
        report = self.report(configured=False)
        self.assertEqual(report["state"], "blocked")
        item = next(x for x in report["checks"] if x["key"] == "public_stream_configuration")
        self.assertEqual(item["state"], "fail")

    def test_missing_monitor_blocks_readiness(self):
        self.monitor.unlink()
        self.assertEqual(self.report()["state"], "blocked")

    def test_stale_runtime_blocks_readiness(self):
        self.runtime.unlink()
        self.assertEqual(self.report()["state"], "blocked")

    def test_missing_watchdog_is_warning_not_false_success(self):
        self.watchdog.unlink()
        report = self.report()
        self.assertEqual(report["state"], "degraded")
        item = next(x for x in report["checks"] if x["key"] == "public_stream_watchdog")
        self.assertEqual(item["state"], "warn")

    def test_stale_watchdog_blocks_readiness(self):
        stale = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        self.watchdog.write_text(
            '{"state":"healthy","updated_at":"' + stale + '"}', encoding="utf-8")
        report = self.report()
        item = next(x for x in report["checks"] if x["key"] == "public_stream_watchdog")
        self.assertEqual(item["state"], "fail")
        self.assertEqual(report["state"], "blocked")

    def test_corrupt_database_is_reported_without_leaking_path(self):
        db_path = self.store.database
        db_path.write_bytes(b"not a sqlite database")
        report = self.report()
        item = next(x for x in report["checks"] if x["key"] == "automation_database")
        self.assertEqual(item["state"], "fail")
        self.assertNotIn(str(db_path), str(report))


if __name__ == "__main__":
    unittest.main()
