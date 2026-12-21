import sys
import unittest
import urllib.error
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from public_edge_audit import probe_public_edge

class Response:
    def __init__(self, status=200, headers=None, payload=b"radio-bytes"):
        self.status=status; self.headers=headers or {}; self.payload=payload
    def __enter__(self): return self
    def __exit__(self,*args): return False
    def getcode(self): return self.status
    def read(self,count): return self.payload[:count]
    def close(self): pass

class FakeOpener:
    def __init__(self,responses): self.responses=list(responses); self.urls=[]
    def open(self,request,timeout):
        self.urls.append(request.full_url)
        result=self.responses.pop(0)
        if isinstance(result,Exception): raise result
        return result

def good_headers():
    return {"Strict-Transport-Security":"max-age=31536000",
            "X-Content-Type-Options":"nosniff","X-Frame-Options":"DENY",
            "Referrer-Policy":"strict-origin-when-cross-origin"}

class PublicEdgeAuditTests(unittest.TestCase):
    def make_opener(self,headers=None,stream_type="audio/mpeg",stream_payload=b"mp3data",denied_status=404):
        responses=[Response(headers=headers or good_headers()),
                   Response(headers={"Content-Type":stream_type},payload=stream_payload)]
        responses.extend(Response(status=denied_status) for _ in range(4))
        return FakeOpener(responses)

    def test_complete_public_edge_policy_passes(self):
        opener=self.make_opener()
        report=probe_public_edge("https://radio.example.org",opener=opener)
        self.assertTrue(report["ready"],report["checks"])
        self.assertEqual(report["passed"],12)
        self.assertEqual(len(opener.urls),6)

    def test_missing_hsts_fails(self):
        headers=good_headers(); del headers["Strict-Transport-Security"]
        report=probe_public_edge("https://radio.example.org",opener=self.make_opener(headers=headers))
        self.assertFalse(report["ready"])
        self.assertIn("strict_transport_security",[x["name"] for x in report["checks"] if not x["ok"]])

    def test_weak_security_headers_fail(self):
        headers={"Strict-Transport-Security":"max-age=0","X-Content-Type-Options":"sniff",
                 "X-Frame-Options":"ALLOWALL","Referrer-Policy":"unsafe-url"}
        report=probe_public_edge("https://radio.example.org",opener=self.make_opener(headers=headers))
        self.assertFalse(report["ready"])

    def test_stream_must_have_audio_compatible_content_type(self):
        report=probe_public_edge("https://radio.example.org",opener=self.make_opener(stream_type="text/html"))
        self.assertFalse(report["ready"])
        self.assertIn("public_stream_content_type",[x["name"] for x in report["checks"] if not x["ok"]])

    def test_empty_stream_fails(self):
        report=probe_public_edge("https://radio.example.org",opener=self.make_opener(stream_payload=b""))
        self.assertFalse(report["ready"])

    def test_private_paths_must_be_denied(self):
        report=probe_public_edge("https://radio.example.org",opener=self.make_opener(denied_status=200))
        self.assertFalse(report["ready"])
        self.assertEqual(sum(not x["ok"] for x in report["checks"]),4)

    def test_request_error_fails_closed_without_exception_disclosure(self):
        opener=FakeOpener([OSError("secret internal path"),OSError("credentials hidden"),
                           OSError("private"),OSError("private"),OSError("private"),OSError("private")])
        report=probe_public_edge("https://radio.example.org",opener=opener)
        self.assertFalse(report["ready"])
        self.assertNotIn("secret internal path",str(report))

    def test_rejects_http_credentials_paths_queries_and_nonstandard_ports(self):
        for url in ("http://radio.example.org","https://user:pass@radio.example.org",
                    "https://radio.example.org/site","https://radio.example.org/?x=1",
                    "https://radio.example.org:8443"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                probe_public_edge(url,opener=self.make_opener())

    def test_bounds_read_size_and_timeout(self):
        with self.assertRaises(ValueError):
            probe_public_edge("https://radio.example.org",read_bytes=1000000,opener=self.make_opener())
        with self.assertRaises(ValueError):
            probe_public_edge("https://radio.example.org",timeout=0,opener=self.make_opener())

    def test_scope_does_not_claim_audio_decoding_or_capacity(self):
        report=probe_public_edge("https://radio.example.org",opener=self.make_opener())
        self.assertIn("does not decode audio",report["scope"])
        self.assertIn("test capacity",report["scope"])

if __name__=="__main__": unittest.main()
