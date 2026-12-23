import hashlib
import io
import json
import os
import tarfile
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from cloud.ops.release_readiness import (
    check_backup, check_http, check_tls, parse_compose_services,
)


class ReleaseReadinessTests(unittest.TestCase):
    def test_compose_json_lines_parse_all_services(self):
        raw = "\n".join(json.dumps({"Service": name, "State": "running", "Health": "healthy"})
                         for name in ("database", "redis", "nextcloud", "cron"))
        states = parse_compose_services(raw)
        self.assertEqual(set(states), {"database", "redis", "nextcloud", "cron"})
        self.assertTrue(all(value["state"] == "running" for value in states.values()))

    def test_compose_parser_retains_unhealthy_state(self):
        states = parse_compose_services(json.dumps({"Service": "database", "State": "running", "Health": "unhealthy"}))
        self.assertEqual(states["database"]["health"], "unhealthy")

    def test_compose_parser_ignores_empty_lines(self):
        self.assertEqual(parse_compose_services("\n"), {})

    def _make_backup(self, root: Path) -> None:
        (root / "database.sql").write_bytes(b"-- MariaDB dump\nCREATE TABLE sample (id INT);\n")
        with tarfile.open(root / "nextcloud-files.tar.gz", "w:gz") as tar:
            for name in ("config", "data", "custom_apps", "themes"):
                info = tarfile.TarInfo(name + "/")
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            data = b"test"
            info = tarfile.TarInfo("data/sample.txt")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        (root / "SHA256SUMS").write_text("\n".join(
            f"{hashlib.sha256((root / name).read_bytes()).hexdigest()}  {name}"
            for name in ("database.sql", "nextcloud-files.tar.gz")
        ) + "\n", encoding="ascii")
        if os.name != "nt":
            for item in root.iterdir():
                item.chmod(0o600)
            root.chmod(0o700)
        if os.name != "nt":
            for item in root.iterdir():
                item.chmod(0o600)
            root.chmod(0o700)

    def test_backup_requires_manifest(self):
        with TemporaryDirectory() as folder:
            passed, message = check_backup(Path(folder))
        self.assertFalse(passed)
        self.assertIn("checksum", message)


    def test_valid_backup_passes_strict_release_gate(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            self._make_backup(root)
            passed, message = check_backup(root)
        self.assertTrue(passed, message)
        self.assertIn("archive safety passed", message)
        self.assertIn("isolated application restore", message)

    def test_backup_rejects_tampered_file(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            self._make_backup(root)
            (root / "database.sql").write_text("tampered", encoding="utf-8")
            passed, message = check_backup(root)
        self.assertFalse(passed)
        self.assertIn("checksum", message)

    def test_backup_rejects_path_traversal_even_with_valid_checksums(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            self._make_backup(root)
            archive = root / "nextcloud-files.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                for name in ("config", "data", "custom_apps", "themes"):
                    info = tarfile.TarInfo(name + "/")
                    info.type = tarfile.DIRTYPE
                    tar.addfile(info)
                payload = b"escape"
                info = tarfile.TarInfo("../../outside")
                info.size = len(payload)
                tar.addfile(info, io.BytesIO(payload))
            (root / "SHA256SUMS").write_text("\n".join(
                f"{hashlib.sha256((root / name).read_bytes()).hexdigest()}  {name}"
                for name in ("database.sql", "nextcloud-files.tar.gz")
            ) + "\n", encoding="ascii")
            if os.name != "nt":
                (root / "SHA256SUMS").chmod(0o600)
            passed, message = check_backup(root)
        self.assertFalse(passed)
        self.assertIn("archive safety", message)

    def test_backup_rejects_symlinked_component(self):
        if not hasattr(os, "symlink"):
            self.skipTest("symlinks are unavailable")
        with TemporaryDirectory() as folder:
            root = Path(folder)
            self._make_backup(root)
            outside = root.parent / (root.name + "-outside")
            outside.write_text("external", encoding="utf-8")
            try:
                (root / "database.sql").unlink()
                (root / "database.sql").symlink_to(outside)
                passed, message = check_backup(root)
                self.assertFalse(passed)
                self.assertIn("checksum", message)
            finally:
                outside.unlink(missing_ok=True)

    def test_backup_rejects_archive_symlink_even_when_checksums_match(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            self._make_backup(root)
            archive = root / "nextcloud-files.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                for name in ("config", "data", "custom_apps", "themes"):
                    info = tarfile.TarInfo(name + "/")
                    info.type = tarfile.DIRTYPE
                    tar.addfile(info)
                link = tarfile.TarInfo("data/link")
                link.type = tarfile.SYMTYPE
                link.linkname = "../../outside"
                tar.addfile(link)
            (root / "SHA256SUMS").write_text("\n".join(
                f"{hashlib.sha256((root / name).read_bytes()).hexdigest()}  {name}"
                for name in ("database.sql", "nextcloud-files.tar.gz")
            ) + "\n", encoding="ascii")
            if os.name != "nt":
                (root / "SHA256SUMS").chmod(0o600)
            passed, message = check_backup(root)
        self.assertFalse(passed)
        self.assertIn("archive safety", message)

    def test_backup_rejects_empty_manifest(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "SHA256SUMS").write_text("", encoding="ascii")
            if os.name != "nt":
                (root / "SHA256SUMS").chmod(0o600)
                root.chmod(0o700)
            passed, message = check_backup(root)
        self.assertFalse(passed)
        self.assertIn("checksum", message)

    def test_http_reports_unreachable_without_leaking_exception(self):
        with patch("cloud.ops.release_readiness.urlopen", side_effect=OSError("secret-host detail")):
            passed, message = check_http("http://127.0.0.1:1/status.php")
        self.assertFalse(passed)
        self.assertNotIn("secret-host", message)

    def test_tls_rejects_untrusted_or_unreachable_endpoint(self):
        with patch("cloud.ops.release_readiness.socket.create_connection", side_effect=OSError()):
            passed, message = check_tls("invalid.example")
        self.assertFalse(passed)
        self.assertIn("failed", message)


if __name__ == "__main__":
    unittest.main()
