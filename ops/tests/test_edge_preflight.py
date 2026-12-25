import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from edge_preflight import evaluate_edge, _listen_directives, _socket_rows


class EdgePreflightTests(unittest.TestCase):
    def facts(self, **overrides):
        values = {
            "nginx_config": """
server { listen 80; server_name radio.example.org; }
server {
 listen 443 ssl;
 server_name radio.example.org;
 ssl_certificate /etc/ssl/rf983/fullchain.pem;
 ssl_certificate_key /etc/ssl/rf983/privkey.pem;
 location = /operator { return 404; }
 location ^~ /api/v2/ { return 404; }
 location ^~ /admin/ { return 404; }
 location = /status.xsl { return 404; }
 location = /api/live { proxy_pass http://127.0.0.1:8783/api/live; }
 location ^~ /api/public/ { proxy_pass http://127.0.0.1:8783; }
 location = /stream { proxy_pass http://127.0.0.1:8000/rf983.mp3; }
}
""",
            "socket_output": """LISTEN 0 511 0.0.0.0:443 0.0.0.0:*
LISTEN 0 128 127.0.0.1:8000 0.0.0.0:*
LISTEN 0 128 127.0.0.1:8783 0.0.0.0:*
""",
            "certificate_paths": ["/etc/ssl/rf983/fullchain.pem"],
            "key_paths": ["/etc/ssl/rf983/privkey.pem"],
            "certificate_valid": {"/etc/ssl/rf983/fullchain.pem": True},
            "certificate_host_valid": {"radio.example.org": True},
            "key_modes": {"/etc/ssl/rf983/privkey.pem": 0o600},
            "active_services": {"nginx": True, "icecast2": True},
        }
        values.update(overrides)
        return evaluate_edge(**values)

    def test_complete_private_edge_passes(self):
        report = self.facts()
        self.assertTrue(report["ready"], report["checks"])
        self.assertEqual(report["failed"], 0)

    def test_certificate_hostname_mismatch_fails(self):
        report = self.facts(certificate_host_valid={"radio.example.org": False})
        self.assertFalse(report["ready"])
        check = next(x for x in report["checks"] if x["name"] == "tls_certificate_hostname")
        self.assertFalse(check["ok"])

    def test_every_concrete_server_name_must_be_covered(self):
        config = """
server {
 listen 443 ssl;
 server_name radio.example.org www.radio.example.org;
 ssl_certificate /etc/ssl/rf983/fullchain.pem;
 ssl_certificate_key /etc/ssl/rf983/privkey.pem;
 location = /operator { return 404; }
 location ^~ /api/v2/ { return 404; }
 location ^~ /admin/ { return 404; }
 location = /status.xsl { return 404; }
}
"""
        report = self.facts(
            nginx_config=config,
            certificate_host_valid={"radio.example.org": True, "www.radio.example.org": False},
        )
        self.assertFalse(report["ready"])

    def test_missing_tls_listener_fails(self):
        report = self.facts(nginx_config="server { listen 80; server_name radio.example.org; }")
        self.assertFalse(report["ready"])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "nginx_tls_listener")["ok"])

    def test_placeholder_server_name_fails(self):
        report = self.facts(nginx_config="server { listen 443 ssl; server_name radio.example.invalid; }")
        self.assertFalse(report["ready"])

    def test_operator_and_admin_routes_must_be_hidden(self):
        config = """
server {
 listen 443 ssl;
 server_name radio.example.org;
 location = /operator { return 404; }
 location ^~ /api/v2/ { return 404; }
 location ^~ /admin/ { return 404; }
 location = /status.xsl { return 404; }
 proxy_pass http://127.0.0.1:8783/api/live;
}
"""
        report = self.facts(nginx_config=config)
        self.assertTrue(report["ready"], report["checks"])

    def test_remote_proxy_upstream_fails(self):
        report = self.facts(nginx_config="""
server {
 listen 443 ssl;
 server_name radio.example.org;
 proxy_pass https://external.example.net/radio;
}
""")
        self.assertFalse(report["ready"])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "private_proxy_upstreams")["ok"])

    def test_public_icecast_binding_fails(self):
        sockets = """LISTEN 0 511 0.0.0.0:443 0.0.0.0:*
LISTEN 0 128 0.0.0.0:8000 0.0.0.0:*
LISTEN 0 128 127.0.0.1:8783 0.0.0.0:*
"""
        report = self.facts(socket_output=sockets)
        self.assertFalse(report["ready"])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "icecast_private_socket")["ok"])

    def test_public_control_api_binding_fails(self):
        sockets = """LISTEN 0 511 0.0.0.0:443 0.0.0.0:*
LISTEN 0 128 127.0.0.1:8000 0.0.0.0:*
LISTEN 0 128 *:8783 *:*
"""
        report = self.facts(socket_output=sockets)
        self.assertFalse(report["ready"])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "control_api_private_socket")["ok"])

    def test_unsafe_private_key_permissions_fail(self):
        report = self.facts(key_modes={"/etc/ssl/rf983/privkey.pem": 0o644})
        self.assertFalse(report["ready"])

    def test_expired_or_missing_certificate_fails(self):
        report = self.facts(certificate_valid={"/etc/ssl/rf983/fullchain.pem": False})
        self.assertFalse(report["ready"])

    def test_inactive_icecast_fails(self):
        report = self.facts(active_services={"nginx": True, "icecast2": False})
        self.assertFalse(report["ready"])

    def test_ipv6_loopback_is_private(self):
        sockets = """LISTEN 0 511 [::]:443 [::]:*
LISTEN 0 128 [::1]:8000 [::]:*
LISTEN 0 128 127.0.0.1:8783 0.0.0.0:*
"""
        report = self.facts(socket_output=sockets)
        self.assertTrue(report["ready"], report["checks"])

    def test_socket_parser_keeps_all_bindings(self):
        parsed = _socket_rows("""LISTEN 0 128 127.0.0.1:8000 0.0.0.0:*
LISTEN 0 128 0.0.0.0:8000 0.0.0.0:*
""")
        self.assertEqual(parsed[8000], ["127.0.0.1", "0.0.0.0"])

    def test_listener_parser_requires_ssl_flag(self):
        self.assertEqual(_listen_directives("listen 443;\nlisten 8443 ssl;"), [(443, False), (8443, True)])


if __name__ == "__main__":
    unittest.main()
