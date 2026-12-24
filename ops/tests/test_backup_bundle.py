import json
import os
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import backup_bundle
from backup_bundle import create_bundle
from restore_bundle import _private_copy, restore_bundle, verify_bundle


class BackupBundleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state = self.root / "state.json"
        self.db = self.root / "automation.sqlite3"
        self.backups = self.root / "backups"
        self.state.write_text(json.dumps({"now_playing": {"title": "Test"}}), encoding="utf-8")
        with sqlite3.connect(self.db) as conn:
            conn.execute("CREATE TABLE tracks(id TEXT PRIMARY KEY, title TEXT)")
            conn.execute("INSERT INTO tracks VALUES('t1', 'Fixture')")
        self.bundle = create_bundle(self.state, self.db, self.backups)

    def tearDown(self):
        self.tmp.cleanup()

    def test_bundle_contains_manifest_and_both_state_stores(self):
        with zipfile.ZipFile(self.bundle) as archive:
            self.assertEqual(set(archive.namelist()), {"manifest.json", "state.json", "automation.sqlite3"})
        self.assertEqual(self.bundle.stat().st_mode & 0o777, 0o600)


    def test_staged_bundle_is_read_back_and_verified_before_return(self):
        with zipfile.ZipFile(self.bundle) as archive:
            manifest = json.loads(archive.read("manifest.json"))
        backup_bundle._verify_staged_bundle(self.bundle, manifest)

    def test_failed_staged_verification_never_publishes_a_backup(self):
        destination = self.root / "failed-publication"
        with patch.object(
            backup_bundle, "_verify_staged_bundle",
            side_effect=RuntimeError("injected staged archive verification failure"),
        ):
            with self.assertRaisesRegex(RuntimeError, "staged archive verification"):
                create_bundle(self.state, self.db, destination)
        self.assertEqual(list(destination.glob("rf983-backup-*.zip")), [])
        self.assertEqual(list(destination.glob(".rf983-bundle-*.tmp")), [])

    def test_publication_refuses_to_overwrite_existing_backup(self):
        temporary = self.root / "staged.zip"
        target = self.root / "existing.zip"
        temporary.write_bytes(b"new verified archive")
        target.write_bytes(b"previous known-good backup")
        with self.assertRaises(FileExistsError):
            backup_bundle._publish_no_replace(temporary, target)
        self.assertEqual(target.read_bytes(), b"previous known-good backup")
        self.assertEqual(temporary.read_bytes(), b"new verified archive")

    def test_publication_links_verified_archive_and_removes_staging_name(self):
        temporary = self.root / "staged.zip"
        target = self.root / "published.zip"
        temporary.write_bytes(b"verified archive")
        backup_bundle._publish_no_replace(temporary, target)
        self.assertEqual(target.read_bytes(), b"verified archive")
        self.assertFalse(temporary.exists())

    def test_restore_replaces_both_state_stores(self):
        target_state = self.root / "restore" / "state.json"
        target_db = self.root / "restore" / "automation.sqlite3"
        target_state.parent.mkdir()
        target_state.write_text('{"old": true}', encoding="utf-8")
        with sqlite3.connect(target_db) as conn:
            conn.execute("CREATE TABLE old_table(x)")
        restore_bundle(self.bundle, target_state, target_db)
        self.assertEqual(json.loads(target_state.read_text())["now_playing"]["title"], "Test")
        with sqlite3.connect(target_db) as conn:
            self.assertEqual(conn.execute("SELECT title FROM tracks").fetchone()[0], "Fixture")
            self.assertIsNone(conn.execute("SELECT name FROM sqlite_master WHERE name='old_table'").fetchone())
        self.assertEqual(target_state.stat().st_mode & 0o777, 0o600)
        self.assertEqual(target_db.stat().st_mode & 0o777, 0o600)

    def test_failed_second_replace_rolls_back_first_target(self):
        target_state = self.root / "restore" / "state.json"
        target_db = self.root / "restore" / "automation.sqlite3"
        target_state.parent.mkdir()
        target_state.write_text('{"keep": "old-state"}', encoding="utf-8")
        with sqlite3.connect(target_db) as conn:
            conn.execute("CREATE TABLE old_table(value TEXT)")
            conn.execute("INSERT INTO old_table VALUES('preserve-me')")
        original_state = target_state.read_bytes()
        original_db = target_db.read_bytes()
        real_replace = os.replace
        calls = 0

        def fail_second_replace(source, destination):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("injected state replacement failure")
            return real_replace(source, destination)

        with patch("restore_bundle.os.replace", side_effect=fail_second_replace):
            with self.assertRaisesRegex(OSError, "injected state replacement failure"):
                restore_bundle(self.bundle, target_state, target_db)

        self.assertEqual(target_state.read_bytes(), original_state)
        self.assertEqual(target_db.read_bytes(), original_db)
        self.assertEqual(list(target_state.parent.glob(".*.rf983-stage-*")), [])
        self.assertEqual(list(target_state.parent.glob(".*.rf983-rollback-*")), [])

    def test_failed_restore_removes_new_first_target_when_no_old_file_existed(self):
        target_state = self.root / "restore" / "state.json"
        target_db = self.root / "restore" / "automation.sqlite3"
        target_state.parent.mkdir()
        target_state.write_text('{"keep": true}', encoding="utf-8")
        original_state = target_state.read_bytes()
        real_replace = os.replace
        calls = 0

        def fail_second_replace(source, destination):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("injected state replacement failure")
            return real_replace(source, destination)

        with patch("restore_bundle.os.replace", side_effect=fail_second_replace):
            with self.assertRaisesRegex(OSError, "injected state replacement failure"):
                restore_bundle(self.bundle, target_state, target_db)

        self.assertEqual(target_state.read_bytes(), original_state)
        self.assertFalse(target_db.exists())

    def test_failed_rollback_retains_and_reports_recovery_copy(self):
        target_state = self.root / "restore" / "state.json"
        target_db = self.root / "restore" / "automation.sqlite3"
        target_state.parent.mkdir()
        target_state.write_text('{"keep": true}', encoding="utf-8")
        with sqlite3.connect(target_db) as conn:
            conn.execute("CREATE TABLE old_table(value TEXT)")
        real_replace = os.replace
        calls = 0

        def fail_install_and_rollback(source, destination):
            nonlocal calls
            calls += 1
            if calls in {2, 3}:
                raise OSError("injected replacement failure")
            return real_replace(source, destination)

        with patch("restore_bundle.os.replace", side_effect=fail_install_and_rollback):
            with self.assertRaisesRegex(RuntimeError, "retained recovery copies"):
                restore_bundle(self.bundle, target_state, target_db)

        retained = list(target_db.parent.glob(".*.rf983-rollback-*"))
        self.assertEqual(len(retained), 1)
        self.assertTrue(retained[0].is_file())
        self.assertEqual(retained[0].stat().st_mode & 0o777, 0o600)
        # The untouched state target's unnecessary rollback copy is cleaned up.
        self.assertEqual(list(target_state.parent.glob(".state.json.rf983-rollback-*")), [])

    def test_symlink_restore_target_is_rejected_without_touching_link(self):
        target_state = self.root / "restore" / "state.json"
        target_db = self.root / "restore" / "automation.sqlite3"
        target_state.parent.mkdir()
        protected = self.root / "protected.json"
        protected.write_text('{"do_not_change": true}', encoding="utf-8")
        target_state.symlink_to(protected)
        with self.assertRaisesRegex(ValueError, "symlink or special file"):
            restore_bundle(self.bundle, target_state, target_db)
        self.assertEqual(json.loads(protected.read_text()), {"do_not_change": True})
        self.assertFalse(target_db.exists())

    def test_tampered_backup_is_rejected_without_changing_targets(self):
        bad = self.backups / "tampered.zip"
        with zipfile.ZipFile(self.bundle) as source, zipfile.ZipFile(bad, "w") as target:
            for name in source.namelist():
                data = source.read(name)
                if name == "state.json":
                    data = b'{"changed":true}'
                target.writestr(name, data)
        target_state = self.root / "keep" / "state.json"
        target_db = self.root / "keep" / "automation.sqlite3"
        target_state.parent.mkdir()
        target_state.write_text('{"keep": true}')
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            restore_bundle(bad, target_state, target_db)
        self.assertEqual(json.loads(target_state.read_text()), {"keep": True})
        self.assertFalse(target_db.exists())

    def test_invalid_state_rejected(self):
        self.state.write_text("not json")
        with self.assertRaises(ValueError):
            create_bundle(self.state, self.db, self.backups)

    def test_missing_database_rejected(self):
        with self.assertRaises(FileNotFoundError):
            create_bundle(self.state, self.root / "missing.sqlite3", self.backups)

    def test_verify_only_does_not_change_targets(self):
        with tempfile.TemporaryDirectory() as work:
            verify_bundle(self.bundle, Path(work))
        self.assertEqual(json.loads(self.state.read_text())["now_playing"]["title"], "Test")



    def test_private_copy_rejects_source_mutation_during_copy(self):
        source = self.root / "changing-source.json"
        source.write_bytes(b"original")
        destination = self.root / "destination"
        destination.mkdir()
        real_fstat = os.fstat
        calls = 0

        def mutate_before_final_check(descriptor):
            nonlocal calls
            calls += 1
            if calls == 2:
                # Change the already-open source after its initial identity snapshot.
                with source.open("ab") as changed:
                    changed.write(b"-changed")
            return real_fstat(descriptor)

        with patch("restore_bundle.os.fstat", side_effect=mutate_before_final_check):
            with self.assertRaisesRegex(ValueError, "changed while being copied"):
                _private_copy(source, destination, ".copy-")
        self.assertEqual(list(destination.iterdir()), [])

    def test_private_copy_rejects_symlink_source(self):
        protected = self.root / "protected-source.json"
        protected.write_text('{"secret": "must-not-be-copied"}', encoding="utf-8")
        alias = self.root / "source-alias.json"
        alias.symlink_to(protected)
        destination = self.root / "destination"
        destination.mkdir()
        with self.assertRaisesRegex(ValueError, "regular non-symlink"):
            _private_copy(alias, destination, ".copy-")
        self.assertEqual(list(destination.iterdir()), [])

    def test_restore_refuses_symlink_target_without_modifying_target_or_other_store(self):
        target_state = self.root / "restore" / "state.json"
        target_db = self.root / "restore" / "automation.sqlite3"
        target_state.parent.mkdir()
        target_state.write_text('{"keep": "old-state"}', encoding="utf-8")
        protected = self.root / "protected-database.sqlite3"
        protected.write_bytes(b"do-not-touch")
        target_db.symlink_to(protected)
        original_state = target_state.read_bytes()
        with self.assertRaisesRegex(ValueError, "regular file"):
            restore_bundle(self.bundle, target_state, target_db)
        self.assertEqual(target_state.read_bytes(), original_state)
        self.assertEqual(protected.read_bytes(), b"do-not-touch")
        self.assertTrue(target_db.is_symlink())


    def test_restore_verification_streams_members_instead_of_unbounded_read(self):
        with tempfile.TemporaryDirectory() as work:
            with patch("zipfile.ZipFile.read", side_effect=AssertionError("unbounded read used")):
                verify_bundle(self.bundle, Path(work))

    def test_restore_verification_refuses_preexisting_symlink_output(self):
        with tempfile.TemporaryDirectory() as work:
            directory = Path(work)
            protected = self.root / "protected.json"
            protected.write_text('{"must_remain": true}', encoding="utf-8")
            (directory / "state.json").symlink_to(protected)
            with self.assertRaises(OSError):
                verify_bundle(self.bundle, directory)
            self.assertEqual(json.loads(protected.read_text(encoding="utf-8")), {"must_remain": True})

    def test_restore_verification_rejects_zip_symlink_member(self):
        bad = self.root / "symlink-member.zip"
        with zipfile.ZipFile(self.bundle) as source, zipfile.ZipFile(bad, "w") as target:
            for name in source.namelist():
                data = source.read(name)
                info = zipfile.ZipInfo(name)
                if name == "state.json":
                    info.create_system = 3
                    info.external_attr = (0o120777 << 16)
                target.writestr(info, data)
        with tempfile.TemporaryDirectory() as work:
            with self.assertRaisesRegex(ValueError, "non-regular or special-file"):
                verify_bundle(bad, Path(work))



    def test_restore_verification_rejects_symlink_archive_input(self):
        link = self.root / "backup-link.zip"
        link.symlink_to(self.bundle)
        with tempfile.TemporaryDirectory() as work:
            with self.assertRaisesRegex(ValueError, "symlink/special file"):
                verify_bundle(link, Path(work))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFO creation is unavailable")
    def test_restore_verification_rejects_fifo_archive_without_blocking(self):
        fifo = self.root / "backup.fifo"
        os.mkfifo(fifo)
        with tempfile.TemporaryDirectory() as work:
            with self.assertRaisesRegex(ValueError, "regular file"):
                verify_bundle(fifo, Path(work))


if __name__ == "__main__":
    unittest.main()
