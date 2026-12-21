import socket
import ssl
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from public_tls_audit import audit_public_tls


NOW = datetime(2026, 12, 21, tzinfo=timezone.utc)


class FakeSocket:
    def __init__(self, certificate=None, protocol="TLSv1.3", error=None):
        self.certificate = certificate or {"notAfter": "Jan 20 00:00:00 2027 GMT"}
        self.protocol = protocol
        self.error = error

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def wrap_socket(self, raw, server_hostname):
        self.server_hostname = server_hostname
        if self.error:
            raise self.error
        return self

    def getpeercert(self):
        return self.certificate

    def version(self):
        return self.protocol

    def cipher(self):
        return ("TLS_AES_256_GCM_SHA384", "TLSv1.3", 256)


class FakeContext:
    def __init__(self, peer):
        self.peer = peer
        self.minimum_version = None
        self.check_hostname = None
        self.verify_mode = None

    def wrap_socket(self, raw, server_hostname):
        return self.peer.wrap_socket(raw, server_hostname)


def resolver(host, port, type):
    return [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.10", port)),
        (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::10", port, 0, 0)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.10", port)),
    ]


def run(peer=None, resolve=resolver, **kwargs):
    peer = peer or FakeSocket()
    contexts = []

    def context_factory():
        context = FakeContext(peer)
        contexts.append(context)
        return context

    report = audit_public_tls(
        "Radio.Example.org.", resolver=resolve,
        connector=lambda address, timeout: peer,
        context_factory=context_factory, now=NOW, **kwargs
    )
    return report, contexts


class PublicTlsAuditTests(unittest.TestCase):
    def test_valid_dns_and_tls_certificate_pass(self):
        report, contexts = run()
        self.assertTrue(report["ready"], report["checks"])
        self.assertEqual(report["resolved_addresses"], ["192.0.2.10", "2001:db8::10"])
        self.assertEqual(report["passed"], 5)
        self.assertTrue(contexts[0].check_hostname)
        self.assertEqual(contexts[0].verify_mode, ssl.CERT_REQUIRED)
        self.assertEqual(contexts[0].minimum_version, ssl.TLSVersion.TLSv1_2)

    def test_hostname_is_passed_to_tls_sni_and_verification(self):
        peer = FakeSocket()
        run(peer=peer)
        self.assertEqual(peer.server_hostname, "radio.example.org")

    def test_certificate_near_expiry_fails_threshold(self):
        peer = FakeSocket({"notAfter": "Dec 30 00:00:00 2026 GMT"})
        report, _ = run(peer=peer, min_validity_days=21)
        self.assertFalse(report["ready"])
        self.assertIn("certificate_expiry", [x["name"] for x in report["checks"] if not x["ok"]])

    def test_expired_certificate_fails(self):
        peer = FakeSocket({"notAfter": "Dec 20 00:00:00 2026 GMT"})
        report, _ = run(peer=peer)
        self.assertFalse(report["ready"])

    def test_certificate_verification_failure_fails_closed(self):
        peer = FakeSocket(error=ssl.SSLCertVerificationError("private certificate detail"))
        report, _ = run(peer=peer)
        self.assertFalse(report["ready"])
        self.assertNotIn("private certificate detail", str(report))

    def test_tls_connection_error_fails_closed(self):
        report, _ = run(peer=FakeSocket(error=OSError("internal host")))
        self.assertFalse(report["ready"])
        self.assertNotIn("internal host", str(report))

    def test_dns_failure_skips_tls_and_fails_closed(self):
        def failed(*args, **kwargs):
            raise socket.gaierror("private resolver detail")
        report, _ = run(resolve=failed)
        self.assertFalse(report["ready"])
        self.assertEqual(report["failed"], 5)
        self.assertNotIn("private resolver detail", str(report))

    def test_dns_without_ip_answers_fails(self):
        report, _ = run(resolve=lambda *args, **kwargs: [])
        self.assertFalse(report["ready"])
        self.assertEqual(report["failed"], 5)

    def test_rejects_url_ip_and_malformed_hostnames(self):
        for value in ("https://radio.example.org", "192.0.2.10", "localhost",
                      "radio.example.org/path", "bad..example.org", "-bad.example.org"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                audit_public_tls(value, resolver=resolver, now=NOW)

    def test_rejects_invalid_numeric_configuration(self):
        for kwargs in ({"port": 0}, {"port": True}, {"timeout": 0},
                       {"timeout": 31}, {"min_validity_days": 0},
                       {"min_validity_days": 366}, {"min_validity_days": True}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                audit_public_tls("radio.example.org", resolver=resolver, now=NOW, **kwargs)

    def test_rejects_naive_clock(self):
        with self.assertRaises(ValueError):
            audit_public_tls("radio.example.org", resolver=resolver,
                             now=datetime(2026, 12, 21))


if __name__ == "__main__":
    unittest.main()
