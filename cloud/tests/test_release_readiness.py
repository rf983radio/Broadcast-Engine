import hashlib
import io
import json
import os
import tarfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from urllib.request import Request

from cloud.ops.release_readiness import (
    _NoHttpsDowngradeRedirectHandler, check_backup, check_http, check_restore_evidence, check_tls, inspect_compose, parse_compose_services,
)


class ReleaseReadinessTests(unittest.TestCase):
    def test_inspect_compose_passes_explicit_cloud_env_file(self):
        with TemporaryDirectory() as folder:
            env_file = Path(folder) / ".env"
            env_file.write_text("MYSQL_PASSWORD=local-secret" + chr(10), encoding="utf-8")
            with patch("cloud.ops.release_readiness.subprocess.run", return_value=SimpleNamespace(
                returncode=0,
                stdout=chr(10).join(json.dumps({
                    "Service": name, "State": "running", "Health": "healthy"
                }) for name in ("database", "redis", "nextcloud", "cron")),
            )) as run:
                passed, message = inspect_compose("/usr/bin/docker", env_file)
        self.assertTrue(passed, message)
        command = run.call_args.args[0]
        self.assertEqual(command[2:4], ["--env-file", str(env_file)])
        self.assertIn(str(Path(__file__).resolve().parents[2] / "cloud" / "compose.yaml"), command)
        self.assertNotIn("local-secret", " ".join(command))

    def test_inspect_compose_fails_closed_without_cloud_env_file(self):
        with TemporaryDirectory() as folder:
            missing = Path(folder) / "missing.env"
            with patch("cloud.ops.release_readiness.subprocess.run") as run:
                passed, message = inspect_compose("/usr/bin/docker", missing)
        self.assertFalse(passed)
        self.assertIn("environment file", message)
        run.assert_not_called()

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
        (root / "README.txt").write_text("RF983 CLOUD test backup metadata.\\n", encoding="utf-8")
        (root / "SHA256SUMS").write_text("\n".join(
            f"{hashlib.sha256((root / name).read_bytes()).hexdigest()}  {name}"
            for name in ("database.sql", "nextcloud-files.tar.gz")
        ) + "\n", encoding="ascii")
        if os.name != "nt":
            for item in root.iterdir():
                item.chmod(0o600)
            root.chmod(0o700)


    def _make_restore_evidence(self, folder: Path, backup: Path, updates=None) -> Path:
        report = {
            "schema_version": 1,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "test_instance": "isolated-nextcloud-restore-test",
            "backup_manifest_sha256": hashlib.sha256((backup / "SHA256SUMS").read_bytes()).hexdigest(),
            "checks": {
                "isolated_instance": True, "database_import": True, "nextcloud_start": True,
                "health_check": True, "file_read": True, "file_write": True,
                "user_access": True, "version_match": True, "production_untouched": True,
            },
        }
        if updates:
            report.update(updates)
        path = folder / "restore-evidence.json"
        path.write_text(json.dumps(report), encoding="utf-8")
        if os.name != "nt":
            path.chmod(0o600)
        return path

    def test_restore_evidence_requires_matching_backup_and_all_checks(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            backup = root / "backup"
            backup.mkdir(mode=0o700)
            self._make_backup(backup)
            evidence = self._make_restore_evidence(root, backup)
            passed, message = check_restore_evidence(evidence, backup)
        self.assertTrue(passed, message)
        self.assertIn("matches the verified backup", message)

    def test_restore_evidence_rejects_boolean_schema_version(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            backup = root / "backup"
            backup.mkdir(mode=0o700)
            self._make_backup(backup)
            evidence = self._make_restore_evidence(root, backup, {"schema_version": True})
            passed, _ = check_restore_evidence(evidence, backup)
        self.assertFalse(passed)

    def test_restore_evidence_rejects_stale_timestamp(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            backup = root / "backup"
            backup.mkdir(mode=0o700)
            self._make_backup(backup)
            evidence = self._make_restore_evidence(
                root, backup,
                {"generated_at": (datetime.now(timezone.utc) - timedelta(hours=27)).isoformat()},
            )
            passed, _ = check_restore_evidence(evidence, backup)
        self.assertFalse(passed)

    def test_restore_evidence_rejects_backup_identity_mismatch(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            backup = root / "backup"
            backup.mkdir(mode=0o700)
            self._make_backup(backup)
            evidence = self._make_restore_evidence(root, backup, {"backup_manifest_sha256": "0" * 64})
            passed, _ = check_restore_evidence(evidence, backup)
        self.assertFalse(passed)

    def test_restore_evidence_rejects_failed_or_missing_check(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            backup = root / "backup"
            backup.mkdir(mode=0o700)
            self._make_backup(backup)
            checks = {
                "isolated_instance": True, "database_import": True, "nextcloud_start": True,
                "health_check": True, "file_read": True, "file_write": False,
                "user_access": True, "version_match": True, "production_untouched": True,
            }
            evidence = self._make_restore_evidence(root, backup, {"checks": checks})
            passed, _ = check_restore_evidence(evidence, backup)
        self.assertFalse(passed)

    def test_restore_evidence_rejects_naive_timestamp_and_unknown_fields(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            backup = root / "backup"
            backup.mkdir(mode=0o700)
            self._make_backup(backup)
            evidence = self._make_restore_evidence(
                root, backup, {"generated_at": datetime.now().replace(microsecond=0).isoformat()}
            )
            passed, _ = check_restore_evidence(evidence, backup)
            evidence = self._make_restore_evidence(root, backup, {"unexpected": "value"})
            unknown_passed, _ = check_restore_evidence(evidence, backup)
        self.assertFalse(passed)
        self.assertFalse(unknown_passed)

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
        with patch("cloud.ops.release_readiness.build_opener", side_effect=OSError("secret-host detail")):
            passed, message = check_http("http://127.0.0.1:1/status.php")
        self.assertFalse(passed)
        self.assertNotIn("secret-host", message)

    def test_https_redirect_handler_rejects_downgrade_to_http(self):
        handler = _NoHttpsDowngradeRedirectHandler()
        request = Request("https://radio.example/status")
        redirected = handler.redirect_request(
            request, None, 302, "Found", {}, "http://radio.example/status"
        )
        self.assertIsNone(redirected)

    def test_https_redirect_handler_allows_https_redirect(self):
        handler = _NoHttpsDowngradeRedirectHandler()
        request = Request("https://radio.example/status")
        redirected = handler.redirect_request(
            request, None, 302, "Found", {}, "https://status.example/status"
        )
        self.assertIsNotNone(redirected)
        self.assertEqual(redirected.full_url, "https://status.example/status")

    def test_tls_rejects_untrusted_or_unreachable_endpoint(self):
        with patch("cloud.ops.release_readiness.socket.create_connection", side_effect=OSError()):
            passed, message = check_tls("invalid.example")
        self.assertFalse(passed)
        self.assertIn("failed", message)


if __name__ == "__main__":
    unittest.main()
