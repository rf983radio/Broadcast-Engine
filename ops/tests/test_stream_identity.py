import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stream_identity import endpoint_fingerprint


class StreamIdentityTests(unittest.TestCase):
    def test_fingerprint_is_stable_and_normalizes_host_and_default_port(self):
        first = endpoint_fingerprint("https://Radio.Example:443/live")
        second = endpoint_fingerprint("https://radio.example/live")
        self.assertEqual(first, second)
        self.assertEqual(len(first), 64)
        self.assertRegex(first, r"^[0-9a-f]{64}$")

    def test_ipv6_literal_is_canonicalized(self):
        value = endpoint_fingerprint("https://[2606:4700:4700::1111]/live")
        self.assertEqual(value, endpoint_fingerprint("https://[2606:4700:4700:0:0:0:0:1111]/live"))

    def test_path_is_part_of_endpoint_identity(self):
        self.assertNotEqual(
            endpoint_fingerprint("https://radio.example/live"),
            endpoint_fingerprint("https://radio.example/backup"),
        )

    def test_fingerprint_does_not_expose_endpoint_url(self):
        url = "https://radio.example/private-station-path"
        fingerprint = endpoint_fingerprint(url)
        self.assertNotIn("radio.example", fingerprint)
        self.assertNotIn("private-station-path", fingerprint)

    def test_unsafe_or_ambiguous_urls_are_rejected(self):
        for url in (
            "http://radio.example/live",
            "https://user:secret@radio.example/live",
            "https://radio.example/live?token=secret",
            "https://radio.example/live#fragment",
            "https://radio.example:8443/live",
            "file:///tmp/live",
            "https:///live",
            " https://radio.example/live",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                endpoint_fingerprint(url)


if __name__ == "__main__":
    unittest.main()
