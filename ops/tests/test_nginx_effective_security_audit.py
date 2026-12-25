import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nginx_effective_security_audit import audit_effective_config


GOOD = r'''
# nginx -T output
server {
    listen 443 ssl;
    server_name radio.rf983.in;
    add_header Content-Security-Policy "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; script-src 'self'; style-src 'self'" always;
    add_header Permissions-Policy "camera=(), microphone=(), geolocation=(), payment=(), usb=()" always;
    add_header Cross-Origin-Opener-Policy same-origin always;
    add_header Cross-Origin-Resource-Policy same-origin always;
    location = /stream { proxy_pass http://127.0.0.1:8000/rf983.mp3; }
    location ^~ /api/public/ { proxy_pass http://127.0.0.1:8783; }
    location = /operator { return 404; }
    location ^~ /api/v2/ { return 404; }
    location ^~ /admin/ { return 404; }
    location = /status.xsl { return 404; }
}
'''


class EffectiveNginxSecurityAuditTests(unittest.TestCase):
    def test_complete_effective_tls_configuration_passes(self):
        report = audit_effective_config(GOOD)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["decision"], "GO")

    def test_missing_csp_fails_closed(self):
        report = audit_effective_config(GOOD.replace(
            '    add_header Content-Security-Policy "default-src \'self\'; base-uri \'self\'; object-src \'none\'; frame-ancestors \'none\'; script-src \'self\'; style-src \'self\'" always;\n', ""
        ))
        self.assertFalse(report["ok"])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "content_security_policy")["ok"])

    def test_http_only_server_is_not_accepted(self):
        report = audit_effective_config(GOOD.replace("listen 443 ssl;", "listen 80;"))
        self.assertFalse(report["ok"])

    def test_missing_private_operator_block_fails(self):
        report = audit_effective_config(GOOD.replace("location = /operator { return 404; }", ""))
        self.assertFalse(report["ok"])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "private_operator_block")["ok"])

    def test_nested_add_header_override_fails(self):
        report = audit_effective_config(GOOD.replace(
            "location = /stream {", "location = /stream { add_header Cache-Control no-cache;"
        ))
        self.assertFalse(report["ok"])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "location_header_inheritance")["ok"])

    def test_nested_add_header_same_line_as_location_is_detected(self):
        source = GOOD.replace(
            "location = /stream { proxy_pass",
            "location = /stream { add_header Cache-Control no-cache; proxy_pass",
        )
        report = audit_effective_config(source)
        self.assertFalse(report["ok"])
        self.assertFalse(next(x for x in report["checks"]
                              if x["name"] == "location_header_inheritance")["ok"])

    def test_regex_location_with_brace_quantifier_is_parsed(self):
        source = GOOD.replace(
            "    location = /stream { proxy_pass",
            "    location ~ ^/users/[0-9]{1,3}$ { add_header Cache-Control no-cache; proxy_pass",
        )
        report = audit_effective_config(source)
        self.assertFalse(report["ok"])
        self.assertFalse(next(x for x in report["checks"]
                              if x["name"] == "location_header_inheritance")["ok"])

    def test_security_requirements_cannot_be_combined_across_tls_servers(self):
        csp_and_stream = r'''
server {
    listen 443 ssl;
    server_name radio.rf983.in;
    add_header Content-Security-Policy "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; script-src 'self'; style-src 'self'" always;
    location = /stream { proxy_pass http://127.0.0.1:8000/rf983.mp3; }
}
'''
        remaining = r'''
server {
    listen 443 ssl;
    server_name other.rf983.in;
    add_header Permissions-Policy "camera=(), microphone=(), geolocation=(), payment=(), usb=()" always;
    add_header Cross-Origin-Opener-Policy same-origin always;
    add_header Cross-Origin-Resource-Policy same-origin always;
    location ^~ /api/public/ { proxy_pass http://127.0.0.1:8783; }
    location = /operator { return 404; }
    location ^~ /api/v2/ { return 404; }
    location ^~ /admin/ { return 404; }
    location = /status.xsl { return 404; }
}
'''
        report = audit_effective_config(csp_and_stream + remaining)
        self.assertFalse(report["ok"])
        self.assertFalse(next(x for x in report["checks"]
                              if x["name"] == "content_security_policy")["ok"])
        self.assertFalse(next(x for x in report["checks"]
                              if x["name"] == "private_operator_block")["ok"])

    def test_unbalanced_config_fails_closed(self):
        report = audit_effective_config(GOOD + "server {")
        self.assertFalse(report["ok"])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "configuration_syntax")["ok"])

    def test_quoted_braces_and_comment_braces_do_not_break_block_parsing(self):
        source = GOOD.replace("server_name radio.rf983.in;", 'server_name "radio{test}.rf983.in"; # } ignored')
        report = audit_effective_config(source)
        self.assertTrue(report["ok"], report)


if __name__ == "__main__":
    unittest.main()
