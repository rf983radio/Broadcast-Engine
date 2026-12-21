import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from icecast_config_audit import audit_icecast_config


SOURCE = "rf983-source-password-0123456789"
ADMIN = "rf983-admin-password-9876543210"
XML = """<?xml version="1.0"?>
<icecast>
  <location>RF983 RADIO</location>
  <hostname>radio.example.org</hostname>
  <limits><clients>100</clients></limits>
  <authentication>
    <source-password>{source}</source-password>
    <relay-password>rf983-relay-password-0123456789</relay-password>
    <admin-user>admin</admin-user>
    <admin-password>{admin}</admin-password>
  </authentication>
  <listen-socket><port>8000</port><bind-address>127.0.0.1</bind-address></listen-socket>
  <mount>
    <mount-name>/rf983.mp3</mount-name>
    <public>1</public>
  </mount>
</icecast>
"""
URL = f"icecast://source:{SOURCE}@127.0.0.1:8000/rf983.mp3"


class IcecastConfigAuditTests(unittest.TestCase):
    def write_config(self, directory, content=XML):
        path = Path(directory) / "icecast.xml"
        path.write_text(content.format(source=SOURCE, admin=ADMIN), encoding="utf-8")
        path.chmod(0o640)
        return path

    def test_valid_private_icecast_configuration_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            report = audit_icecast_config(self.write_config(directory), source_url=URL)
            self.assertTrue(report["ready"], report["checks"])
            self.assertEqual(report["failed"], 0)

    def test_default_weak_source_password_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_config(directory, XML.replace("{source}", "hackme"))
            report = audit_icecast_config(path, source_url=URL)
            self.assertFalse(report["ready"])
            self.assertTrue(any(x["name"] == "source_password_strength" and not x["ok"]
                                for x in report["checks"]))

    def test_source_and_admin_passwords_must_differ(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_config(directory, XML.replace("{admin}", "{source}"))
            report = audit_icecast_config(path, source_url=URL)
            self.assertFalse(report["ready"])

    def test_publisher_password_must_match_config(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_config(directory)
            wrong = URL.replace(SOURCE, "another-password-0123456789")
            report = audit_icecast_config(path, source_url=wrong)
            self.assertFalse(report["ready"])
            self.assertTrue(any(x["name"] == "publisher_password_matches_config" and not x["ok"]
                                for x in report["checks"]))

    def test_wrong_mount_and_port_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_config(directory)
            report = audit_icecast_config(path, source_url=URL,
                                          expected_mount="/other.mp3", expected_port=8001)
            self.assertFalse(report["ready"])

    def test_control_api_port_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_config(directory, XML.replace("<port>8000</port>", "<port>8783</port>"))
            report = audit_icecast_config(path, source_url=URL)
            self.assertFalse(report["ready"])
            self.assertTrue(any(x["name"] == "control_api_port_not_used" and not x["ok"]
                                for x in report["checks"]))

    def test_mount_must_be_explicitly_public(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_config(directory, XML.replace("<public>1</public>", "<public>0</public>"))
            self.assertFalse(audit_icecast_config(path, source_url=URL)["ready"])

    def test_placeholder_hostname_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_config(directory, XML.replace("radio.example.org", "localhost"))
            self.assertFalse(audit_icecast_config(path, source_url=URL)["ready"])

    def test_insecure_config_permissions_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_config(directory)
            path.chmod(0o666)
            report = audit_icecast_config(path, source_url=URL)
            self.assertFalse(report["ready"])

    def test_missing_source_url_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            report = audit_icecast_config(self.write_config(directory))
            self.assertFalse(report["ready"])

    def test_malformed_publisher_url_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            report = audit_icecast_config(self.write_config(directory),
                                          source_url="icecast://source:secret@host:not-a-port/rf983.mp3")
            self.assertFalse(report["ready"])

    def test_config_symlink_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            target = self.write_config(directory)
            link = Path(directory) / "linked.xml"
            link.symlink_to(target)
            report = audit_icecast_config(link, source_url=URL)
            self.assertFalse(report["ready"])

    def test_malformed_xml_fails_without_leaking_file_contents(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "icecast.xml"
            path.write_text("<icecast><authentication>private-secret", encoding="utf-8")
            path.chmod(0o640)
            report = audit_icecast_config(path, source_url=URL)
            self.assertFalse(report["ready"])
            self.assertNotIn("private-secret", str(report))

    def test_secrets_never_appear_in_report(self):
        with tempfile.TemporaryDirectory() as directory:
            report = audit_icecast_config(self.write_config(directory), source_url=URL)
            self.assertNotIn(SOURCE, str(report))
            self.assertNotIn(ADMIN, str(report))


if __name__ == "__main__":
    unittest.main()
