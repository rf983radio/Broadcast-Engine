import io
import json
import sqlite3
import sys
import tempfile
import unittest
import zipfile
import tarfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backup_bundle import create_bundle
import backup_recovery_drill
from backup_recovery_drill import run_recovery_drill
from media_backup import create_media_backup


class BackupRecoveryDrillTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state = self.root / "state.json"
        self.database = self.root / "automation.sqlite3"
        self.backups = self.root / "backups"
        self.media = self.root / "media"
        self.media.mkdir()
        (self.media / "albums" / "test").mkdir(parents=True)
        (self.media / "albums" / "test" / "song.mp3").write_bytes(b"fixture track bytes")
        (self.media / "news.wav").write_bytes(b"fixture Malayalam bulletin bytes")
        self.state.write_text(json.dumps({"now_playing": {"title": "Fixture"}}),
                              encoding="utf-8")
        with sqlite3.connect(self.database) as connection:
            connection.execute("CREATE TABLE tracks(id TEXT PRIMARY KEY, title TEXT)")
            connection.execute("INSERT INTO tracks VALUES('track-1', 'Fixture track')")
        self.bundle = create_bundle(self.state, self.database, self.backups)
        self.media_bundle = create_media_backup(self.media, self.backups / "media")

    def tearDown(self):
        self.tmp.cleanup()

    def test_valid_bundle_completes_isolated_restore(self):
        report = run_recovery_drill(self.bundle)
        self.assertTrue(report["ok"])
        self.assertEqual(report["scope"], "isolated_temporary_restore")
        self.assertEqual(report["summary"]["failed"], 0)
        self.assertEqual(len(report["artifacts"]), 1)
        self.assertEqual(report["artifacts"][0]["kind"], "state_database_zip")
        self.assertEqual(len(report["artifacts"][0]["sha256"]), 64)
        self.assertIn("source_artifacts_unchanged", {item["name"] for item in report["checks"]})
        names = {item["name"] for item in report["checks"]}
        self.assertEqual(names, {
            "isolated_restore",
            "restored_state_json",
            "restored_sqlite_integrity",
            "restored_file_permissions",
            "restore_rollback_integrity",
            "source_artifacts_unchanged",
        })

    def test_drill_injects_second_replace_failure_and_proves_rollback(self):
        report = run_recovery_drill(self.bundle)
        rollback = next(
            item for item in report["checks"]
            if item["name"] == "restore_rollback_integrity"
        )
        self.assertTrue(rollback["ok"], rollback["detail"])
        self.assertIn("byte-identical", rollback["detail"])
        self.assertIn("cleaned", rollback["detail"])

    def test_full_state_database_and_media_restore(self):
        report = run_recovery_drill(self.bundle, self.media_bundle)
        self.assertTrue(report["ok"])
        self.assertEqual(report["scope"], "isolated_state_database_media_restore")
        self.assertEqual(report["schema_version"], 2)
        self.assertEqual(report["summary"]["failed"], 0)
        names = {item["name"] for item in report["checks"]}
        self.assertIn("isolated_media_restore", names)
        media_check = next(item for item in report["checks"] if item["name"] == "isolated_media_restore")
        self.assertIn("2 media files", media_check["detail"])

    def test_full_drill_does_not_change_original_state_database_or_media(self):
        original_state = self.state.read_bytes()
        original_song = (self.media / "albums" / "test" / "song.mp3").read_bytes()
        with sqlite3.connect(self.database) as connection:
            original_title = connection.execute(
                "SELECT title FROM tracks WHERE id='track-1'"
            ).fetchone()[0]
        report = run_recovery_drill(self.bundle, self.media_bundle)
        self.assertTrue(report["ok"])
        self.assertEqual(self.state.read_bytes(), original_state)
        self.assertEqual((self.media / "albums" / "test" / "song.mp3").read_bytes(), original_song)
        with sqlite3.connect(self.database) as connection:
            self.assertEqual(
                connection.execute("SELECT title FROM tracks WHERE id='track-1'").fetchone()[0],
                original_title,
            )


    def test_source_archive_mutation_during_drill_fails_closed(self):
        real_restore = backup_recovery_drill.restore_bundle

        def restore_then_mutate(bundle, state_target, database_target):
            real_restore(bundle, state_target, database_target)
            with Path(bundle).open("ab") as stream:
                stream.write(b"unexpected-source-change")

        with patch.object(
            backup_recovery_drill, "restore_bundle", side_effect=restore_then_mutate
        ):
            report = run_recovery_drill(self.bundle)
        self.assertFalse(report["ok"])
        check = next(
            item for item in report["checks"]
            if item["name"] == "source_artifacts_unchanged"
        )
        self.assertFalse(check["ok"])

    def test_evidence_report_is_private_atomic_and_never_overwrites(self):
        report = run_recovery_drill(self.bundle, self.media_bundle)
        destination = self.root / "evidence" / "recovery.json"
        backup_recovery_drill._write_json_report(report, destination)
        self.assertEqual(destination.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(destination.read_text(encoding="utf-8")), report)
        with self.assertRaises(FileExistsError):
            backup_recovery_drill._write_json_report(report, destination)
        self.assertEqual(
            list(destination.parent.glob(".rf983-recovery-report-*.tmp")), []
        )

    def test_tampered_bundle_fails_closed(self):
        tampered = self.backups / "tampered.zip"
        with zipfile.ZipFile(self.bundle) as source, zipfile.ZipFile(tampered, "w") as target:
            for name in source.namelist():
                data = source.read(name)
                if name == "state.json":
                    data = b'{"tampered":true}'
                target.writestr(name, data)
        report = run_recovery_drill(tampered)
        self.assertFalse(report["ok"])
        self.assertEqual(report["summary"]["failed"], 1)
        self.assertEqual(report["checks"][0]["name"], "isolated_restore")

    def test_tampered_media_fails_closed_without_touching_source_media(self):
        tampered = self.backups / "tampered-media.tar"
        with tarfile.open(self.media_bundle, "r:") as source, tarfile.open(tampered, "w") as target:
            for member in source.getmembers():
                data = source.extractfile(member).read() if member.isfile() else b""
                if member.name == "media/news.wav":
                    data = b"tampered media"
                info = tarfile.TarInfo(member.name)
                info.size = len(data)
                target.addfile(info, io.BytesIO(data) if member.isfile() else None)
        report = run_recovery_drill(self.bundle, tampered)
        self.assertFalse(report["ok"])
        self.assertEqual(report["scope"], "isolated_state_database_media_restore")
        self.assertEqual(report["summary"]["failed"], 1)
        self.assertEqual((self.media / "news.wav").read_bytes(), b"fixture Malayalam bulletin bytes")

    def test_missing_bundle_returns_redacted_failure(self):
        missing = self.root / "not-present.zip"
        report = run_recovery_drill(missing)
        rendered = json.dumps(report)
        self.assertFalse(report["ok"])
        self.assertNotIn(str(missing), rendered)
        self.assertIn("no production target was used", rendered)


    def test_artifact_fingerprint_detects_mutation_during_read(self):
        original_read = backup_recovery_drill.os.read
        changed = False

        def read_then_mutate(descriptor, size):
            nonlocal changed
            chunk = original_read(descriptor, size)
            if not changed:
                changed = True
                with self.bundle.open("ab") as stream:
                    stream.write(b"concurrent-change")
            return chunk

        with patch.object(backup_recovery_drill.os, "read", side_effect=read_then_mutate):
            with self.assertRaisesRegex(ValueError, "changed while its identity"):
                backup_recovery_drill._artifact_fingerprint(self.bundle)

    def test_symlink_backup_artifact_is_rejected_before_restore(self):
        linked = self.root / "linked-backup.zip"
        try:
            linked.symlink_to(self.bundle)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        report = run_recovery_drill(linked)
        self.assertFalse(report["ok"])
        restore_check = next(
            item for item in report["checks"] if item["name"] == "isolated_restore"
        )
        self.assertFalse(restore_check["ok"])
        self.assertIn("not a regular file", restore_check["detail"])

    def test_invalid_archive_is_reported_not_raised(self):
        invalid = self.root / "invalid.zip"
        invalid.write_text("not a zip", encoding="utf-8")
        report = run_recovery_drill(invalid)
        self.assertFalse(report["ok"])
        self.assertEqual(report["summary"]["failed"], 1)


if __name__ == "__main__":
    unittest.main()
