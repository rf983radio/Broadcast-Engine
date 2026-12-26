import json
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
            "RF983_CORS_ORIGIN": "https://www.wikipedia.org",
        }

    def production_environment(self, root):
        env = self.valid_environment(root)
        registry = root / "media-rights.json"
        registry.write_text(json.dumps({"schema_version": 1, "assets": []}), encoding="utf-8")
        registry.chmod(0o640)
        env.update({
            "RF983_PUBLIC_WEB_ORIGINS": "https://radio.rf983.in,https://www.radio.rf983.in",
            "RF983_PUBLIC_WEBSITE_URL": "https://radio.rf983.in/",
            "RF983_PUBLIC_STREAM_URL": "https://radio.rf983.in/stream",
            "RF983_REQUIRE_MEDIA_RIGHTS": "1",
            "RF983_MEDIA_RIGHTS_REGISTRY": str(registry),
            "RF983_MEDIA_RIGHTS_TERRITORY": "IN",
            "RF983_NETWORK_INTERFACE": "eth0",
            "RF983_ICECAST_SOURCE_URL": "icecast://source:private-secret@127.0.0.1:8000/live",
        })
        env.pop("RF983_CORS_ORIGIN", None)
        return env, registry

    def test_complete_production_configuration_passes(self):
        with tempfile.TemporaryDirectory() as temp:
            env, _ = self.production_environment(Path(temp))
            self.assertEqual(validate_environment(env, production=True), [])

    def test_production_rejects_loopback_website_origins(self):
        for origin in ("https://localhost", "https://127.0.0.1", "https://[::1]"):
            with self.subTest(origin=origin), tempfile.TemporaryDirectory() as temp:
                env, _ = self.production_environment(Path(temp))
                env["RF983_PUBLIC_WEBSITE_URL"] = origin
                env["RF983_PUBLIC_WEB_ORIGINS"] = origin
                errors = validate_environment(env, production=True)
                self.assertTrue(any("PUBLIC_WEBSITE_URL" in item for item in errors))
                self.assertTrue(any("PUBLIC_WEB_ORIGINS" in item for item in errors))

    def test_production_rejects_local_http_origins(self):
        with tempfile.TemporaryDirectory() as temp:
            env, _ = self.production_environment(Path(temp))
            env["RF983_PUBLIC_WEB_ORIGINS"] = "http://localhost,https://radio.rf983.in"
            errors = validate_environment(env, production=True)
            self.assertTrue(any("only public HTTPS origins" in item for item in errors))

    def test_production_requires_public_website_and_stream(self):
        with tempfile.TemporaryDirectory() as temp:
            env, _ = self.production_environment(Path(temp))
            env.pop("RF983_PUBLIC_WEBSITE_URL")
            env.pop("RF983_PUBLIC_STREAM_URL")
            errors = validate_environment(env, production=True)
            self.assertTrue(any("PUBLIC_WEBSITE_URL" in item for item in errors))
            self.assertTrue(any("PUBLIC_STREAM_URL" in item for item in errors))

    def test_production_requires_explicit_public_origins_and_website_origin_membership(self):
        with tempfile.TemporaryDirectory() as temp:
            env, _ = self.production_environment(Path(temp))
            env.pop("RF983_PUBLIC_WEB_ORIGINS")
            self.assertTrue(any("PUBLIC_WEB_ORIGINS is required" in item
                                for item in validate_environment(env, production=True)))
            env["RF983_PUBLIC_WEB_ORIGINS"] = "https://www.radio.rf983.in"
            self.assertTrue(any("must include" in item
                                for item in validate_environment(env, production=True)))

    def test_production_requires_india_rights_enforcement_and_protected_registry(self):
        with tempfile.TemporaryDirectory() as temp:
            env, registry = self.production_environment(Path(temp))
            env["RF983_REQUIRE_MEDIA_RIGHTS"] = "0"
            env["RF983_MEDIA_RIGHTS_TERRITORY"] = "US"
            registry.chmod(0o644)
            errors = validate_environment(env, production=True)
            self.assertTrue(any("REQUIRE_MEDIA_RIGHTS" in item for item in errors))
            self.assertTrue(any("TERRITORY" in item for item in errors))
            self.assertTrue(any("world-accessible" in item for item in errors))

    def test_production_rejects_placeholder_interface_and_incomplete_icecast_source(self):
        with tempfile.TemporaryDirectory() as temp:
            env, _ = self.production_environment(Path(temp))
            env["RF983_NETWORK_INTERFACE"] = "REPLACE_WITH_REAL_INTERFACE"
            env["RF983_ICECAST_SOURCE_URL"] = ""
            errors = validate_environment(env, production=True)
            self.assertTrue(any("NETWORK_INTERFACE" in item for item in errors))
            self.assertTrue(any("ICECAST_SOURCE_URL" in item for item in errors))
            self.assertNotIn("private-secret", " ".join(errors))

    def test_production_rejects_public_icecast_source_hosts(self):
        for source in (
            "icecast://source:private-secret@radio.example.com:8000/live",
            "icecast://source:private-secret@8.8.8.8:8000/live",
        ):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as temp:
                env, _ = self.production_environment(Path(temp))
                env["RF983_ICECAST_SOURCE_URL"] = source
                errors = validate_environment(env, production=True)
                self.assertTrue(any("private/local Icecast host" in item for item in errors))
                self.assertNotIn("private-secret", " ".join(errors))

    def test_production_accepts_private_icecast_destinations(self):
        for host in (
            "127.0.0.1", "::1", "10.20.0.8", "172.16.0.8",
            "192.168.1.8", "fd00::20", "fc00::20", "icecast",
            "icecast.rf983.internal", "icecast.local",
        ):
            with self.subTest(host=host), tempfile.TemporaryDirectory() as temp:
                env, _ = self.production_environment(Path(temp))
                authority = f"[{host}]" if ":" in host else host
                env["RF983_ICECAST_SOURCE_URL"] = (
                    f"icecast://source:private-secret@{authority}:8000/live"
                )
                self.assertEqual(validate_environment(env, production=True), [])

    def test_production_rejects_documentation_and_special_use_ip_destinations(self):
        for host in (
            "192.0.2.1", "198.51.100.1", "203.0.113.1",
            "100.64.0.1", "224.0.0.1", "240.0.0.1", "2001:db8::1",
        ):
            with self.subTest(host=host), tempfile.TemporaryDirectory() as temp:
                env, _ = self.production_environment(Path(temp))
                authority = f"[{host}]" if ":" in host else host
                env["RF983_ICECAST_SOURCE_URL"] = (
                    f"icecast://source:private-secret@{authority}:8000/live"
                )
                errors = validate_environment(env, production=True)
                self.assertTrue(any("private/local Icecast host" in item for item in errors))
                self.assertNotIn("private-secret", " ".join(errors))

    def test_production_rejects_cloud_metadata_ip_destinations(self):
        for host in (
            "169.254.169.254", "169.254.170.2", "169.254.169.253",
            "100.100.100.200", "fd00:ec2::254", "fe80::1",
        ):
            with self.subTest(host=host), tempfile.TemporaryDirectory() as temp:
                env, _ = self.production_environment(Path(temp))
                env["RF983_ICECAST_SOURCE_URL"] = (
                    f"icecast://source:private-secret@[{host}]:8000/live"
                    if ":" in host else
                    f"icecast://source:private-secret@{host}:8000/live"
                )
                errors = validate_environment(env, production=True)
                self.assertTrue(any("private/local Icecast host" in item for item in errors))
                self.assertNotIn("private-secret", " ".join(errors))

    def test_production_rejects_cloud_metadata_dns_destinations(self):
        for host in (
            "metadata", "metadata.google.internal", "metadata.azure.internal",
            "instance-data", "instance-data.ec2.internal",
        ):
            with self.subTest(host=host), tempfile.TemporaryDirectory() as temp:
                env, _ = self.production_environment(Path(temp))
                env["RF983_ICECAST_SOURCE_URL"] = (
                    f"icecast://source:private-secret@{host}:8000/live"
                )
                errors = validate_environment(env, production=True)
                self.assertTrue(any("private/local Icecast host" in item for item in errors))
                self.assertNotIn("private-secret", " ".join(errors))

    def test_production_rejects_mismatched_legacy_stream_url(self):
        with tempfile.TemporaryDirectory() as temp:
            env, _ = self.production_environment(Path(temp))
            env["STREAM_URL"] = "https://other.rf983.in/stream"
            self.assertTrue(any("must exactly match" in item
                                for item in validate_environment(env, production=True)))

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
