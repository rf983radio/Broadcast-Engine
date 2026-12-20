import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from preflight import run_preflight


class PreflightTests(unittest.TestCase):
    def test_checks_report_token_and_hide_stream_secret(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            env = {
                "RF983_DATA_DIR": str(root / "data"),
                "RF983_MEDIA_ROOT": str(root / "media"),
                "RF983_AUTOMATION_DB": str(root / "data" / "automation.sqlite3"),
                "RF983_OPERATOR_TOKEN": "x" * 40,
                "RF983_HOST": "127.0.0.1",
                "RF983_ICECAST_SOURCE_URL": "icecast://source:secret@example.test:8000/live"
            }
            with patch.dict(os.environ, env, clear=True), patch("preflight.shutil.which", return_value="/usr/bin/fake"):
                report = run_preflight(require_stream=True)
            self.assertTrue(report["ready"])
            rendered = str(report)
            self.assertNotIn("secret", rendered)

    def test_missing_stream_is_warning_unless_required(self):
        with patch.dict(os.environ, {"RF983_OPERATOR_TOKEN": "z" * 40}, clear=True), patch("preflight.shutil.which", return_value="/usr/bin/fake"):
            self.assertFalse(run_preflight(require_stream=True)["ready"])
            self.assertTrue(run_preflight(require_stream=False)["ready"])

    def test_short_token_fails(self):
        with patch.dict(os.environ, {"RF983_OPERATOR_TOKEN": "short"}, clear=True), patch("preflight.shutil.which", return_value="/usr/bin/fake"):
            report = run_preflight()
        self.assertFalse(report["ready"])
        self.assertIn("operator_token", [x["name"] for x in report["checks"] if x["status"] == "fail"])

    def test_existing_database_integrity_is_checked(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db_path = root / "data" / "db.sqlite3"
            db_path.parent.mkdir()
            with sqlite3.connect(db_path) as db:
                db.execute("CREATE TABLE sample(id INTEGER)")
            env = {"RF983_DATA_DIR": str(root / "data"), "RF983_MEDIA_ROOT": str(root / "media"),
                   "RF983_AUTOMATION_DB": str(db_path), "RF983_OPERATOR_TOKEN": "a" * 40}
            with patch.dict(os.environ, env, clear=True), patch("preflight.shutil.which", return_value="/usr/bin/fake"):
                report = run_preflight()
            check = next(x for x in report["checks"] if x["name"] == "automation_database")
            self.assertEqual(check["status"], "pass")


if __name__ == "__main__":
    unittest.main()
