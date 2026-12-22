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
            "RF983_CORS_ORIGIN": "https://www.wikipedia.org",
        }

    def test_valid_private_configuration_passes(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertEqual(validate_environment(self.valid_environment(Path(temp))), [])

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
            outside = Path(temp) / "app"
            outside.mkdir()
            env["RF983_AUTOMATION_DB"] = str(outside / "db.sqlite3")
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


    def test_public_https_origins_pass(self):
        with tempfile.TemporaryDirectory() as temp:
            env = self.valid_environment(Path(temp))
            env["RF983_PUBLIC_WEB_ORIGINS"] = "https://www.wikipedia.org,https://www.mozilla.org"
            env.pop("RF983_CORS_ORIGIN")
            self.assertEqual(validate_environment(env), [])

    def test_legacy_single_origin_setting_remains_supported(self):
        with tempfile.TemporaryDirectory() as temp:
            env = self.valid_environment(Path(temp))
            self.assertEqual(validate_environment(env), [])


    def test_blank_preferred_origin_falls_back_to_legacy_setting(self):
        with tempfile.TemporaryDirectory() as temp:
            env = self.valid_environment(Path(temp))
            env["RF983_PUBLIC_WEB_ORIGINS"] = "   "
            self.assertEqual(validate_environment(env), [])

    def test_blank_preferred_origin_cannot_bypass_legacy_placeholder_rejection(self):
        with tempfile.TemporaryDirectory() as temp:
            env = self.valid_environment(Path(temp))
            env["RF983_PUBLIC_WEB_ORIGINS"] = ""
            env["RF983_CORS_ORIGIN"] = "https://radio.example.org"
            self.assertTrue(any("PUBLIC_WEB_ORIGINS" in x for x in validate_environment(env)))

    def test_wildcard_origin_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            env = self.valid_environment(Path(temp))
            env["RF983_PUBLIC_WEB_ORIGINS"] = "*"
            self.assertTrue(any("PUBLIC_WEB_ORIGINS" in x for x in validate_environment(env)))

    def test_origin_credentials_and_paths_are_rejected(self):
        for origin in ("https://user:pass@radio.example.org", "https://radio.example.org/operator",
                       "https://radio.example.org/?x=1", "https://radio.example.org/#fragment"):
            with self.subTest(origin=origin), tempfile.TemporaryDirectory() as temp:
                env = self.valid_environment(Path(temp))
                env["RF983_PUBLIC_WEB_ORIGINS"] = origin
                self.assertTrue(any("PUBLIC_WEB_ORIGINS" in x for x in validate_environment(env)))

    def test_nonstandard_port_and_non_https_public_origin_are_rejected(self):
        for origin in ("https://radio.example.org:8443", "http://radio.example.org"):
            with self.subTest(origin=origin), tempfile.TemporaryDirectory() as temp:
                env = self.valid_environment(Path(temp))
                env["RF983_PUBLIC_WEB_ORIGINS"] = origin
                self.assertTrue(any("PUBLIC_WEB_ORIGINS" in x for x in validate_environment(env)))

    def test_private_ip_origin_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            env = self.valid_environment(Path(temp))
            env["RF983_PUBLIC_WEB_ORIGINS"] = "https://192.168.1.20"
            self.assertTrue(any("PUBLIC_WEB_ORIGINS" in x for x in validate_environment(env)))

    def test_local_http_origin_is_allowed_for_development(self):
        with tempfile.TemporaryDirectory() as temp:
            env = self.valid_environment(Path(temp))
            env["RF983_PUBLIC_WEB_ORIGINS"] = "http://localhost"
            self.assertEqual(validate_environment(env), [])

    def test_empty_and_duplicate_origin_entries_are_rejected(self):
        for origins in ("https://radio.example.org,,https://www.radio.example.org",
                        "https://radio.example.org,https://radio.example.org/"):
            with self.subTest(origins=origins), tempfile.TemporaryDirectory() as temp:
                env = self.valid_environment(Path(temp))
                env["RF983_PUBLIC_WEB_ORIGINS"] = origins
                self.assertTrue(any("PUBLIC_WEB_ORIGINS" in x for x in validate_environment(env)))

    def test_reserved_internal_domain_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            env = self.valid_environment(Path(temp))
            env["RF983_PUBLIC_WEB_ORIGINS"] = "https://radio.internal"
            self.assertTrue(any("PUBLIC_WEB_ORIGINS" in x for x in validate_environment(env)))

    def test_default_port_duplicate_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            env = self.valid_environment(Path(temp))
            env["RF983_PUBLIC_WEB_ORIGINS"] = "https://radio.example.org,https://radio.example.org:443"
            self.assertTrue(any("PUBLIC_WEB_ORIGINS" in x for x in validate_environment(env)))


    def test_reserved_example_domains_are_rejected_as_public_origins(self):
        for origin in ("https://radio.example.org", "https://example.com",
                       "https://station.invalid", "https://radio.internal"):
            with self.subTest(origin=origin), tempfile.TemporaryDirectory() as temp:
                env = self.valid_environment(Path(temp))
                env["RF983_PUBLIC_WEB_ORIGINS"] = origin
                env.pop("RF983_CORS_ORIGIN", None)
                self.assertTrue(any("PUBLIC_WEB_ORIGINS" in x for x in validate_environment(env)))

    def test_valid_public_stream_url_passes(self):
        with tempfile.TemporaryDirectory() as temp:
            env = self.valid_environment(Path(temp))
            env["RF983_PUBLIC_STREAM_URL"] = "https://www.wikipedia.org/stream"
            self.assertEqual(validate_environment(env), [])

    def test_placeholder_or_unsafe_public_stream_url_is_rejected(self):
        invalid_urls = (
            "https://radio.example.org/stream",
            "https://example.com/stream",
            "http://www.wikipedia.org/stream",
            "https://www.wikipedia.org/",
            "https://www.wikipedia.org/stream?token=secret",
            "https://user:pass@www.wikipedia.org/stream",
            "https://192.168.1.10/stream",
            "https://www.wikipedia.org:8443/stream",
        )
        for url in invalid_urls:
            with self.subTest(url=url), tempfile.TemporaryDirectory() as temp:
                env = self.valid_environment(Path(temp))
                env["RF983_PUBLIC_STREAM_URL"] = url
                errors = validate_environment(env)
                self.assertTrue(any("RF983_PUBLIC_STREAM_URL" in item for item in errors))

    def test_unset_public_stream_url_remains_allowed_for_non_stream_services(self):
        with tempfile.TemporaryDirectory() as temp:
            env = self.valid_environment(Path(temp))
            env.pop("RF983_PUBLIC_STREAM_URL", None)
            self.assertEqual(validate_environment(env), [])


if __name__ == "__main__":
    unittest.main()
