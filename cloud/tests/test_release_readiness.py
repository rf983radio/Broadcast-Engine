import hashlib
import json
import os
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

    def _make_backup(self, root: Path, name: str = "database.sql", data: bytes = b"sample") -> None:
        (root / name).write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        (root / "SHA256SUMS").write_text(f"{digest}  {name}\n", encoding="utf-8")

    def test_backup_requires_manifest(self):
        with TemporaryDirectory() as folder:
            passed, message = check_backup(Path(folder))
        self.assertFalse(passed)
        self.assertIn("missing", message)

    def test_backup_rejects_tampered_file(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            self._make_backup(root)
            (root / "database.sql").write_text("tampered", encoding="utf-8")
            passed, message = check_backup(root)
        self.assertFalse(passed)
        self.assertIn("checksum", message)

    def test_backup_rejects_path_traversal(self):
        with TemporaryDirectory() as folder, TemporaryDirectory() as outside:
            root = Path(folder)
            outside_file = Path(outside) / "secret"
            outside_file.write_text("not a backup", encoding="utf-8")
            digest = hashlib.sha256(b"not a backup").hexdigest()
            (root / "SHA256SUMS").write_text(f"{digest}  ../secret\n", encoding="utf-8")
            passed, message = check_backup(root)
        self.assertFalse(passed)
        self.assertIn("unsafe path", message)

    def test_backup_rejects_symlink(self):
        if not hasattr(os, "symlink"):
            self.skipTest("symlinks are unavailable")
        with TemporaryDirectory() as folder:
            root = Path(folder)
            outside = root.parent / (root.name + "-outside")
            outside.write_text("external", encoding="utf-8")
            try:
                (root / "linked.sql").symlink_to(outside)
                digest = hashlib.sha256(b"external").hexdigest()
                (root / "SHA256SUMS").write_text(f"{digest}  linked.sql\n", encoding="utf-8")
                passed, message = check_backup(root)
                self.assertFalse(passed)
                self.assertIn("symbolic link", message)
            finally:
                outside.unlink(missing_ok=True)

    def test_backup_rejects_archive_symlink_even_when_checksums_match(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "database.sql").write_bytes(b"sql")
            archive = root / "nextcloud-files.tar.gz"
            import io
            import tarfile
            with tarfile.open(archive, "w:gz") as tar:
                for name in ("config", "data", "custom_apps", "themes"):
                    info = tarfile.TarInfo(name + "/")
                    info.type = tarfile.DIRTYPE
                    tar.addfile(info)
                link = tarfile.TarInfo("data/link")
                link.type = tarfile.SYMTYPE
                link.linkname = "../../outside"
                tar.addfile(link)
            (root / "SHA256SUMS").write_text("\\n".join(
                f"{hashlib.sha256((root / name).read_bytes()).hexdigest()}  {name}"
                for name in ("database.sql", "nextcloud-files.tar.gz")
            ) + "\\n", encoding="utf-8")
            for path in root.iterdir():
                path.chmod(0o600)
            root.chmod(0o700)
            passed, message = check_backup(root)
        self.assertFalse(passed)
        self.assertIn("archive safety", message)

    def test_backup_rejects_empty_manifest(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "SHA256SUMS").write_text("", encoding="utf-8")
            passed, message = check_backup(root)
        self.assertFalse(passed)
        self.assertIn("no files", message)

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
