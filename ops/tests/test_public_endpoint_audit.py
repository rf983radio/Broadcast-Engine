import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from public_endpoint_audit import audit_public_endpoints, _parse_public_https_url


class PublicEndpointAuditTests(unittest.TestCase):
    def test_deployment_guides_document_public_api_contract(self):
        root = Path(__file__).resolve().parents[1]
        self_hosted = (root / "SELF-HOSTED-DEPLOYMENT.md").read_text(encoding="utf-8")
        deployment = (root / "DEPLOYMENT.md").read_text(encoding="utf-8")
        for document in (self_hosted, deployment):
            self.assertIn("RF983_PUBLIC_API_BASE_URL", document)
            self.assertIn("RF983_PUBLIC_WEB_ORIGINS", document)
        self.assertIn("config.js", self_hosted)
        self.assertIn("apiBaseUrl", self_hosted)

    def setUp(self):
        self.env = {
            "RF983_PUBLIC_STREAM_URL": "https://radio.example.org/stream",
            "RF983_PUBLIC_API_BASE_URL": "https://radio.example.org",
            "RF983_PUBLIC_WEB_ORIGINS": "https://radio.example.org,https://www.example.org",
        }

    def audit(self):
        return audit_public_endpoints(self.env)

    def test_valid_public_https_configuration_passes(self):
        report = self.audit()
        self.assertTrue(report["ready"])
        self.assertEqual(report["failed"], 0)

    def test_missing_api_base_url_fails(self):
        self.env["RF983_PUBLIC_API_BASE_URL"] = ""
        self.assertFalse(self.audit()["ready"])

    def test_api_origin_must_be_allowlisted(self):
        self.env["RF983_PUBLIC_API_BASE_URL"] = "https://api.example.org"
        self.assertFalse(self.audit()["ready"])

    def test_missing_stream_url_fails(self):
        self.env["RF983_PUBLIC_STREAM_URL"] = ""
        self.assertFalse(self.audit()["ready"])

    def test_http_stream_url_fails(self):
        self.env["RF983_PUBLIC_STREAM_URL"] = "http://radio.example.org/stream"
        self.assertFalse(self.audit()["ready"])

    def test_wrong_public_mount_fails(self):
        self.env["RF983_PUBLIC_STREAM_URL"] = "https://radio.example.org/rf983.mp3"
        self.assertFalse(self.audit()["ready"])

    def test_placeholder_hostname_fails(self):
        self.env["RF983_PUBLIC_STREAM_URL"] = "https://radio.example.invalid/stream"
        self.assertFalse(self.audit()["ready"])

    def test_reserved_example_domain_fails(self):
        self.env["RF983_PUBLIC_STREAM_URL"] = "https://example.org/stream"
        self.assertFalse(self.audit()["ready"])

    def test_loopback_ip_fails(self):
        self.env["RF983_PUBLIC_STREAM_URL"] = "https://127.0.0.1/stream"
        self.assertFalse(self.audit()["ready"])

    def test_private_ip_fails(self):
        self.env["RF983_PUBLIC_STREAM_URL"] = "https://192.168.1.20/stream"
        self.assertFalse(self.audit()["ready"])

    def test_nonstandard_port_fails(self):
        self.env["RF983_PUBLIC_STREAM_URL"] = "https://radio.example.org:8443/stream"
        self.assertFalse(self.audit()["ready"])

    def test_embedded_credentials_fail(self):
        self.env["RF983_PUBLIC_STREAM_URL"] = "https://user:secret@radio.example.org/stream"
        self.assertFalse(self.audit()["ready"])

    def test_query_and_fragment_fail(self):
        self.env["RF983_PUBLIC_STREAM_URL"] = "https://radio.example.org/stream?token=x"
        self.assertFalse(self.audit()["ready"])
        self.env["RF983_PUBLIC_STREAM_URL"] = "https://radio.example.org/stream#live"
        self.assertFalse(self.audit()["ready"])

    def test_missing_origin_allowlist_fails(self):
        self.env["RF983_PUBLIC_WEB_ORIGINS"] = ""
        self.assertFalse(self.audit()["ready"])

    def test_wildcard_origin_fails(self):
        self.env["RF983_PUBLIC_WEB_ORIGINS"] = "*"
        self.assertFalse(self.audit()["ready"])

    def test_http_origin_fails(self):
        self.env["RF983_PUBLIC_WEB_ORIGINS"] = "http://radio.example.org"
        self.assertFalse(self.audit()["ready"])

    def test_origin_with_path_fails(self):
        self.env["RF983_PUBLIC_WEB_ORIGINS"] = "https://radio.example.org/site"
        self.assertFalse(self.audit()["ready"])

    def test_stream_host_must_be_allowlisted(self):
        self.env["RF983_PUBLIC_WEB_ORIGINS"] = "https://www.example.org"
        self.assertFalse(self.audit()["ready"])

    def test_explicit_multiple_origins_pass(self):
        self.env["RF983_PUBLIC_WEB_ORIGINS"] = (
            "https://radio.example.org, https://www.example.org"
        )
        self.assertTrue(self.audit()["ready"])

    def test_url_parser_rejects_invalid_port(self):
        ok, detail, origin = _parse_public_https_url(
            "https://radio.example.org:99999/stream", expected_path="/stream"
        )
        self.assertFalse(ok)
        self.assertIsNone(origin)
        self.assertIn("port", detail)

    def test_report_scope_does_not_claim_live_validation(self):
        scope = self.audit()["scope"]
        self.assertIn("DNS", scope)
        self.assertIn("audio decoding", scope)
        self.assertIn("ownership", scope)


if __name__ == "__main__":
    unittest.main()
