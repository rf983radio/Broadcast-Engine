import hashlib
import io
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from cloud.ops.restore_rehearsal import (
    BackupError, inspect_archive, stage_restore, verify_backup,
)


def make_archive(path: Path, members=None) -> None:
    if members is None:
        members = [
            ("config", None), ("data", None), ("custom_apps", None), ("themes", None),
            ("config/config.php", b"<?php // test config"),
            ("data/example.txt", b"non-sensitive test data"),
            ("custom_apps/example/appinfo/info.xml", b"<info/>"),
            ("themes/example/theme.css", b"body{}"),
        ]
    with tarfile.open(path, "w:gz") as tar:
        for name, payload in members:
            if payload is None:
                item = tarfile.TarInfo(name + "/")
                item.type = tarfile.DIRTYPE
                item.mode = 0o755
                tar.addfile(item)
            else:
                data = payload if isinstance(payload, bytes) else payload.encode()
                item = tarfile.TarInfo(name)
                item.size = len(data)
                item.mode = 0o644
                tar.addfile(item, io.BytesIO(data))
    # The verifier deliberately rejects group/world-readable backup archives.
    if os.name != "nt":
        path.chmod(0o600)


def make_backup(root: Path, archive_members=None) -> Path:
    root.mkdir()
    database = root / "database.sql"
    database.write_bytes(b"-- MariaDB dump\nCREATE TABLE test (id INT);\n")
    archive = root / "nextcloud-files.tar.gz"
    make_archive(archive, archive_members)
    lines = []
    for name in ("database.sql", "nextcloud-files.tar.gz"):
        lines.append(f"{hashlib.sha256((root / name).read_bytes()).hexdigest()}  {name}")
    (root / "README.txt").write_text("RF983 CLOUD test backup metadata.\\n", encoding="utf-8")
    manifest = root / "SHA256SUMS"
    manifest.write_text("\n".join(lines) + "\n", encoding="ascii")
    if os.name != "nt":
        for item in root.iterdir():
            item.chmod(0o600)
        root.chmod(0o700)
    return root


