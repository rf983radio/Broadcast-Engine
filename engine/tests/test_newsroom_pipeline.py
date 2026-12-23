import hashlib
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from content_governance import ContentGovernanceStore
from newsroom_pipeline import BulletinError, validate_bulletin_package


class BulletinPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.media = root / "media"
        self.media.mkdir()
        self.audio = self.media / "bulletin.mp3"
        self.audio.write_bytes(b"synthetic-10-minute-audio")
        self.store = ContentGovernanceStore(root / "state.sqlite3", self.media)
        now = datetime.now(timezone.utc).replace(microsecond=0)
        self.now = now
        # Use a deterministic upcoming IST half-hour boundary.
        local = now.astimezone(timezone(timedelta(hours=5, minutes=30)))
        minute = 30 if local.minute < 30 else 0
        self.start = local.replace(minute=minute, second=0, microsecond=0)
        if self.start <= local:
            from datetime import timedelta as td
            self.start += td(minutes=30)
        self.end = self.start + timedelta(minutes=10)
        self.asset = self.store.register_asset("news", "bulletin.mp3", {"language": "ml"}, "operator")
        digest = hashlib.sha256(b"rights").hexdigest()
        self.store.add_rights(self.asset["asset_id"], "Rights holder", "rights/ref", digest,
            ["linear_radio"], ["IN"], (now-timedelta(days=1)).isoformat(),
            (now+timedelta(days=10)).isoformat(), "rights reviewer", status="approved")
        self.source = self.store.register_news_source(
            "Official Publisher", "https://news.example.org", "official_release",
            True, "Documented broadcast permission reference", "source reviewer",
            (now+timedelta(days=10)).isoformat(), "Official Publisher release")
        self.story = self.store.create_news_candidate(
            self.asset["asset_id"], "കേരളത്തിലെ പ്രധാന വാർത്ത",
            "കേരളത്തിൽ ഇന്ന് ഔദ്യോഗിക അറിയിപ്പ് പ്രസിദ്ധീകരിച്ചു.",
            self.source, "https://news.example.org/story-1", now.isoformat(),
            "evidence/story-1", hashlib.sha256(b"story evidence").hexdigest(), now.isoformat())
        self.store.approve_news(self.story, "Malayalam editor", "Audio reviewer",
            (now-timedelta(minutes=1)).isoformat(), (now+timedelta(hours=2)).isoformat())

    def tearDown(self):
        self.tmp.cleanup()

    def package(self):
        return {
            "bulletin_id": "rf983-20261223-1030",
            "story_ids": [self.story],
            "script_ml": "കേരളത്തിലെ പ്രധാന വാർത്തകൾ. ഔദ്യോഗിക അറിയിപ്പിനെക്കുറിച്ചുള്ള വിശദാംശങ്ങൾ.",
            "audio_path": "bulletin.mp3",
            "scheduled_start": self.start.isoformat(),
            "scheduled_end": self.end.isoformat(),
            "editor": "Malayalam editor",
            "audio_reviewer": "Audio reviewer",
            "freshness_classes": {self.story: "standard"},
            "entity_check_complete": True,
            "entity_checks": [{
                "kind": "place", "value": "കേരളം", "source_story_ids": [self.story],
                "checked_by": "Fact checker", "checked_at": self.now.isoformat(), "verified": True,
            }],
            "claim_checks": [{
                "claim_id": "claim-1",
                "summary_ml": "ഔദ്യോഗിക അറിയിപ്പ് പ്രസിദ്ധീകരിച്ചു.",
                "source_story_ids": [self.story],
                "checked_by": "Fact checker",
                "checked_at": self.now.isoformat(),
                "verified": True,
                "subject_key": "official announcement",
                "value": "published",
                "high_risk": False,
            }],
        }

    def validate_with_fake_probe(self, package, at=None):
        with patch("newsroom_pipeline.probe_audio") as probe:
            probe.return_value.duration_seconds = 600.0
            return validate_bulletin_package(self.store, self.media, package, at=at)

    def test_approved_fresh_bulletin_with_verified_claim_and_600s_audio_passes(self):
        result = self.validate_with_fake_probe(self.package(), self.now.isoformat())
        self.assertTrue(result.ok)
        self.assertEqual(result.audio_duration_seconds, 600.0)
        self.assertEqual(result.story_ids, (self.story,))
        self.assertIn("Official Publisher", result.source_attributions[0])

    def test_rejects_unapproved_or_missing_story(self):
        package = self.package()
        package["story_ids"] = ["missing-story"]
        package["freshness_classes"] = {"missing-story": "standard"}
        package["entity_checks"][0]["source_story_ids"] = ["missing-story"]
        package["claim_checks"][0]["source_story_ids"] = ["missing-story"]
        with patch("newsroom_pipeline.probe_audio") as probe:
            probe.return_value.duration_seconds = 600.0
            with self.assertRaisesRegex(BulletinError, "not Part 5 eligible"):
                validate_bulletin_package(self.store, self.media, package, at=self.now.isoformat())

    def test_rejects_stale_emergency_story(self):
        package = self.package()
        package["freshness_classes"][self.story] = "emergency"
        with self.store._connect() as db:
            db.execute("UPDATE news_items SET source_published_at=? WHERE news_id=?",
                       ((self.now-timedelta(hours=1)).isoformat(), self.story))
        with patch("newsroom_pipeline.probe_audio") as probe:
            probe.return_value.duration_seconds = 600.0
            with self.assertRaisesRegex(BulletinError, "stale"):
                validate_bulletin_package(self.store, self.media, package, at=self.now.isoformat())

    def test_rejects_latin_script(self):
        package = self.package()
        package["script_ml"] = "Kerala news"
        with self.assertRaisesRegex(BulletinError, "non-Malayalam"):
            self.validate_with_fake_probe(package, self.now.isoformat())

    def test_rejects_conflicting_claim_values(self):
        package = self.package()
        package["claim_checks"].append({
            "claim_id": "claim-2", "summary_ml": "വ്യത്യസ്ത അവകാശവാദം",
            "source_story_ids": [self.story], "checked_by": "Second checker",
            "checked_at": self.now.isoformat(), "verified": True,
            "subject_key": "official announcement", "value": "not published",
            "high_risk": False,
        })
        with self.assertRaisesRegex(BulletinError, "conflicting claims"):
            self.validate_with_fake_probe(package, self.now.isoformat())

    def test_high_risk_requires_independent_reviewer(self):
        package = self.package()
        package["claim_checks"][0]["high_risk"] = True
        package["claim_checks"][0]["high_risk_reviewer"] = "Malayalam editor"
        with self.assertRaisesRegex(BulletinError, "independent"):
            self.validate_with_fake_probe(package, self.now.isoformat())

    def test_claim_must_be_explicitly_verified_and_trace_to_story(self):
        package = self.package()
        package["claim_checks"][0]["verified"] = False
        with self.assertRaisesRegex(BulletinError, "not explicitly marked verified"):
            self.validate_with_fake_probe(package, self.now.isoformat())
        package = self.package()
        package["claim_checks"][0]["source_story_ids"] = ["other"]
        with self.assertRaisesRegex(BulletinError, "map to one or more"):
            self.validate_with_fake_probe(package, self.now.isoformat())

    def test_entity_review_attestation_is_required(self):
        package = self.package()
        package["entity_check_complete"] = False
        with self.assertRaisesRegex(BulletinError, "all names, places, numbers and dates"):
            self.validate_with_fake_probe(package, self.now.isoformat())
        package = self.package()
        package["entity_checks"][0]["verified"] = False
        with self.assertRaisesRegex(BulletinError, "not explicitly verified"):
            self.validate_with_fake_probe(package, self.now.isoformat())

    def test_bulletin_rejects_duplicate_story_ids(self):
        package = self.package()
        package["story_ids"] = [self.story, self.story]
        with self.assertRaisesRegex(BulletinError, "duplicates"):
            self.validate_with_fake_probe(package, self.now.isoformat())

    def test_audio_path_cannot_escape_media_root(self):
        package = self.package()
        package["audio_path"] = "../outside.mp3"
        with self.assertRaisesRegex(BulletinError, "inside"):
            self.validate_with_fake_probe(package, self.now.isoformat())


if __name__ == "__main__":
    unittest.main()
