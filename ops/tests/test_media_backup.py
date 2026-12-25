import io
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import media_backup
from media_backup import create_media_backup, restore_media_backup, verify_media_backup


class MediaBackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.media = self.root / "media"
        (self.media / "albums" / "test").mkdir(parents=True)
        (self.media / "albums" / "test" / "song.mp3").write_bytes(b"fake audio bytes")
        (self.media / "news.wav").write_bytes(b"news audio bytes")
        self.backups = self.root / "backups"

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_and_verify_archive_with_manifest(self):
        bundle = create_media_backup(self.media, self.backups)
        self.assertEqual(bundle.stat().st_mode & 0o777, 0o600)
        report = verify_media_backup(bundle)
        self.assertEqual(report["file_count"], 2)
        self.assertEqual(report["total_bytes"], len(b"fake audio bytes") + len(b"news audio bytes"))

    def test_restore_preserves_relative_paths_and_content(self):
        bundle = create_media_backup(self.media, self.backups)
        target = self.root / "restored-media"
        restore_media_backup(bundle, target)
        self.assertEqual((target / "albums" / "test" / "song.mp3").read_bytes(), b"fake audio bytes")
        self.assertEqual((target / "news.wav").read_bytes(), b"news audio bytes")
        self.assertEqual((target / "news.wav").stat().st_mode & 0o777, 0o640)

    def test_restore_refuses_to_overwrite_existing_destination(self):
        bundle = create_media_backup(self.media, self.backups)
        target = self.root / "existing"
        target.mkdir()
        with self.assertRaises(FileExistsError):
            restore_media_backup(bundle, target)

    def test_tampered_media_is_rejected(self):
        bundle = create_media_backup(self.media, self.backups)
        bad = self.backups / "tampered.tar"
        with tarfile.open(bundle, "r:") as source, tarfile.open(bad, "w") as target:
            for member in source.getmembers():
                data = source.extractfile(member).read() if member.isfile() else b""
                if member.name == "media/news.wav":
                    data = b"tampered"
                info = tarfile.TarInfo(member.name)
                info.size = len(data)
                target.addfile(info, io.BytesIO(data) if member.isfile() else None)
        with self.assertRaisesRegex(ValueError, "size mismatch|checksum mismatch"):
            verify_media_backup(bad)

    def test_archive_path_traversal_rejected(self):
        bad = self.backups / "traversal.tar"
        bad.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(bad, "w") as archive:
            payload = b"x"
            info = tarfile.TarInfo("media/../../escape.mp3")
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
            manifest = {"format": "rf983-media-backup-v1", "file_count": 1,
                        "total_bytes": 1, "files": [{"path": "media/../../escape.mp3",
                        "sha256": "2d711642b726b04401627ca9fbac32f5c8530fb1903cc4db02258717921a4881",
                        "bytes": 1}]}
            raw = json.dumps(manifest).encode()
            info = tarfile.TarInfo("manifest.json")
            info.size = len(raw)
            archive.addfile(info, io.BytesIO(raw))
        with self.assertRaisesRegex(ValueError, "unsafe"):
            verify_media_backup(bad)

    def test_file_added_between_inventory_and_snapshot_is_rejected(self):
        original = media_backup._media_tree_identity
        inserted = False

        def add_file_before_snapshot(root):
            nonlocal inserted
            if not inserted:
                (self.media / "between-inventory-and-snapshot.mp3").write_bytes(b"late file")
                inserted = True
            return original(root)

        with patch.object(
            media_backup, "_media_tree_identity", side_effect=add_file_before_snapshot
        ):
            with self.assertRaisesRegex(ValueError, "inventory changed"):
                create_media_backup(self.media, self.backups)
        self.assertEqual(list(self.backups.glob("rf983-media-*.tar")), [])

    def test_source_mutation_between_hash_and_archive_is_rejected(self):
        original = media_backup._add_stable_media_file

        def mutate_then_archive(archive, path, arcname, identity):
            path.write_bytes(path.read_bytes() + b" changed")
            return original(archive, path, arcname, identity)

        with patch.object(
            media_backup, "_add_stable_media_file", side_effect=mutate_then_archive
        ):
            with self.assertRaisesRegex(ValueError, "replaced after hashing"):
                create_media_backup(self.media, self.backups)
        self.assertEqual(list(self.backups.glob("rf983-media-*.tar")), [])

    def test_new_file_during_backup_prevents_archive_publication(self):
        original = media_backup._add_stable_media_file
        inserted = False

        def add_file_during_backup(archive, path, arcname, identity):
            nonlocal inserted
            result = original(archive, path, arcname, identity)
            if not inserted:
                (self.media / "late-arrival.mp3").write_bytes(b"late media")
                inserted = True
            return result

        with patch.object(
            media_backup, "_add_stable_media_file", side_effect=add_file_during_backup
        ):
            with self.assertRaisesRegex(ValueError, "media tree changed"):
                create_media_backup(self.media, self.backups)
        self.assertEqual(list(self.backups.glob("rf983-media-*.tar")), [])

    def test_empty_directory_change_during_backup_is_detected(self):
        original = media_backup._add_stable_media_file
        inserted = False

        def add_directory_during_backup(archive, path, arcname, identity):
            nonlocal inserted
            result = original(archive, path, arcname, identity)
            if not inserted:
                (self.media / "new-empty-folder").mkdir()
                inserted = True
            return result

        with patch.object(
            media_backup, "_add_stable_media_file", side_effect=add_directory_during_backup
        ):
            with self.assertRaisesRegex(ValueError, "media tree changed"):
                create_media_backup(self.media, self.backups)
        self.assertEqual(list(self.backups.glob("rf983-media-*.tar")), [])

    def test_symlink_swap_between_hash_and_archive_is_rejected(self):
        original = media_backup._add_stable_media_file
        song = self.media / "albums" / "test" / "song.mp3"
        held = song.with_suffix(".held")

        def replace_then_archive(archive, path, arcname, identity):
            path.rename(held)
            path.symlink_to(self.media / "news.wav")
            return original(archive, path, arcname, identity)

        with patch.object(
            media_backup, "_add_stable_media_file", side_effect=replace_then_archive
        ):
            with self.assertRaises((OSError, ValueError)):
                create_media_backup(self.media, self.backups)
        self.assertEqual(list(self.backups.glob("rf983-media-*.tar")), [])

    def test_symbolic_links_are_rejected(self):
        link = self.media / "link.mp3"
        try:
            link.symlink_to(self.media / "news.wav")
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        with self.assertRaisesRegex(ValueError, "symbolic links"):
            create_media_backup(self.media, self.backups)

    def test_backup_destination_cannot_be_inside_media_root(self):
        with self.assertRaisesRegex(ValueError, "outside"):
            create_media_backup(self.media, self.media / "backups")

    def test_retention_keeps_newest_archives(self):
        for _ in range(3):
            create_media_backup(self.media, self.backups, keep=2)
        self.assertEqual(len(list(self.backups.glob("rf983-media-*.tar"))), 2)


if __name__ == "__main__":
    unittest.main()
