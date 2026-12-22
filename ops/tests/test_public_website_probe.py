import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from public_website_probe import MAX_BODY_BYTES, _HttpsOnlyRedirect, probe_website
from urllib.request import Request


class Headers(dict):
    pass


class FakeResponse:
    def __init__(self, body=b"<!doctype html><html><title>RF983</title></html>",
                 status=200, content_type="text/html; charset=utf-8",
                 final_url="https://radio.rf983.in/"):
        self.status = status
        self.headers = Headers({"Content-Type": content_type})
        self.body = body
        self.final_url = final_url
        self.closed = False

    def getcode(self):
        return self.status

    def geturl(self):
        return self.final_url

    def read(self, limit):
        return self.body[:limit]

    def close(self):
        self.closed = True


def public_dns(host, port, **kwargs):
    return [(None, None, None, None, ("93.184.216.34", port))]


class PublicWebsiteProbeTests(unittest.TestCase):
    def test_successful_https_html_response_passes(self):
        response = FakeResponse()
        report = probe_website("https://radio.rf983.in/", opener=lambda url, timeout: response,
                               resolver=public_dns)
        self.assertTrue(report["ok"])
        self.assertEqual(report["decision"], "GO")
        self.assertTrue(response.closed)
        self.assertEqual(report["summary"]["failed"], 0)
        self.assertTrue(next(x for x in report["checks"] if x["name"] == "public_dns_addresses")["ok"])

    def test_http_url_is_rejected_before_request(self):
        called = []
        report = probe_website("http://radio.rf983.in/", opener=lambda *a: called.append(a),
                               resolver=public_dns)
        self.assertFalse(report["ok"])
        self.assertEqual(called, [])

    def test_embedded_credentials_are_rejected(self):
        report = probe_website("https://user:secret@radio.rf983.in/", resolver=public_dns)
        self.assertFalse(report["ok"])
        self.assertNotIn("secret", str(report))

    def test_private_ip_host_is_rejected(self):
        self.assertFalse(probe_website("https://192.168.1.20/")[ "ok"])

    def test_placeholder_host_is_rejected(self):
        self.assertFalse(probe_website("https://radio.example/")["ok"])

    def test_private_dns_answer_is_rejected_before_request(self):
        called = []
        resolver = lambda host, port, **kwargs: [(None, None, None, None, ("10.0.0.8", port))]
        report = probe_website("https://radio.rf983.in/", opener=lambda *a: called.append(a),
                               resolver=resolver)
        self.assertFalse(report["ok"])
        self.assertEqual(called, [])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "https_url_configuration")["ok"])

    def test_mixed_public_and_private_dns_answers_are_rejected(self):
        def resolver(host, port, **kwargs):
            return [
                (None, None, None, None, ("93.184.216.34", port)),
                (None, None, None, None, ("127.0.0.1", port)),
            ]
        self.assertFalse(probe_website("https://radio.rf983.in/", resolver=resolver)["ok"])

    def test_unresolvable_hostname_is_rejected_before_request(self):
        called = []
        def resolver(host, port, **kwargs):
            raise OSError("private resolver detail")
        report = probe_website("https://radio.rf983.in/", opener=lambda *a: called.append(a),
                               resolver=resolver)
        self.assertFalse(report["ok"])
        self.assertEqual(called, [])
        self.assertNotIn("private resolver detail", str(report))

    def test_empty_dns_answer_is_rejected(self):
        self.assertFalse(probe_website("https://radio.rf983.in/", resolver=lambda *a, **k: [])["ok"])

    def test_non_success_status_is_no_go(self):
        report = probe_website("https://radio.rf983.in/", opener=lambda *a: FakeResponse(status=503),
                               resolver=public_dns)
        self.assertFalse(report["ok"])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "public_website_http_status")["ok"])

    def test_non_html_content_type_is_no_go(self):
        report = probe_website("https://radio.rf983.in/", opener=lambda *a: FakeResponse(content_type="application/json"),
                               resolver=public_dns)
        self.assertFalse(report["ok"])

    def test_non_html_body_is_no_go(self):
        report = probe_website("https://radio.rf983.in/", opener=lambda *a: FakeResponse(body=b'{"ok":true}'),
                               resolver=public_dns)
        self.assertFalse(report["ok"])

    def test_oversized_body_is_no_go(self):
        body = b"<html>" + (b"x" * MAX_BODY_BYTES) + b"</html>"
        report = probe_website("https://radio.rf983.in/", opener=lambda *a: FakeResponse(body=body),
                               resolver=public_dns)
        self.assertFalse(report["ok"])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "public_website_response_size")["ok"])

    def test_https_redirect_downgrade_is_no_go(self):
        report = probe_website("https://radio.rf983.in/",
            opener=lambda *a: FakeResponse(final_url="http://radio.rf983.in/"), resolver=public_dns)
        self.assertFalse(report["ok"])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "https_redirect_integrity")["ok"])

    def test_cross_origin_https_redirect_is_no_go(self):
        report = probe_website("https://radio.rf983.in/",
            opener=lambda *a: FakeResponse(final_url="https://attacker.example/"), resolver=public_dns)
        self.assertFalse(report["ok"])
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "https_redirect_integrity")["ok"])

    def test_private_ip_redirect_is_rejected_by_redirect_handler(self):
        handler = _HttpsOnlyRedirect("radio.rf983.in")
        request = Request("https://radio.rf983.in/")
        with self.assertRaisesRegex(ValueError, "approved HTTPS origin"):
            handler.redirect_request(request, None, 302, "Found", {}, "https://127.0.0.1/")

    def test_cross_host_redirect_is_rejected_by_redirect_handler(self):
        handler = _HttpsOnlyRedirect("radio.rf983.in")
        request = Request("https://radio.rf983.in/")
        with self.assertRaisesRegex(ValueError, "approved HTTPS origin"):
            handler.redirect_request(request, None, 302, "Found", {}, "https://attacker.example/")

    def test_query_string_and_nonstandard_port_are_rejected(self):
        self.assertFalse(probe_website("https://radio.rf983.in/?token=secret", resolver=public_dns)["ok"])
        self.assertFalse(probe_website("https://radio.rf983.in:8443/", resolver=public_dns)["ok"])

    def test_transport_exception_is_redacted(self):
        report = probe_website("https://radio.rf983.in/",
            opener=lambda *a: (_ for _ in ()).throw(OSError("secret URL and token")),
            resolver=public_dns)
        self.assertFalse(report["ok"])
        self.assertNotIn("secret", str(report))
        self.assertNotIn("radio.rf983.in", str(report))


if __name__ == "__main__":
    unittest.main()