class RestoreRehearsalTests(unittest.TestCase):
    def test_valid_backup_is_staged_without_import_or_production_write(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            backup = make_backup(base / "backup")
            target = base / "stage"
            report = stage_restore(backup, target)
            self.assertEqual(report["result"], "STAGED_FOR_ISOLATED_REHEARSAL")
            self.assertFalse(report["sql_import_performed"])
            self.assertEqual((target / "nextcloud-files/data/example.txt").read_bytes(), b"non-sensitive test data")
            self.assertTrue((target / "database.sql").is_file())
            self.assertIn("No SQL import", (target / "RESTORE-REHEARSAL.txt").read_text())

    def test_rejects_tampered_backup(self):
        with tempfile.TemporaryDirectory() as folder:
            backup = make_backup(Path(folder) / "backup")
            (backup / "database.sql").write_bytes(b"tampered")
            with self.assertRaisesRegex(BackupError, "checksum"):
                verify_backup(backup)


    def test_rejects_hardlinked_backup_component(self):
        if not hasattr(os, "link"):
            self.skipTest("hardlinks unavailable")
        with tempfile.TemporaryDirectory() as folder:
            backup = make_backup(Path(folder) / "backup")
            linked = backup.parent / "linked-database.sql"
            os.link(backup / "database.sql", linked)
            try:
                with self.assertRaisesRegex(BackupError, "single-link"):
                    verify_backup(backup)
            finally:
                linked.unlink(missing_ok=True)

    def test_rejects_manifest_missing_expected_component(self):
        with tempfile.TemporaryDirectory() as folder:
            backup = make_backup(Path(folder) / "backup")
            (backup / "SHA256SUMS").write_text("0" * 64 + "  database.sql\n")
            with self.assertRaisesRegex(BackupError, "both required"):
                verify_backup(backup)

    def test_rejects_symlinked_backup_component(self):
        if not hasattr(os, "symlink"):
            self.skipTest("symlinks unavailable")
        with tempfile.TemporaryDirectory() as folder:
            backup = make_backup(Path(folder) / "backup")
            original = backup / "database.sql"
            replacement = backup.parent / "linked.sql"
            original.rename(replacement)
            original.symlink_to(replacement)
            with self.assertRaisesRegex(BackupError, "regular file"):
                verify_backup(backup)


    def test_optional_control_api_audit_is_verified_and_staged(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            backup = make_backup(base / "backup")
            audit = backup / "control-api-audit.jsonl"
            audit.write_text('{"event":"api.request","outcome":"allowed"}\n', encoding="utf-8")
            manifest = backup / "SHA256SUMS"
            manifest.write_text("\n".join(
                f"{hashlib.sha256((backup / name).read_bytes()).hexdigest()}  {name}"
                for name in ("database.sql", "nextcloud-files.tar.gz", "control-api-audit.jsonl")
            ) + "\n", encoding="ascii")
            if os.name != "nt":
                audit.chmod(0o600)
                manifest.chmod(0o600)
            target = base / "stage"
            report = stage_restore(backup, target)
            self.assertTrue(report["audit_included"])
            self.assertEqual((target / "control-api-audit.jsonl").read_text(encoding="utf-8"),
                             '{"event":"api.request","outcome":"allowed"}\n')

    def test_rejects_archive_path_traversal(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "unsafe.tar.gz"
            members = [("config", None), ("data", None), ("custom_apps", None), ("themes", None),
                       ("../../outside", b"escape")]
            make_archive(archive, members)
            with self.assertRaisesRegex(BackupError, "invalid path component"):
                inspect_archive(archive)

    def test_rejects_archive_symlinks_and_hardlinks(self):
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as folder:
                archive = Path(folder) / "unsafe.tar.gz"
                with tarfile.open(archive, "w:gz") as tar:
                    for name in ("config", "data", "custom_apps", "themes"):
                        item = tarfile.TarInfo(name + "/")
                        item.type = tarfile.DIRTYPE
                        tar.addfile(item)
                    link = tarfile.TarInfo("data/linked")
                    link.type = kind
                    link.linkname = "../config/config.php"
                    tar.addfile(link)
                if os.name != "nt":
                    archive.chmod(0o600)
                with self.assertRaisesRegex(BackupError, "link or special"):
                    inspect_archive(archive)

    def test_rejects_unapproved_root_and_duplicate_entries(self):
        for members in (
            [("config", None), ("data", None), ("custom_apps", None), ("themes", None), ("etc/passwd", b"x")],
            [("config", None), ("data", None), ("custom_apps", None), ("themes", None),
             ("data/a.txt", b"a"), ("data/a.txt", b"b")],
        ):
            with self.subTest(members=members), tempfile.TemporaryDirectory() as folder:
                archive = Path(folder) / "unsafe.tar.gz"
                make_archive(archive, members)
                with self.assertRaises(BackupError):
                    inspect_archive(archive)

    def test_rejects_nonempty_or_relative_staging_target(self):
        with tempfile.TemporaryDirectory() as folder:
            backup = make_backup(Path(folder) / "backup")
            with self.assertRaisesRegex(BackupError, "absolute"):
                stage_restore(backup, Path("relative-stage"))
            existing = Path(folder) / "existing"
            existing.mkdir()
            with self.assertRaisesRegex(BackupError, "does not already exist"):
                stage_restore(backup, existing)

    def test_failed_extraction_removes_partial_staging_tree(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            backup = make_backup(base / "backup")
            archive = backup / "nextcloud-files.tar.gz"
            make_archive(archive, [
                ("config", None), ("data", None), ("custom_apps", None), ("themes", None),
                ("config/file.txt", b"ok"),
            ])
            manifest = backup / "SHA256SUMS"
            manifest.write_text("\n".join(
                f"{hashlib.sha256((backup / name).read_bytes()).hexdigest()}  {name}"
                for name in ("database.sql", "nextcloud-files.tar.gz")
            ) + "\n")
            if os.name != "nt":
                manifest.chmod(0o600)
            target = base / "partial"
            with patch("cloud.ops.restore_rehearsal._extract_archive",
                       side_effect=RuntimeError("simulated extraction failure")):
                with self.assertRaisesRegex(RuntimeError, "simulated"):
                    stage_restore(backup, target)
            self.assertFalse(target.exists())


    def test_rejects_corrupt_gzip_archive_without_traceback(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "corrupt.tar.gz"
            archive.write_bytes(b"not-a-gzip-stream")
            if os.name != "nt":
                archive.chmod(0o600)
            with self.assertRaisesRegex(BackupError, "damaged"):
                inspect_archive(archive)

    def test_rejects_archive_missing_required_data_roots(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "incomplete.tar.gz"
            make_archive(archive, [("config", None), ("data", None), ("custom_apps", None)])
            with self.assertRaisesRegex(BackupError, "missing"):
                inspect_archive(archive)

    def test_rejects_archive_setuid_permissions(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "unsafe.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                for name in ("config", "data", "custom_apps", "themes"):
                    item = tarfile.TarInfo(name + "/")
                    item.type = tarfile.DIRTYPE
                    tar.addfile(item)
                item = tarfile.TarInfo("data/privileged")
                item.mode = 0o4755
                item.size = 1
                tar.addfile(item, io.BytesIO(b"x"))
            if os.name != "nt":
                archive.chmod(0o600)
            with self.assertRaisesRegex(BackupError, "setuid"):
                inspect_archive(archive)

    def test_rejects_unmanifested_backup_files(self):
        for extra_name in ("unexpected.txt", "control-api-audit.jsonl"):
            with self.subTest(extra_name=extra_name), tempfile.TemporaryDirectory() as folder:
                backup = make_backup(Path(folder) / "backup")
                extra = backup / extra_name
                extra.write_text("unmanifested", encoding="utf-8")
                if os.name != "nt":
                    extra.chmod(0o600)
                with self.assertRaisesRegex(BackupError, "unmanifested"):
                    verify_backup(backup)

    def test_empty_optional_audit_file_is_valid(self):
        with tempfile.TemporaryDirectory() as folder:
            backup = make_backup(Path(folder) / "backup")
            audit = backup / "control-api-audit.jsonl"
            audit.write_bytes(b"")
            if os.name != "nt":
                audit.chmod(0o600)
            manifest = backup / "SHA256SUMS"
            manifest.write_text("\n".join(
                f"{hashlib.sha256((backup / name).read_bytes()).hexdigest()}  {name}"
                for name in ("database.sql", "nextcloud-files.tar.gz", "control-api-audit.jsonl")
            ) + "\n", encoding="ascii")
            if os.name != "nt":
                manifest.chmod(0o600)
            verified = verify_backup(backup)
            self.assertEqual(verified["audit"], audit)


if __name__ == "__main__":
    unittest.main()
