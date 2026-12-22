import base64
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

from cloud.webdav import NextcloudWebDAV, WebDAVError


class WebDAVClientTests(unittest.TestCase):
    def client(self):
        return NextcloudWebDAV("https://cloud.example.test", "alice", "app-secret")

    def mock_response(self, build, response):
        build.return_value.open.return_value.__enter__.return_value = response

    def test_rejects_remote_plain_http(self):
        with self.assertRaises(ValueError):
            NextcloudWebDAV("http://cloud.example.test", "alice", "secret")

    def test_rejects_credentials_embedded_in_url(self):
        with self.assertRaises(ValueError):
            NextcloudWebDAV("https://alice:secret@cloud.example.test", "alice", "secret")

    def test_rejects_invalid_ports_and_timeouts(self):
        for url in ("https://cloud.example.test:bad", "https://cloud.example.test:70000"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                NextcloudWebDAV(url, "alice", "secret")
        for timeout in (0, -1, float("inf"), float("nan")):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                NextcloudWebDAV("https://cloud.example.test", "alice", "secret", timeout)

    def test_rejects_parent_traversal_and_noncanonical_segments(self):
        for path in ("../private", "folder/../../private", "/absolute", "folder/",
                     "folder//file", "folder/./file"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.client()._path(path)

    def test_path_segments_are_percent_encoded(self):
        self.assertEqual(self.client()._path("My Folder/report #1.txt"),
                         "My%20Folder/report%20%231.txt")

    def test_rejects_control_characters_in_paths(self):
        for path in ("folder/\\nfile", "folder/\\x7ffile"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.client()._path(path)

    def test_rejects_header_injection_in_content_type(self):
        with self.assertRaises(ValueError):
            self.client().upload("file.txt", b"x", "text/plain\r\nAuthorization: leaked")

    def test_authorization_is_basic_and_not_part_of_url(self):
        client = self.client()
        expected = "Basic " + base64.b64encode(b"alice:app-secret").decode()
        with patch("cloud.webdav.build_opener") as build:
            response = MagicMock(status=201)
            self.mock_response(build, response)
            client.upload("docs/test.bin", b"content")
            request = build.return_value.open.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), expected)
        self.assertNotIn("app-secret", request.full_url)
        handler = build.call_args.args[0]
        self.assertEqual(type(handler).__name__, "_RejectRedirects")

    def test_upload_requires_bytes(self):
        with self.assertRaises(TypeError):
            self.client().upload("file.txt", "not bytes")

    def test_upload_enforces_64_mib_limit(self):
        with self.assertRaisesRegex(ValueError, "64 MiB"):
            self.client().upload("file.bin", b"x" * (64 * 1024 * 1024 + 1))

    def test_download_enforces_size_limit(self):
        with patch("cloud.webdav.build_opener") as build:
            response = MagicMock()
            response.read.return_value = b"12345"
            self.mock_response(build, response)
            with self.assertRaises(WebDAVError):
                self.client().download("file.bin", max_bytes=4)

    def test_http_error_is_sanitised_including_redirects(self):
        error = HTTPError("https://attacker.invalid/steal", 302, "redirect", {}, None)
        with patch("cloud.webdav.build_opener") as build:
            build.return_value.open.side_effect = error
            with self.assertRaises(WebDAVError) as caught:
                self.client().download("secret.txt")
        self.assertNotIn("attacker.invalid", str(caught.exception))
        self.assertNotIn("secret", str(caught.exception))

    def test_directory_listing_parses_dav_multistatus(self):
        xml = b"""<?xml version="1.0"?>
        <d:multistatus xmlns:d="DAV:">
          <d:response><d:href>/remote.php/dav/files/alice/</d:href>
            <d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype>
            <d:getcontentlength>0</d:getcontentlength></d:prop></d:propstat></d:response>
          <d:response><d:href>/remote.php/dav/files/alice/readme.txt</d:href>
            <d:propstat><d:prop><d:resourcetype/><d:getcontentlength>5</d:getcontentlength>
            <d:getcontenttype>text/plain</d:getcontenttype></d:prop></d:propstat></d:response>
        </d:multistatus>"""
        with patch("cloud.webdav.build_opener") as build:
            response = MagicMock(status=207)
            response.read.return_value = xml
            self.mock_response(build, response)
            entries = self.client().list_directory()
        self.assertEqual([entry["type"] for entry in entries], ["directory", "file"])
        self.assertEqual(entries[1]["size"], "5")

    def test_directory_listing_rejects_dtd_and_entities(self):
        payload = b'<!DOCTYPE x [<!ENTITY boom "expanded">]><multistatus xmlns="DAV:"/>'
        with patch("cloud.webdav.build_opener") as build:
            response = MagicMock(status=207)
            response.read.return_value = payload
            self.mock_response(build, response)
            with self.assertRaisesRegex(WebDAVError, "prohibited"):
                self.client().list_directory()

    def test_directory_listing_rejects_non_utf8_xml(self):
        payload = '<?xml version="1.0" encoding="UTF-16"?><x/>'.encode("utf-16")
        with patch("cloud.webdav.build_opener") as build:
            response = MagicMock(status=207)
            response.read.return_value = payload
            self.mock_response(build, response)
            with self.assertRaisesRegex(WebDAVError, "UTF-8"):
                self.client().list_directory()

    def test_directory_listing_rejects_oversized_xml(self):
        with patch("cloud.webdav.build_opener") as build:
            response = MagicMock(status=207)
            response.read.return_value = b"x" * (2 * 1024 * 1024 + 1)
            self.mock_response(build, response)
            with self.assertRaises(WebDAVError):
                self.client().list_directory()


if __name__ == "__main__":
    unittest.main()
