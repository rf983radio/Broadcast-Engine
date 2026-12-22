import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from cloud.ops.release_readiness import (
    check_backup, check_http, check_tls, parse_compose_services,
)


class ReleaseReadinessTests(unittest.TestCase):
    def test_compose_json_lines_parse_all_services(self):
        raw = "\n".join(json.dumps({"Service": name, "State": "running"})
                         for name in ("database", "redis", "nextcloud", "cron"))
        states = parse_compose_services(raw)
        self.assertEqual(set(states), {"database", "redis", "nextcloud", "cron"})
        self.assertTrue(all(value == "running" for value in states.values()))

    def test_compose_parser_ignores_empty_lines(self):
        self.assertEqual(parse_compose_services("\n"), {})

    def test_backup_requires_manifest(self):
        with TemporaryDirectory() as folder:
            passed, message = check_backup(Path(folder))
        self.assertFalse(passed)
        self.assertIn("missing", message)

    def test_backup_rejects_tampered_file(self):
        import hashlib
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "database.sql").write_text("original", encoding="utf-8")
            digest = hashlib.sha256(b"original").hexdigest()
            (root / "SHA256SUMS").write_text(f"{digest}  database.sql\n", encoding="utf-8")
            (root / "database.sql").write_text("tampered", encoding="utf-8")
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
