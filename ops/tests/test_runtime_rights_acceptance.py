import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runtime_rights_acceptance import audit_runtime_rights_configuration


class RuntimeRightsAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.env_file = self.root / "rf983.env"
        self.unit_file = self.root / "rf983-playout.service"
        self.database = self.root / "automation.sqlite3"
        self.registry = self.root / "rights.json"
        self.media_root = self.root / "media"
        self.media_root.mkdir()
        self.evidence_root = self.root / "rights-evidence"
        self.evidence_root.mkdir()
        if os.name == "posix":
            self.evidence_root.chmod(0o700)
        with sqlite3.connect(self.database) as db:
            db.executescript("""
                CREATE TABLE tracks(id TEXT, path TEXT, enabled INTEGER);
                CREATE TABLE news(id TEXT, media_path TEXT, enabled INTEGER);
                INSERT INTO tracks VALUES('track-1', 'music/song.mp3', 1);
                INSERT INTO news VALUES('news-1', 'news/bulletin.mp3', 1);
            """)
        self.registry.write_text(json.dumps({
            "schema_version": 1,
            "assets": [self.entry("music/song.mp3"), self.entry("news/bulletin.mp3")],
        }), encoding="utf-8")
        self.env_file.write_text(
            "RF983_PRODUCTION_APPROVED=1\n"
            "RF983_REQUIRE_MEDIA_RIGHTS=1\n"
            "RF983_REQUIRE_CONTENT_GOVERNANCE=1\n"
            "RF983_REQUIRE_MEDIA_PROBE=1\n"
            f"RF983_AUTOMATION_DB={self.database}\n"
            f"RF983_MEDIA_RIGHTS_REGISTRY={self.registry}\n"
            f"RF983_MEDIA_ROOT={self.media_root}\n"
            f"RF983_MEDIA_RIGHTS_EVIDENCE_ROOT={self.evidence_root}\n"
            "RF983_MEDIA_RIGHTS_TERRITORY=IN\n",
            encoding="utf-8",
        )
        self.unit_file.write_text(
            "[Service]\nUser=rf983\nGroup=rf983\n"
            f"EnvironmentFile={self.env_file}\n"
            "ExecStart=/usr/bin/python3 /opt/rf983/Broadcast-Engine/engine/playout.py\n",
            encoding="utf-8",
        )
        if os.name == "posix":
            for path in (self.env_file, self.database, self.registry):
                path.chmod(0o600)
            self.unit_file.chmod(0o644)

    def entry(self, path):
        evidence_file = path.replace("/", "_") + ".pdf"
        evidence_path = self.evidence_root / evidence_file
        evidence_path.write_bytes(b"%PDF-1.7\\nRF983 licence evidence\\n" + path.encode("utf-8"))
        if os.name == "posix":
            evidence_path.chmod(0o600)
        return {
            "path": path, "rights_holder": "Verified rights holder",
            "licence_id": "LIC-001", "evidence_ref": "private/LIC-001.pdf",
            "evidence_file": evidence_file,
            "evidence_sha256": hashlib.sha256(evidence_path.read_bytes()).hexdigest(),
            "status": "active", "valid_from": "2026-01-01",
            "valid_until": "2027-12-31", "permitted_uses": ["broadcast"],
            "territories": ["IN"],
        }

    def governance_report(self, database, *, territory):
        return {
            "ok": True, "checked": 2, "failures": [],
            "checked_assets": [
                {"asset_id": "track-1", "kind": "music", "reason_codes": []},
                {"asset_id": "news-1", "kind": "news", "reason_codes": []},
            ],
            "territory": territory,
        }

    def audit(self, **overrides):
        return audit_runtime_rights_configuration(
            self.env_file, self.unit_file,
            content_governance_audit_fn=overrides.get(
                "content_governance_audit_fn", self.governance_report
            ),
        )

    def test_enabled_runtime_and_all_current_rights_pass(self):
        result = self.audit()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["summary"], {"passed": 17, "failed": 0, "total": 17})
        self.assertEqual(result["rights_summary"]["enabled_assets"], 2)

    def test_tampered_rights_evidence_blocks_runtime_acceptance(self):
        evidence = next(self.evidence_root.iterdir())
        evidence.write_bytes(b"tampered licence evidence")
        if os.name == "posix":
            evidence.chmod(0o600)
        result = self.audit()
        self.assertFalse(result["ok"])
        self.assertFalse(next(
            item for item in result["checks"]
            if item["name"] == "rights_evidence_files_integrity"
        )["ok"])

    def test_missing_rights_evidence_root_blocks_runtime_acceptance(self):
        self.env_file.write_text(
            self.env_file.read_text().replace(
                f"RF983_MEDIA_RIGHTS_EVIDENCE_ROOT={self.evidence_root}\\n", ""
            )
        )
        self.assertFalse(self.audit()["ok"])

    def test_missing_production_approval_blocks_acceptance(self):
        self.env_file.write_text(self.env_file.read_text().replace("RF983_PRODUCTION_APPROVED=1\n", ""))
        self.assertFalse(self.audit()["ok"])

    def test_disabled_runtime_gate_fails(self):
        self.env_file.write_text(self.env_file.read_text().replace("=1\n", "=0\n", 1))
        self.assertFalse(self.audit()["ok"])

    def test_content_governance_flag_is_mandatory(self):
        self.env_file.write_text(
            self.env_file.read_text().replace("RF983_REQUIRE_CONTENT_GOVERNANCE=1\n", "")
        )
        result = self.audit()
        self.assertFalse(result["ok"])
        self.assertFalse(next(
            x for x in result["checks"]
            if x["name"] == "runtime_content_governance_enabled"
        )["ok"])

    def test_media_integrity_probe_flag_is_mandatory(self):
        self.env_file.write_text(
            self.env_file.read_text().replace("RF983_REQUIRE_MEDIA_PROBE=1\n", "")
        )
        result = self.audit()
        self.assertFalse(result["ok"])
        self.assertFalse(next(
            x for x in result["checks"]
            if x["name"] == "runtime_media_probe_enabled"
        )["ok"])

    def test_media_root_must_be_configured_as_an_absolute_safe_directory(self):
        self.env_file.write_text(
            self.env_file.read_text().replace(f"RF983_MEDIA_ROOT={self.media_root}\n", "")
        )
        self.assertFalse(self.audit()["ok"])

    def test_media_root_symlink_is_rejected(self):
        target = self.root / "real-media"
        target.mkdir()
        link = self.root / "media-link"
        link.symlink_to(target, target_is_directory=True)
        self.env_file.write_text(
            self.env_file.read_text().replace(
                f"RF983_MEDIA_ROOT={self.media_root}\n",
                f"RF983_MEDIA_ROOT={link}\n",
            )
        )
        result = self.audit()
        self.assertFalse(result["ok"])
        self.assertFalse(next(
            x for x in result["checks"]
            if x["name"] == "media_root_private_and_accessible"
        )["ok"])

    def test_failed_content_governance_catalogue_blocks_acceptance(self):
        result = self.audit(content_governance_audit_fn=lambda *_args, **_kwargs: {
            "ok": False, "checked": 2,
            "failures": [{"asset_id": "news-1", "reason_codes": ["editorial_approval_missing"]}],
            "checked_assets": [
                {"asset_id": "track-1", "kind": "music", "reason_codes": []},
                {"asset_id": "news-1", "kind": "news", "reason_codes": ["editorial_approval_missing"]},
            ],
        })
        self.assertFalse(result["ok"])
        self.assertFalse(next(
            x for x in result["checks"]
            if x["name"] == "content_governance_catalogue_clearance"
        )["ok"])

    def test_empty_content_governance_catalogue_is_not_a_vacuous_pass(self):
        result = self.audit(content_governance_audit_fn=lambda *_args, **_kwargs: {
            "ok": True, "checked": 0, "failures": [], "checked_assets": [],
        })
        self.assertFalse(result["ok"])

    def test_unit_must_reference_the_same_environment_file(self):
        self.unit_file.write_text("[Service]\nEnvironmentFile=/etc/other.env\n")
        result = self.audit()
        self.assertFalse(result["ok"])
        self.assertFalse(next(x for x in result["checks"] if x["name"] == "playout_unit_environment_file")["ok"])

    def test_extra_environment_file_override_is_rejected(self):
        with self.unit_file.open("a", encoding="utf-8") as stream:
            stream.write("\n[Service]\nEnvironmentFile=/etc/rf983/override.env\n")
        result = self.audit()
        self.assertFalse(result["ok"])
        check = next(x for x in result["checks"] if x["name"] == "playout_unit_environment_file")
        self.assertFalse(check["ok"])

    def test_alternate_execstart_is_rejected(self):
        with self.unit_file.open("a", encoding="utf-8") as stream:
            stream.write("\n[Service]\nExecStart=/bin/sh -c true\n")
        result = self.audit()
        self.assertFalse(result["ok"])
        check = next(x for x in result["checks"] if x["name"] == "playout_unit_exec")
        self.assertFalse(check["ok"])

    def test_unset_environment_cannot_disable_rights_enforcement(self):
        with self.unit_file.open("a", encoding="utf-8") as stream:
            stream.write("\n[Service]\nUnsetEnvironment=RF983_REQUIRE_MEDIA_RIGHTS=1\n")
        result = self.audit()
        self.assertFalse(result["ok"])
        check = next(x for x in result["checks"] if x["name"] == "playout_unit_preserves_rights_environment")
        self.assertFalse(check["ok"])

    def test_unset_environment_cannot_disable_rights_evidence_root(self):
        with self.unit_file.open("a", encoding="utf-8") as stream:
            stream.write("\\n[Service]\\nUnsetEnvironment=RF983_MEDIA_RIGHTS_EVIDENCE_ROOT=/var/lib/rf983/rights-evidence\\n")
        result = self.audit()
        self.assertFalse(result["ok"])
        check = next(
            item for item in result["checks"]
            if item["name"] == "playout_unit_preserves_rights_environment"
        )
        self.assertFalse(check["ok"])

    def test_unset_environment_cannot_disable_content_or_media_gates(self):
        for variable in ("RF983_REQUIRE_CONTENT_GOVERNANCE", "RF983_REQUIRE_MEDIA_PROBE"):
            with self.subTest(variable=variable):
                self.unit_file.write_text(
                    "[Service]\nUser=rf983\nGroup=rf983\n"
                    f"EnvironmentFile={self.env_file}\n"
                    "ExecStart=/usr/bin/python3 /opt/rf983/Broadcast-Engine/engine/playout.py\n"
                    f"UnsetEnvironment={variable}=1\n",
                    encoding="utf-8",
                )
                result = self.audit()
                self.assertFalse(result["ok"])
                check = next(
                    x for x in result["checks"]
                    if x["name"] == "playout_unit_preserves_rights_environment"
                )
                self.assertFalse(check["ok"])

    def test_missing_catalogue_rights_blocks_acceptance(self):
        self.registry.write_text(json.dumps({"schema_version": 1, "assets": []}), encoding="utf-8")
        result = self.audit()
        self.assertFalse(result["ok"])
        self.assertFalse(next(x for x in result["checks"] if x["name"] == "broadcast_rights_clearance")["ok"])

    def test_wrong_territory_blocks_acceptance(self):
        self.env_file.write_text(self.env_file.read_text().replace("TERRITORY=IN", "TERRITORY=US"))
        self.assertFalse(self.audit()["ok"])

    def test_registry_symlink_is_rejected(self):
        target = self.root / "actual-rights.json"
        target.write_text(self.registry.read_text(), encoding="utf-8")
        if os.name == "posix":
            target.chmod(0o600)
        self.registry.unlink()
        self.registry.symlink_to(target)
        self.assertFalse(self.audit()["ok"])

    def test_world_accessible_registry_is_rejected(self):
        if os.name != "posix":
            self.skipTest("POSIX permissions")
        self.registry.chmod(0o644)
        self.assertFalse(self.audit()["ok"])

    def test_service_group_readable_rights_registry_is_accepted(self):
        if os.name != "posix":
            self.skipTest("POSIX permissions")
        self.registry.chmod(0o640)
        self.assertTrue(self.audit()["ok"])

    def test_service_group_readable_environment_file_is_accepted(self):
        if os.name != "posix":
            self.skipTest("POSIX permissions")
        self.env_file.chmod(0o640)
        self.assertTrue(self.audit()["ok"])

    def test_group_writable_registry_is_rejected(self):
        if os.name != "posix":
            self.skipTest("POSIX permissions")
        self.registry.chmod(0o660)
        self.assertFalse(self.audit()["ok"])

    def test_world_readable_registry_is_rejected(self):
        if os.name != "posix":
            self.skipTest("POSIX permissions")
        self.registry.chmod(0o644)
        self.assertFalse(self.audit()["ok"])

    def test_no_enabled_assets_is_not_a_vacuous_pass(self):
        with sqlite3.connect(self.database) as db:
            db.execute("UPDATE tracks SET enabled=0")
            db.execute("UPDATE news SET enabled=0")
        self.registry.write_text(json.dumps({"schema_version": 1, "assets": []}), encoding="utf-8")
        self.assertFalse(self.audit()["ok"])


if __name__ == "__main__":
    unittest.main()
