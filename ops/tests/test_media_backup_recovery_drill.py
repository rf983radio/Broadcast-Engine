import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from media_backup import create_media_backup
from media_backup_recovery_drill import run_media_recovery_drill


class MediaBackupRecoveryDrillTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.media = self.root / "media"
        (self.media / "albums" / "demo").mkdir(parents=True)
        (self.media / "albums" / "demo" / "track.mp3").write_bytes(b"RF983 test audio")
        (self.media / "bulletin.wav").write_bytes(b"Malayalam bulletin fixture")
        self.backups = self.root / "backups"
        self.bundle = create_media_backup(self.media, self.backups)

    def tearDown(self):
        self.tmp.cleanup()

    def test_valid_archive_passes_isolated_restore(self):
        report = run_media_recovery_drill(self.bundle)
        self.assertTrue(report["ok"])
        self.assertEqual(report["scope"], "isolated_temporary_media_restore")
        self.assertEqual(report["summary"]["failed"], 0)
        self.assertEqual(
            {item["name"] for item in report["checks"]},
            {"archive_integrity", "restored_file_inventory",
             "restored_content_checksums", "restored_permissions", "isolated_cleanup"},
        )

    def test_drill_does_not_modify_source_media_or_archive(self):
        media_before = {
            path.relative_to(self.media).as_posix(): path.read_bytes()
            for path in self.media.rglob("*") if path.is_file()
        }
        archive_before = self.bundle.read_bytes()
        report = run_media_recovery_drill(self.bundle)
        self.assertTrue(report["ok"])
        self.assertEqual(self.bundle.read_bytes(), archive_before)
        media_after = {
            path.relative_to(self.media).as_posix(): path.read_bytes()
            for path in self.media.rglob("*") if path.is_file()
        }
        self.assertEqual(media_after, media_before)

    def test_tampered_archive_fails_closed(self):
        tampered = self.backups / "tampered.tar"
        raw = bytearray(self.bundle.read_bytes())
        with tarfile.open(self.bundle, mode="r:") as archive:
            member = archive.getmember("media/albums/demo/track.mp3")
            raw[member.offset_data] ^= 1
        tampered.write_bytes(raw)
        report = run_media_recovery_drill(tampered)
        self.assertFalse(report["ok"])
        self.assertEqual(report["summary"]["failed"], 1)
        self.assertEqual(report["checks"][0]["name"], "archive_restore")

    def test_missing_archive_returns_redacted_failure(self):
        missing = self.root / "missing.tar"
        report = run_media_recovery_drill(missing)
        rendered = json.dumps(report)
        self.assertFalse(report["ok"])
        self.assertNotIn(str(missing), rendered)
        self.assertIn("no production target was used", rendered)

    def test_invalid_tar_returns_report_not_exception(self):
        invalid = self.root / "invalid.tar"
        invalid.write_text("not a tar archive", encoding="utf-8")
        report = run_media_recovery_drill(invalid)
        self.assertFalse(report["ok"])
        self.assertEqual(report["summary"]["failed"], 1)


if __name__ == "__main__":
    unittest.main()
