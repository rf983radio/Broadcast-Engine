import hashlib, json, sqlite3, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from subprocess import CompletedProcess
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "engine"))
from content_governance import ContentGovernanceStore
from playout_preflight import run_preflight

class PlayoutPreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.media = self.root / "media"
        self.media.mkdir()
        (self.media / "song.mp3").write_bytes(b"non-empty test fixture")
        self.db = self.root / "automation.sqlite3"
        with sqlite3.connect(self.db) as db:
            db.executescript("""
                CREATE TABLE tracks(id TEXT PRIMARY KEY, path TEXT NOT NULL, enabled INTEGER NOT NULL);
                CREATE TABLE playlist_tracks(playlist_id TEXT, track_id TEXT, position INTEGER);
            """)
            db.execute("INSERT INTO tracks VALUES('t1','song.mp3',1)")
            db.execute("INSERT INTO playlist_tracks VALUES('p1','t1',0)")
        with sqlite3.connect(self.db) as db:
            db.execute("CREATE TABLE news(id TEXT, media_path TEXT, enabled INTEGER)")
        self.governance = ContentGovernanceStore(self.db, self.media)
        self.governance_asset = self.governance.register_asset("music", "song.mp3", {"language": "en"}, "operator")
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE tracks SET id=? WHERE id='t1'", (self.governance_asset["asset_id"],))
            db.execute("UPDATE playlist_tracks SET track_id=? WHERE track_id='t1'", (self.governance_asset["asset_id"],))
        now = datetime.now(timezone.utc).replace(microsecond=0)
        self.governance.add_rights(
            self.governance_asset["asset_id"], "Rights holder", "evidence/licence.pdf",
            hashlib.sha256(b"licence evidence").hexdigest(),
            ["linear_radio"], ["IN"], (now - timedelta(minutes=2)).isoformat(),
            (now + timedelta(days=30)).isoformat(), "reviewer", status="approved")
        self.registry = self.root / "rights.json"
        self.registry.write_text(json.dumps({"schema_version": 1, "assets": [{
            "path": "song.mp3", "rights_holder": "Rights holder",
            "licence_id": "LIC-TEST", "evidence_ref": "private/LIC-TEST.pdf",
            "status": "active", "valid_from": "2026-01-01",
            "valid_until": "2027-12-31", "permitted_uses": ["broadcast"],
            "territories": ["IN"]
        }]}), encoding="utf-8")
        self.registry.chmod(0o600)
        self.status_dir = self.root / "runtime"
        self.status_dir.mkdir()
        self.env = {
            "RF983_ICECAST_SOURCE_URL":"icecast://source:secret@icecast.rf983.internal:8000/rf983",
            "RF983_PRODUCTION_APPROVED": "1",
            "RF983_DEFAULT_PLAYLIST_ID":"p1",
            "RF983_AUTOMATION_DB":str(self.db),
            "RF983_MEDIA_ROOT":str(self.media),
            "RF983_REQUIRE_MEDIA_RIGHTS": "1",
            "RF983_REQUIRE_CONTENT_GOVERNANCE": "1",
            "RF983_MEDIA_RIGHTS_REGISTRY": str(self.registry),
            "RF983_MEDIA_RIGHTS_TERRITORY": "IN",
            "RF983_PLAYOUT_STATUS_FILE":str(self.status_dir / "playout-status.json"),
        }
    def tearDown(self): self.temp.cleanup()
    def run_check(self, env=None, *, ffmpeg=True, encoder=True):
        def which(_): return "/usr/bin/ffmpeg" if ffmpeg else None
        def runner(*_args, **_kwargs):
            out = " A..... libmp3lame MP3 encoder" if encoder else "no mp3 encoder"
            return CompletedProcess([], 0 if encoder else 1, out, "")
        return run_preflight(self.env if env is None else env, which=which, run=runner)
    def test_complete_configuration_passes(self):
        report = self.run_check()
        self.assertTrue(report["ok"], report)
    def test_public_and_cloud_metadata_source_hosts_fail_closed(self):
        for host in ("example.com", "169.254.169.254", "100.100.100.200",
                     "metadata.google.internal", "instance-data.ec2.internal"):
            with self.subTest(host=host):
                env = dict(self.env)
                env["RF983_ICECAST_SOURCE_URL"] = f"icecast://source:secret@{host}:8000/rf983"
                report = self.run_check(env)
                self.assertFalse(report["ok"])
                self.assertNotIn("secret", str(report))

    def test_ipv6_link_local_and_metadata_source_hosts_fail_closed(self):
        for host in ("[fe80::1]", "[fd00:ec2::254]"):
            with self.subTest(host=host):
                env = dict(self.env)
                env["RF983_ICECAST_SOURCE_URL"] = f"icecast://source:secret@{host}:8000/rf983"
                report = self.run_check(env)
                self.assertFalse(report["ok"])
                self.assertNotIn("secret", str(report))

    def test_bad_source_fails_without_echoing_credentials(self):
        env = dict(self.env); env["RF983_ICECAST_SOURCE_URL"] = "https://example.test/live"
        report = self.run_check(env)
        self.assertFalse(report["ok"]); self.assertNotIn("secret", str(report))
    def test_missing_ffmpeg_or_encoder_fails(self):
        self.assertFalse(self.run_check(ffmpeg=False)["ok"])
        self.assertFalse(self.run_check(encoder=False)["ok"])
    def test_empty_playlist_fails(self):
        with sqlite3.connect(self.db) as db: db.execute("DELETE FROM playlist_tracks")
        self.assertFalse(self.run_check()["ok"])
    def test_missing_media_fails(self):
        (self.media / "song.mp3").unlink()
        self.assertFalse(self.run_check()["ok"])
    def test_traversal_media_fails(self):
        with sqlite3.connect(self.db) as db: db.execute("UPDATE tracks SET path='../outside.mp3'")
        self.assertFalse(self.run_check()["ok"])
    def test_missing_production_approval_fails(self):
        env = dict(self.env); env.pop("RF983_PRODUCTION_APPROVED")
        report = self.run_check(env)
        self.assertFalse(report["ok"])
        check = next(x for x in report["checks"] if x["name"] == "production_approval")
        self.assertFalse(check["ok"])

    def test_disabled_rights_enforcement_fails(self):
        env = dict(self.env); env["RF983_REQUIRE_MEDIA_RIGHTS"] = "0"
        report = self.run_check(env)
        self.assertFalse(report["ok"])
        check = next(x for x in report["checks"] if x["name"] == "media_rights_enforcement_enabled")
        self.assertFalse(check["ok"])

    def test_disabled_content_governance_fails(self):
        env = dict(self.env); env["RF983_REQUIRE_CONTENT_GOVERNANCE"] = "0"
        report = self.run_check(env)
        self.assertFalse(report["ok"])
        check = next(x for x in report["checks"] if x["name"] == "content_governance_enforcement_enabled")
        self.assertFalse(check["ok"])

    def test_pending_content_approval_fails(self):
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE content_rights SET status='pending'")
        report = self.run_check()
        self.assertFalse(report["ok"])
        check = next(x for x in report["checks"] if x["name"] == "content_governance_clearance")
        self.assertFalse(check["ok"])

    def test_content_governance_wrong_territory_fails(self):
        env = dict(self.env); env["RF983_MEDIA_RIGHTS_TERRITORY"] = "US"
        report = self.run_check(env)
        self.assertFalse(report["ok"])
        check = next(x for x in report["checks"] if x["name"] == "content_governance_clearance")
        self.assertFalse(check["ok"])

    def test_missing_content_governance_schema_fails(self):
        with sqlite3.connect(self.db) as db:
            db.execute("DROP TABLE content_rights")
        report = self.run_check()
        self.assertFalse(report["ok"])
        check = next(x for x in report["checks"] if x["name"] == "content_governance_clearance")
        self.assertFalse(check["ok"])

    def test_missing_rights_registry_fails(self):
        env = dict(self.env); env["RF983_MEDIA_RIGHTS_REGISTRY"] = str(self.root / "missing.json")
        self.assertFalse(self.run_check(env)["ok"])

    def test_incomplete_rights_registry_fails(self):
        self.registry.write_text('{"schema_version":1,"assets":[]}', encoding="utf-8")
        self.assertFalse(self.run_check()["ok"])

    def test_missing_status_directory_fails(self):
        env = dict(self.env); env["RF983_PLAYOUT_STATUS_FILE"] = str(self.root / "absent" / "status.json")
        self.assertFalse(self.run_check(env)["ok"])
    def test_missing_media_root_configuration_fails(self):
        env = dict(self.env); env.pop("RF983_MEDIA_ROOT")
        self.assertFalse(self.run_check(env)["ok"])

if __name__ == "__main__": unittest.main()
