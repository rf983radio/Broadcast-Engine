import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from website_deployment_audit import audit_site
from website_release_manifest import write_manifest


class WebsiteDeploymentAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "media").mkdir()
        (self.root / "media" / "texture.svg").write_text("<svg/>", encoding="utf-8")
        (self.root / "index.html").write_text(
            '<!doctype html><html><head><link rel="stylesheet" href="styles.css">'
            '<link rel="manifest" href="manifest.webmanifest">'
            '<script src="config.js"></script><script src="app.js"></script>'
            '</head><body><img src="media/texture.svg"></body></html>',
            encoding="utf-8",
        )
        (self.root / "styles.css").write_text(
            'body { background-image: url("media/texture.svg"); }',
            encoding="utf-8",
        )
        (self.root / "manifest.webmanifest").write_text("{}", encoding="utf-8")
        (self.root / "app.js").write_text("void 0;", encoding="utf-8")
        self.write_config()
        write_manifest(self.root, "a" * 40)

    def tearDown(self):
        self.temp.cleanup()

    def write_config(self, stream="https://radio.rf983.in/stream",
                     api="https://radio.rf983.in"):
        (self.root / "config.js").write_text(
            "window.RF983_CONFIG = Object.freeze({\n"
            f' streamUrl: "{stream}",\n apiBaseUrl: "{api}",\n'
            " statusPollMs: 15000, contentPollMs: 300000\n});\n",
            encoding="utf-8",
        )

    def test_complete_local_site_and_https_endpoints_pass(self):
        report = audit_site(self.root)
        self.assertTrue(report["ok"])
        self.assertEqual(report["decision"], "GO")
        self.assertEqual(report["summary"]["failed"], 0)

    def test_expected_source_revision_must_match_deployed_release_manifest(self):
        self.assertTrue(audit_site(
            self.root, expected_source_revision="a" * 40
        )["ok"])
        report = audit_site(
            self.root, expected_source_revision="b" * 40
        )
        self.assertFalse(report["ok"])
        self.assertEqual(report["source_revision"], "a" * 40)
        check = next(
            item for item in report["checks"]
            if item["name"] == "website_source_revision_alignment"
        )
        self.assertFalse(check["ok"])

    def test_expected_stream_url_must_match_public_player_config(self):
        self.assertTrue(audit_site(
            self.root, expected_stream_url="https://radio.rf983.in/stream"
        )["ok"])
        report = audit_site(
            self.root, expected_stream_url="https://other.rf983.in/stream"
        )
        self.assertFalse(report["ok"])
        check = next(x for x in report["checks"] if x["name"] == "public_stream_endpoint_alignment")
        self.assertFalse(check["ok"])
        self.assertNotIn("other.rf983.in", json.dumps(report))

    def test_expected_api_base_url_must_match_website_config(self):
        report = audit_site(
            self.root, expected_api_base_url="https://api.rf983.in"
        )
        self.assertFalse(report["ok"])
        check = next(x for x in report["checks"] if x["name"] == "public_api_endpoint_alignment")
        self.assertFalse(check["ok"])
        self.assertNotIn("api.rf983.in", json.dumps(report))

    def test_missing_server_stream_url_blocks_alignment(self):
        report = audit_site(self.root, expected_stream_url="")
        self.assertFalse(report["ok"])
        check = next(x for x in report["checks"] if x["name"] == "public_stream_endpoint_alignment")
        self.assertFalse(check["ok"])

    def test_duplicate_stream_endpoint_setting_is_rejected(self):
        config = (self.root / "config.js").read_text(encoding="utf-8")
        config = config.replace(
            'apiBaseUrl: "https://radio.rf983.in",',
            'streamUrl: "https://attacker.invalid/stream",\n apiBaseUrl: "https://radio.rf983.in",',
        )
        (self.root / "config.js").write_text(config, encoding="utf-8")
        report = audit_site(self.root)
        self.assertFalse(report["ok"])
        endpoint = next(x for x in report["checks"] if x["name"] == "public_endpoint_configuration")
        self.assertFalse(endpoint["ok"])
        self.assertNotIn("attacker.invalid", json.dumps(report))

    def test_unconfigured_endpoint_blocks_launch(self):
        self.write_config(stream="", api="")
        report = audit_site(self.root)
        self.assertFalse(report["ok"])
        endpoint = next(x for x in report["checks"] if x["name"] == "public_endpoint_configuration")
        self.assertFalse(endpoint["ok"])

    def test_http_endpoint_is_rejected(self):
        self.write_config(stream="http://radio.rf983.in/stream")
        self.assertFalse(audit_site(self.root)["ok"])

    def test_embedded_credentials_are_rejected(self):
        self.write_config(stream="https://source:secret@radio.rf983.in/stream")
        self.assertFalse(audit_site(self.root)["ok"])

    def test_placeholder_hostname_is_rejected(self):
        self.write_config(api="https://radio.example/health")
        self.assertFalse(audit_site(self.root)["ok"])

    def test_stream_endpoint_must_use_exact_public_mount(self):
        for path in ("/", "/rf983.mp3", "/stream/extra"):
            with self.subTest(path=path):
                self.write_config(stream="https://radio.rf983.in" + path)
                self.assertFalse(audit_site(self.root)["ok"])

    def test_nonstandard_https_ports_are_rejected(self):
        self.write_config(stream="https://radio.rf983.in:8443/stream")
        self.assertFalse(audit_site(self.root)["ok"])
        self.write_config(api="https://radio.rf983.in:9443")
        self.assertFalse(audit_site(self.root)["ok"])

    def test_malformed_public_dns_hostname_is_rejected(self):
        for host in ("radio_rf983.in", "-radio.rf983.in", "radio..rf983.in", "singlelabel"):
            with self.subTest(host=host):
                self.write_config(stream="https://" + host + "/stream")
                self.assertFalse(audit_site(self.root)["ok"])

    def test_api_base_url_must_not_include_api_path(self):
        self.write_config(api="https://radio.rf983.in/api")
        self.assertFalse(audit_site(self.root)["ok"])

    def test_private_ip_endpoint_is_rejected(self):
        self.write_config(api="https://192.168.1.10")
        self.assertFalse(audit_site(self.root)["ok"])

    def test_external_script_dependency_is_rejected(self):
        index = (self.root / "index.html").read_text(encoding="utf-8")
        index = index.replace("</head>", '<script src="https://cdn.example.net/app.js"></script></head>')
        (self.root / "index.html").write_text(index, encoding="utf-8")
        self.assertFalse(audit_site(self.root)["ok"])

    def test_missing_local_asset_is_rejected(self):
        index = (self.root / "index.html").read_text(encoding="utf-8")
        index = index.replace('src="app.js"', 'src="missing.js"')
        (self.root / "index.html").write_text(index, encoding="utf-8")
        self.assertFalse(audit_site(self.root)["ok"])

    def test_css_external_resource_is_rejected(self):
        (self.root / "styles.css").write_text(
            'body { background: url("https://assets.example.net/bg.png"); }',
            encoding="utf-8",
        )
        self.assertFalse(audit_site(self.root)["ok"])

    def test_missing_manifest_icon_is_rejected(self):
        (self.root / "manifest.webmanifest").write_text(
            json.dumps({"icons": [{"src": "missing-icon.svg"}]}), encoding="utf-8"
        )
        self.assertFalse(audit_site(self.root)["ok"])

    def test_external_responsive_image_source_is_rejected(self):
        index = (self.root / "index.html").read_text(encoding="utf-8")
        index = index.replace(
            '<img src="media/texture.svg">',
            '<img src="media/texture.svg" srcset="https://images.example.net/photo.webp 2x">',
        )
        (self.root / "index.html").write_text(index, encoding="utf-8")
        self.assertFalse(audit_site(self.root)["ok"])

    def test_local_responsive_image_sources_are_followed(self):
        index = (self.root / "index.html").read_text(encoding="utf-8")
        index = index.replace(
            '<img src="media/texture.svg">',
            '<img src="media/texture.svg" srcset="media/texture.svg 1x, media/texture.svg 2x">',
        )
        (self.root / "index.html").write_text(index, encoding="utf-8")
        write_manifest(self.root, "a" * 40)
        self.assertTrue(audit_site(self.root)["ok"])

    def test_nested_css_import_cannot_hide_external_dependency(self):
        (self.root / "styles.css").write_text('@import "nested.css";', encoding="utf-8")
        (self.root / "nested.css").write_text(
            'body { background: url("https://assets.example.net/bg.png"); }',
            encoding="utf-8",
        )
        self.assertFalse(audit_site(self.root)["ok"])

    def test_css_data_uri_is_allowed_without_external_dependency(self):
        (self.root / "styles.css").write_text(
            'body { background: url("data:image/svg+xml,%3Csvg/%3E"); }',
            encoding="utf-8",
        )
        write_manifest(self.root, "a" * 40)
        self.assertTrue(audit_site(self.root)["ok"])

    def test_symlinked_asset_is_rejected(self):
        target = self.root / "outside.js"
        target.write_text("void 0;", encoding="utf-8")
        link = self.root / "linked.js"
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are unavailable")
        index = (self.root / "index.html").read_text(encoding="utf-8")
        index = index.replace('src="app.js"', 'src="linked.js"')
        (self.root / "index.html").write_text(index, encoding="utf-8")
        self.assertFalse(audit_site(self.root)["ok"])

    def test_path_traversal_resource_is_rejected(self):
        index = (self.root / "index.html").read_text(encoding="utf-8")
        index = index.replace('src="app.js"', 'src="../outside.js"')
        (self.root / "index.html").write_text(index, encoding="utf-8")
        self.assertFalse(audit_site(self.root)["ok"])

    def test_html_base_href_is_rejected_to_keep_resource_resolution_rooted(self):
        index = (self.root / "index.html").read_text(encoding="utf-8")
        index = index.replace(
            "</head>",
            '<base href="https://cdn.example.net/"><\/head>',
        )
        (self.root / "index.html").write_text(index, encoding="utf-8")
        report = audit_site(self.root)
        check = next(x for x in report["checks"] if x["name"] == "website_base_url_policy")
        self.assertFalse(check["ok"])

    def test_embedded_and_track_resources_are_included_in_resource_graph(self):
        for markup in (
            '<embed src="https://cdn.example.net/plugin.bin">',
            '<object data="https://cdn.example.net/object.bin"></object>',
            '<video><track src="https://cdn.example.net/captions.vtt"></video>',
            '<input type="image" src="https://cdn.example.net/button.png">',
        ):
            with self.subTest(markup=markup):
                index = (self.root / "index.html").read_text(encoding="utf-8")
                index = index.replace("</body>", markup + "</body>")
                (self.root / "index.html").write_text(index, encoding="utf-8")
                report = audit_site(self.root)
                check = next(x for x in report["checks"] if x["name"] == "website_resource_integrity")
                self.assertFalse(check["ok"])
                # Restore the fixture before checking the next resource type.
                self.setUp()

    def test_public_config_rejects_credential_like_key(self):
        self.write_config()
        (self.root / "config.js").write_text(
            'window.RF983_CONFIG = { streamUrl: "https://radio.rf983.in/stream", '
            'apiBaseUrl: "https://radio.rf983.in", token: "do-not-publish" };',
            encoding="utf-8",
        )
        report = audit_site(self.root)
        check = next(x for x in report["checks"] if x["name"] == "public_config_secret_hygiene")
        self.assertFalse(check["ok"])
        self.assertNotIn("do-not-publish", json.dumps(report))

    def test_missing_required_file_blocks_resource_graph(self):
        (self.root / "styles.css").unlink()
        report = audit_site(self.root)
        self.assertFalse(report["ok"])
        self.assertEqual(report["decision"], "NO_GO")

    def test_report_does_not_echo_configured_urls(self):
        report = audit_site(self.root)
        rendered = json.dumps(report)
        self.assertNotIn("radio.rf983.in", rendered)
        self.assertNotIn("/stream", rendered)


if __name__ == "__main__":
    unittest.main()
