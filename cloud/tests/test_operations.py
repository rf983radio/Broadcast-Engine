from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

from cloud.ops.preflight import validate

ROOT = Path(__file__).resolve().parents[2]
CLOUD = ROOT / "cloud"


class CloudOperationsTests(unittest.TestCase):
    def write_env(self, folder: str, contents: str) -> Path:
        path = Path(folder) / ".env"
        path.write_text(contents, encoding="utf-8")
        if os.name != "nt":
            path.chmod(0o600)
        return path

    def test_missing_env_is_blocked(self):
        with tempfile.TemporaryDirectory() as folder:
            errors = validate(Path(folder) / "missing.env", run_compose=False)
        self.assertTrue(any("missing" in item for item in errors))

    def test_placeholder_secrets_are_blocked(self):
        with tempfile.TemporaryDirectory() as folder:
            env = self.write_env(folder, """MYSQL_DATABASE=rf983_cloud
MYSQL_USER=rf983_cloud
MYSQL_PASSWORD=REPLACE_WITH_UNIQUE_RANDOM_DATABASE_PASSWORD
MYSQL_ROOT_PASSWORD=REPLACE_WITH_DIFFERENT_RANDOM_ROOT_PASSWORD
""")
            errors = validate(env, run_compose=False)
        self.assertTrue(any("placeholder" in item for item in errors))

    def test_reused_database_passwords_are_blocked(self):
        with tempfile.TemporaryDirectory() as folder:
            env = self.write_env(folder, """MYSQL_DATABASE=rf983_cloud
MYSQL_USER=rf983_cloud
MYSQL_PASSWORD=one-secret
MYSQL_ROOT_PASSWORD=one-secret
""")
            errors = validate(env, run_compose=False)
        self.assertTrue(any("different" in item for item in errors))

    def test_valid_local_values_pass_without_compose(self):
        with tempfile.TemporaryDirectory() as folder:
            env = self.write_env(folder, """MYSQL_DATABASE=rf983_cloud
MYSQL_USER=rf983_cloud
MYSQL_PASSWORD=unique-user-secret
MYSQL_ROOT_PASSWORD=unique-root-secret
""")
            errors = validate(env, run_compose=False)
        self.assertEqual(errors, [])


    def test_env_file_symlink_is_blocked(self):
        if os.name == "nt":
            self.skipTest("POSIX symlink permissions differ on Windows")
        with tempfile.TemporaryDirectory() as folder:
            target = self.write_env(folder, """MYSQL_DATABASE=rf983_cloud
MYSQL_USER=rf983_cloud
MYSQL_PASSWORD=unique-user-secret
MYSQL_ROOT_PASSWORD=unique-root-secret
""")
            link = Path(folder) / "linked.env"
            link.symlink_to(target)
            errors = validate(link, run_compose=False)
        self.assertTrue(any("regular file" in item for item in errors))

    def test_env_file_hard_link_is_blocked(self):
        if os.name == "nt":
            self.skipTest("POSIX hard-link semantics differ on Windows")
        with tempfile.TemporaryDirectory() as folder:
            env = self.write_env(folder, """MYSQL_DATABASE=rf983_cloud
MYSQL_USER=rf983_cloud
MYSQL_PASSWORD=unique-user-secret
MYSQL_ROOT_PASSWORD=unique-root-secret
""")
            linked = Path(folder) / "linked.env"
            os.link(env, linked)
            errors = validate(env, run_compose=False)
        self.assertTrue(any("hard links" in item for item in errors))

    def test_production_images_require_sha256_digests(self):
        from cloud.ops.preflight import validate_production_images
        document = {"services": {
            "database": {"image": "mariadb:11.4"},
            "redis": {"image": "redis@sha256:" + "a" * 64},
            "nextcloud": {"image": "nextcloud:apache"},
        }}
        errors = validate_production_images(__import__("json").dumps(document))
        self.assertEqual(len(errors), 2)
        self.assertTrue(all("immutable image@sha256" in item for item in errors))

    def test_production_image_validator_rejects_invalid_inventory(self):
        from cloud.ops.preflight import validate_production_images
        for raw in ("not-json", "{}", '{"services":{}}',
                    '{"services":{"db":{"image":"mariadb@sha256:xyz"}}}'):
            with self.subTest(raw=raw):
                self.assertTrue(validate_production_images(raw))

    def test_production_mode_cannot_skip_compose_validation(self):
        with tempfile.TemporaryDirectory() as folder:
            env = self.write_env(folder, """MYSQL_DATABASE=rf983_cloud
MYSQL_USER=rf983_cloud
MYSQL_PASSWORD=unique-user-secret
MYSQL_ROOT_PASSWORD=unique-root-secret
""")
            errors = validate(env, run_compose=False, production=True)
        self.assertTrue(any("requires Docker Compose" in item for item in errors))

    @patch("cloud.ops.preflight.audit_compose_images")
    @patch("cloud.ops.preflight.subprocess.run")
    @patch("cloud.ops.preflight.shutil.which", return_value="/usr/bin/docker")
    def test_preflight_blocks_mutable_container_images(self, _which, compose_run, image_audit):
        compose_run.return_value.returncode = 0
        image_audit.return_value = {"ready": False, "error": "mutable image"}
        with tempfile.TemporaryDirectory() as folder:
            env = self.write_env(folder, """MYSQL_DATABASE=rf983_cloud
MYSQL_USER=rf983_cloud
MYSQL_PASSWORD=unique-user-secret
MYSQL_ROOT_PASSWORD=unique-root-secret
""")
            errors = validate(env, run_compose=True)
        self.assertTrue(any("Immutable container image audit failed" in item for item in errors))
        image_audit.assert_called_once()

    @patch("cloud.ops.preflight.audit_compose_images")
    @patch("cloud.ops.preflight.subprocess.run")
    @patch("cloud.ops.preflight.shutil.which", return_value="/usr/bin/docker")
    def test_preflight_passes_only_after_compose_and_image_audit(self, _which, compose_run, image_audit):
        compose_run.return_value.returncode = 0
        image_audit.return_value = {"ready": True, "error": None}
        with tempfile.TemporaryDirectory() as folder:
            env = self.write_env(folder, """MYSQL_DATABASE=rf983_cloud
MYSQL_USER=rf983_cloud
MYSQL_PASSWORD=unique-user-secret
MYSQL_ROOT_PASSWORD=unique-root-secret
""")
            errors = validate(env, run_compose=True)
        self.assertEqual(errors, [])
        image_audit.assert_called_once()

    def test_backup_script_has_maintenance_and_checksum_guards(self):
        script = (CLOUD / "ops" / "backup.sh").read_text(encoding="utf-8")
        self.assertIn("maintenance:mode --on", script)
        self.assertIn("maintenance:mode --off", script)
        self.assertIn("SHA256SUMS", script)
        self.assertIn("umask 077", script)
        self.assertIn("flock -n 9", script)
        self.assertIn(".partial.", script)
        self.assertIn("mv --", script)
        self.assertIn("realpath -e", script)
        verifier = (CLOUD / "ops" / "verify-backup.sh").read_text(encoding="utf-8")
        self.assertIn("restore_rehearsal.py", verifier)

    def test_compose_includes_private_background_cron_service(self):
        compose = (CLOUD / "compose.yaml").read_text(encoding="utf-8")
        cron = compose.split("  cron:", 1)[1].split("\\nnetworks:", 1)[0]
        self.assertIn("entrypoint: /cron.sh", cron)
        self.assertIn("networks: [private]", cron)
        self.assertNotIn("ports:", cron)

    def test_nextcloud_hardening_helper_requires_https_url(self):
        script = (CLOUD / "ops" / "configure-nextcloud.sh").read_text(encoding="utf-8")
        self.assertIn("https://", script)
        self.assertIn("trusted_domains", script)
        self.assertIn("memcache.locking", script)
        self.assertIn("redis", script)

    def test_no_automatic_in_place_restore_is_documented(self):
        runbook = (CLOUD / "OPERATIONS.md").read_text(encoding="utf-8")
        self.assertIn("no automatic in-place restore", runbook)
        self.assertIn("isolated", runbook)


if __name__ == "__main__":
    unittest.main()
