import unittest
from pathlib import Path
from unittest.mock import Mock

from cloud.ops.compose_image_pin_audit import audit_compose_images, is_immutable_image_reference


class ComposeImagePinAuditTests(unittest.TestCase):
    def test_compose_requires_digest_variables_for_every_service(self):
        root = Path(__file__).resolve().parents[2]
        compose = (root / "cloud" / "compose.yaml").read_text(encoding="utf-8")
        env = (root / "cloud" / ".env.example").read_text(encoding="utf-8")
        for name in ("MARIADB_IMAGE", "REDIS_IMAGE", "NEXTCLOUD_IMAGE"):
            self.assertIn("${" + name + ":?", compose)
            self.assertIn(name + "=", env)
        self.assertEqual(compose.count("image: ${NEXTCLOUD_IMAGE:?"), 2)
        self.assertNotIn("image: nextcloud:apache", compose)
    def test_accepts_tag_plus_lowercase_sha256_digest(self):
        self.assertTrue(is_immutable_image_reference("mariadb:11.4@sha256:" + "a" * 64))
        self.assertTrue(is_immutable_image_reference("registry.example:5000/team/app:v2@sha256:" + "b" * 64))

    def test_rejects_mutable_tags_and_malformed_digests(self):
        for value in (
            "mariadb:11.4",
            "nextcloud:apache",
            "redis:latest@sha256:" + "a" * 64,
            "redis:7.4@sha256:" + "A" * 64,
            "redis:7.4@sha256:" + "a" * 63,
            "redis@sha256:" + "a" * 64,
            " redis:7.4@sha256:" + "a" * 64,
        ):
            with self.subTest(value=value):
                self.assertFalse(is_immutable_image_reference(value))

    def test_resolves_every_service_image_using_compose(self):
        runner = Mock(return_value=Mock(
            returncode=0,
            stdout="mariadb:11.4@sha256:" + "a" * 64 + "\n"
                   "redis:7.4-alpine@sha256:" + "b" * 64 + "\n"
                   "nextcloud:apache@sha256:" + "c" * 64 + "\n"
                   "nextcloud:apache@sha256:" + "c" * 64 + "\n",
            stderr="",
        ))
        report = audit_compose_images("cloud/.env", "cloud/compose.yaml", run=runner)
        self.assertTrue(report["ready"])
        self.assertEqual(report["image_count"], 4)
        self.assertEqual(len(report["images"]), 4)
        command = runner.call_args.args[0]
        self.assertEqual(command[-2:], ["config", "--images"])
        self.assertIn("--env-file", command)

    def test_blocks_incomplete_or_drifted_service_image_inventory(self):
        runner = Mock(return_value=Mock(
            returncode=0,
            stdout="mariadb:11.4@sha256:" + "a" * 64 + "\\nredis:7.4-alpine@sha256:" + "b" * 64 + "\\n",
            stderr="",
        ))
        report = audit_compose_images("cloud/.env", "cloud/compose.yaml", run=runner)
        self.assertFalse(report["ready"])
        self.assertIn("expected four service images", report["error"])

    def test_blocks_any_mutable_service_image_without_echoing_stderr(self):
        runner = Mock(return_value=Mock(
            returncode=0,
            stdout="mariadb:11.4\nredis:7.4-alpine@sha256:" + "b" * 64 + "\n"
                   "nextcloud:apache@sha256:" + "c" * 64 + "\n"
                   "nextcloud:apache@sha256:" + "c" * 64 + "\n",
            stderr="MYSQL_PASSWORD=do-not-print-this",
        ))
        report = audit_compose_images("cloud/.env", "cloud/compose.yaml", run=runner)
        self.assertFalse(report["ready"])
        self.assertEqual(report["invalid_image_count"], 1)
        self.assertEqual(report["images"], [])
        self.assertNotIn("do-not-print-this", str(report))

    def test_compose_resolution_failure_is_blocked_without_leaking_stderr(self):
        runner = Mock(return_value=Mock(
            returncode=1, stdout="", stderr="SECRET=never-disclose"
        ))
        report = audit_compose_images("cloud/.env", "cloud/compose.yaml", run=runner)
        self.assertFalse(report["ready"])
        self.assertNotIn("SECRET", str(report))


if __name__ == "__main__":
    unittest.main()
