import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CONFIG = (ROOT / "nginx-rf983.conf.example").read_text(encoding="utf-8")


class NginxSecurityHeaderTests(unittest.TestCase):
    def test_strict_same_origin_content_security_policy_is_present(self):
        match = re.search(r'add_header Content-Security-Policy "([^"]+)" always;', CONFIG)
        self.assertIsNotNone(match, "public TLS server must emit a Content-Security-Policy")
        directives = {}
        for item in match.group(1).split(";"):
            item = item.strip()
            if not item:
                continue
            parts = item.split()
            self.assertNotIn(parts[0], directives, "CSP directives must not be duplicated")
            directives[parts[0]] = parts[1:]
        expected = {
            "default-src": ["'self'"],
            "base-uri": ["'self'"],
            "object-src": ["'none'"],
            "frame-ancestors": ["'none'"],
            "form-action": ["'self'"],
            "script-src": ["'self'"],
            "style-src": ["'self'"],
            "img-src": ["'self'", "data:"],
            "font-src": ["'self'"],
            "media-src": ["'self'"],
            "connect-src": ["'self'"],
            "worker-src": ["'self'"],
            "manifest-src": ["'self'"],
        }
        for directive, values in expected.items():
            self.assertEqual(directives.get(directive), values, directive)
        self.assertIn("upgrade-insecure-requests", directives)
        rendered = match.group(1).lower()
        self.assertNotIn("unsafe-inline", rendered)
        self.assertNotIn("unsafe-eval", rendered)
        self.assertNotIn("*", rendered)

    def test_browser_capability_and_cross_origin_headers_are_restrictive(self):
        required = (
            'add_header Permissions-Policy "camera=(), microphone=(), geolocation=(), payment=(), usb=()" always;',
            "add_header Cross-Origin-Opener-Policy same-origin always;",
            "add_header Cross-Origin-Resource-Policy same-origin always;",
            "add_header X-Permitted-Cross-Domain-Policies none always;",
        )
        for directive in required:
            self.assertIn(directive, CONFIG)

    def test_public_routes_and_private_operator_routes_remain_separated(self):
        self.assertIn("location = /stream", CONFIG)
        self.assertIn("location = /api/live", CONFIG)
        self.assertIn("location ^~ /api/public/", CONFIG)
        self.assertIn("location = /operator { return 404; }", CONFIG)
        self.assertIn("location ^~ /api/v2/ { return 404; }", CONFIG)
        self.assertIn("location ^~ /admin/ { return 404; }", CONFIG)
        self.assertIn("location = /status.xsl { return 404; }", CONFIG)


if __name__ == "__main__":
    unittest.main()
