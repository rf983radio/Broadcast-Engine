import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deployment_preflight import validate_environment


class DeploymentPreflightTests(unittest.TestCase):
    def valid_environment(self, root):
        data = root / "data"
        media = data / "media"
        backups = root / "backups"
        media.mkdir(parents=True)
        backups.mkdir()
        return {
            "RF983_HOST": "127.0.0.1",
            "RF983_PORT": "8783",
            "RF983_OPERATOR_TOKEN": "x" * 48,
            "RF983_DATA_DIR": str(data),
            "RF983_STATE_FILE": str(data / "state.json"),
            "RF983_AUTOMATION_DB": str(data / "automation.sqlite3"),
            "RF983_MEDIA_ROOT": str(media),
            "RF983_BACKUP_DIR": str(backups),
            "RF983_CORS_ORIGIN": "https://radio.example",
        }

    def test_valid_private_configuration_passes(self):
        with tempfile.TemporaryDirectory() as temp:
            env = self.valid_environment(Path(temp))
            self.assertEqual(validate_environment(env), [])

    def test_public_bind_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            env = self.valid_environment(Path(temp))
            env["RF983_HOST"] = "0.0.0.0"
            self.assertTrue(any("loopback" in x for x in validate_environment(env)))

    def test_weak_or_placeholder_token_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            env = self.valid_environment(Path(temp))
            env["RF983_OPERATOR_TOKEN"] = "REPLACE_WITH_TOKEN"
            self.assertTrue(any("OPERATOR_TOKEN" in x for x in validate_environment(env)))

    def test_database_outside_persistent_data_directory_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            env = self.valid_environment(Path(temp))
            env["RF983_AUTOMATION_DB"] = str(Path(temp) / "app" / "db.sqlite3")
            (Path(temp) / "app").mkdir()
            self.assertTrue(any("AUTOMATION_DB" in x for x in validate_environment(env)))

    def test_invalid_port_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            env = self.valid_environment(Path(temp))
            env["RF983_PORT"] = "70000"
            self.assertTrue(any("RF983_PORT" in x for x in validate_environment(env)))

    def test_secret_value_is_never_in_errors(self):
        with tempfile.TemporaryDirectory() as temp:
            env = self.valid_environment(Path(temp))
            secret = "sensitive-value-do-not-print"
            env["RF983_OPERATOR_TOKEN"] = secret
            errors = " ".join(validate_environment(env))
            self.assertNotIn(secret, errors)


if __name__ == "__main__":
    unittest.main()
