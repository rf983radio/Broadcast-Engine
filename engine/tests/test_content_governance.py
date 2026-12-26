import hashlib
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from content_governance import ContentGovernanceStore, GovernanceError


class ContentGovernanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.media = root / "media"
        self.media.mkdir()
        (self.media / "song.mp3").write_bytes(b"synthetic-audio-fixture")
        (self.media / "news.mp3").write_bytes(b"synthetic-news-fixture")
        (self.media / "pending.mp3").write_bytes(b"synthetic-pending-fixture")
        (self.media / "rejected.mp3").write_bytes(b"synthetic-rejected-fixture")
        (self.media / "expired.mp3").write_bytes(b"synthetic-expired-fixture")
        self.store = ContentGovernanceStore(root / "state.sqlite3", self.media)
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.start = (self.now - timedelta(minutes=2)).isoformat()
        self.end = (self.now + timedelta(hours=1)).isoformat()
        self.song = self.store.register_asset("music", "song.mp3", {"language":"en","genre":"pop"}, "operator")
        self.news_asset = self.store.register_asset("news", "news.mp3", {"language":"ml"}, "operator")
        self.evidence_hash = hashlib.sha256(b"licence evidence").hexdigest()
        self.rights = self.store.add_rights(
            self.song["asset_id"], "Rights holder", "evidence/licence.pdf", self.evidence_hash,
            ["linear_radio","online_simulcast"], ["IN"], self.start, self.end, "reviewer",
            status="approved")
    def tearDown(self):
        self.tmp.cleanup()

    def test_approved_current_matching_rights_allows_asset(self):
        result = self.store.eligibility(self.song["asset_id"], "IN", "linear_radio")
        self.assertTrue(result.eligible)
        self.assertEqual(result.rights_record_id, self.rights)

    def test_rights_use_and_territory_fail_closed(self):
        self.assertIn("no_current_matching_rights",
                      self.store.eligibility(self.song["asset_id"], "US", "linear_radio").reason_codes)
        self.assertIn("no_current_matching_rights",
                      self.store.eligibility(self.song["asset_id"], "IN", "on_demand").reason_codes)

    def test_pending_rights_never_eligible(self):
        asset = self.store.register_asset("continuity", "pending.mp3", {}, "operator")
        self.store.add_rights(asset["asset_id"], "Holder", "evidence/ref", self.evidence_hash,
            ["linear_radio"], ["IN"], self.start, self.end, "reviewer", status="pending")
        self.assertFalse(self.store.eligibility(asset["asset_id"], "IN", "linear_radio").eligible)

    def test_hash_change_quarantines_asset(self):
        (self.media / "song.mp3").write_bytes(b"replaced-file")
        result = self.store.eligibility(self.song["asset_id"], "IN", "linear_radio")
        self.assertFalse(result.eligible)
        self.assertIn("asset_hash_mismatch", result.reason_codes)

    def test_path_traversal_rejected(self):
        with self.assertRaises(GovernanceError):
            self.store.register_asset("music", "../outside.mp3", {}, "operator")

    def test_symlink_media_paths_are_rejected_even_when_target_is_inside_root(self):
        link = self.media / "song-alias.mp3"
        link.symlink_to(self.media / "song.mp3")
        with self.assertRaisesRegex(GovernanceError, "symlinks"):
            self.store.register_asset("music", "song-alias.mp3", {}, "operator")

    def test_symlinked_parent_directory_is_rejected(self):
        real_dir = self.media / "real"
        real_dir.mkdir()
        (real_dir / "song.mp3").write_bytes(b"nested-fixture")
        link_dir = self.media / "alias"
        link_dir.symlink_to(real_dir, target_is_directory=True)
        with self.assertRaisesRegex(GovernanceError, "symlinks"):
            self.store.register_asset("music", "alias/song.mp3", {}, "operator")

    def test_empty_or_dot_media_path_is_rejected(self):
        for media_path in (".", "./"):
            with self.subTest(media_path=media_path):
                with self.assertRaisesRegex(GovernanceError, "safe relative path"):
                    self.store._media(media_path)

    def test_symlink_replacement_at_open_is_rejected_without_following_target(self):
        media_file = self.media / "song.mp3"
        outside = Path(self.tmp.name) / "outside-secret.mp3"
        outside.write_bytes(b"outside-content")
        real_open = os.open
        replaced = False

        def replace_before_open(path, flags, *args, **kwargs):
            nonlocal replaced
            if path == "song.mp3" and kwargs.get("dir_fd") is not None and not replaced:
                media_file.unlink()
                media_file.symlink_to(outside)
                replaced = True
            return real_open(path, flags, *args, **kwargs)

        with patch("content_governance.os.open", side_effect=replace_before_open):
            with self.assertRaisesRegex(GovernanceError, "media file is unavailable"):
                self.store._media("song.mp3")
        self.assertTrue(replaced, "the race fixture must replace the path immediately before open")

    def test_hard_linked_media_is_rejected_by_open_descriptor(self):
        alias = Path(self.tmp.name) / "outside-hardlink.mp3"
        os.link(self.media / "song.mp3", alias)
        with self.assertRaisesRegex(GovernanceError, "additional hard links"):
            self.store._media("song.mp3")

    def test_media_mutation_during_descriptor_hash_is_rejected(self):
        media_file = self.media / "song.mp3"
        real_read = os.read
        mutated = False

        def mutate_after_read(descriptor, size):
            nonlocal mutated
            chunk = real_read(descriptor, size)
            if chunk and not mutated:
                media_file.write_bytes(b"mutated-after-open")
                mutated = True
            return chunk

        with patch("content_governance.os.read", side_effect=mutate_after_read):
            with self.assertRaisesRegex(GovernanceError, "changed while being hashed"):
                self.store._media("song.mp3")
        self.assertTrue(mutated, "the file must be modified while its descriptor remains open")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "named pipes require POSIX")
    def test_non_regular_media_is_rejected_without_blocking(self):
        fifo = self.media / "pipe.mp3"
        os.mkfifo(fifo)
        with self.assertRaisesRegex(GovernanceError, "not a regular file"):
            self.store._media("pipe.mp3")

    def test_symlink_replacement_of_nested_directory_is_rejected(self):
        nested = self.media / "nested"
        nested.mkdir()
        (nested / "song.mp3").write_bytes(b"nested-fixture")
        outside = Path(self.tmp.name) / "outside-dir"
        outside.mkdir()
        (outside / "song.mp3").write_bytes(b"outside-content")
        backup = self.media / "nested-original"
        real_open = os.open
        replaced = False

        def replace_before_open(path, flags, *args, **kwargs):
            nonlocal replaced
            if path == "nested" and kwargs.get("dir_fd") is not None and not replaced:
                nested.rename(backup)
                nested.symlink_to(outside, target_is_directory=True)
                replaced = True
            return real_open(path, flags, *args, **kwargs)

        with patch("content_governance.os.open", side_effect=replace_before_open):
            with self.assertRaisesRegex(GovernanceError, "contains symlinks"):
                self.store._media("nested/song.mp3")
        self.assertTrue(replaced, "the directory race fixture must replace the path before open")

    def test_invalid_rights_dates_and_hash_rejected(self):
        with self.assertRaises(GovernanceError):
            self.store.add_rights(self.song["asset_id"], "Holder", "ref", "bad",
                ["linear_radio"], ["IN"], self.start, self.end, "reviewer", status="approved")

    def _news_source_and_candidate(self):
        source = self.store.register_news_source(
            "Official Publisher", "https://news.example.org/releases", "primary_release",
            True, "Written broadcast permission ref PERM-001", "editor",
            (self.now + timedelta(days=30)).isoformat())
        news_rights = self.store.add_rights(
            self.news_asset["asset_id"], "News rights holder", "evidence/news-permission.pdf",
            self.evidence_hash, ["linear_radio"], ["IN"], self.start, self.end,
            "rights-reviewer", status="approved")
        news_id = self.store.create_news_candidate(
            self.news_asset["asset_id"], "കേരളത്തിലെ പ്രധാന വാർത്ത",
            "കേരളത്തിൽ ഇന്ന് ഔദ്യോഗിക അറിയിപ്പ് പ്രസിദ്ധീകരിച്ചു.",
            source, "https://news.example.org/releases/item-1", self.now.isoformat(),
            "evidence/item-1.html", self.evidence_hash, self.now.isoformat())
        return source, news_id, news_rights

    def test_news_requires_timezone_aware_source_publication_timestamp(self):
        source = self.store.register_news_source("Publisher", "https://news.example.org", "primary",
            True, "permission ref", "editor", (self.now + timedelta(days=2)).isoformat())
        with self.assertRaisesRegex(GovernanceError, "source_published_at is required"):
            self.store.create_news_candidate(self.news_asset["asset_id"], "മലയാളം വാർത്ത",
                "കേരളത്തിൽ പുതിയ അറിയിപ്പ് പ്രസിദ്ധീകരിച്ചു.", source,
                "https://news.example.org/a", self.now.isoformat(),
                "evidence/a", self.evidence_hash)
        with self.assertRaisesRegex(GovernanceError, "timezone offset"):
            self.store.create_news_candidate(self.news_asset["asset_id"], "മലയാളം വാർത്ത",
                "കേരളത്തിൽ പുതിയ അറിയിപ്പ് പ്രസിദ്ധീകരിച്ചു.", source,
                "https://news.example.org/b", self.now.isoformat(),
                "evidence/b", self.evidence_hash, self.now.replace(tzinfo=None).isoformat())

    def test_news_requires_malayalam_script(self):
        source = self.store.register_news_source("Publisher", "https://news.example.org", "primary",
            True, "permission ref", "editor", (self.now + timedelta(days=2)).isoformat())
        with self.assertRaises(GovernanceError):
            self.store.create_news_candidate(self.news_asset["asset_id"], "English headline",
                "English script", source, "https://news.example.org/a", self.now.isoformat(),
                "evidence/a", self.evidence_hash)

    def test_news_requires_source_rights_editorial_and_audio_review(self):
        _, news_id, _ = self._news_source_and_candidate()
        before = self.store.news_eligibility(news_id, at=self.now.isoformat())
        self.assertFalse(before.eligible)
        self.assertIn("editorial_approval_missing", before.reason_codes)
        self.store.approve_news(news_id, "Malayalam editor", "Audio reviewer",
            self.start, self.end)
        after = self.store.news_eligibility(news_id, at=self.now.isoformat())
        self.assertTrue(after.eligible)

    def test_release_audit_is_strictly_read_only_for_music_and_news_asset_states(self):
        import sqlite3
        _, news_id, _ = self._news_source_and_candidate()
        self.store.approve_news(news_id, "Malayalam editor", "Audio reviewer", self.start, self.end)
        with sqlite3.connect(self.store.database) as db:
            db.execute("CREATE TABLE tracks(id TEXT,path TEXT,enabled INTEGER)")
            db.execute("CREATE TABLE news(id TEXT,media_path TEXT,enabled INTEGER)")
            db.execute("INSERT INTO tracks VALUES(?,?,1)", (self.song["asset_id"], "song.mp3"))
            db.execute("INSERT INTO news VALUES(?,?,1)", (news_id, "news.mp3"))
            before = dict(db.execute("SELECT asset_id,state FROM content_assets").fetchall())
        report = self.store.audit_catalogue(at=self.now.isoformat())
        self.assertTrue(report["ok"])
        with sqlite3.connect(self.store.database) as db:
            after = dict(db.execute("SELECT asset_id,state FROM content_assets").fetchall())
        self.assertEqual(after, before)
        self.assertEqual(after[self.song["asset_id"]], "quarantined")
        self.assertEqual(after[self.news_asset["asset_id"]], "quarantined")

    def test_release_audit_checks_every_enabled_catalogue_track(self):
        import sqlite3
        with sqlite3.connect(self.store.database) as db:
            db.execute("CREATE TABLE tracks(id TEXT,path TEXT,enabled INTEGER)")
            db.execute("CREATE TABLE news(id TEXT,media_path TEXT,enabled INTEGER)")
            db.execute("INSERT INTO tracks VALUES(?,?,1)", (self.song["asset_id"], "song.mp3"))
        report = self.store.audit_catalogue(at=self.now.isoformat())
        self.assertTrue(report["ok"])
        self.assertEqual(report["checked"], 1)

    def test_release_audit_rejects_unregistered_enabled_news(self):
        import sqlite3
        with sqlite3.connect(self.store.database) as db:
            db.execute("CREATE TABLE tracks(id TEXT,path TEXT,enabled INTEGER)")
            db.execute("CREATE TABLE news(id TEXT,media_path TEXT,enabled INTEGER)")
            db.execute("INSERT INTO tracks VALUES(?,?,1)", (self.song["asset_id"], "song.mp3"))
            db.execute("INSERT INTO news VALUES(?,?,1)", ("news-not-approved", "news.mp3"))
        report = self.store.audit_catalogue(at=self.now.isoformat())
        self.assertFalse(report["ok"])
        self.assertTrue(any("news_not_registered" in x["reason_codes"] or
                            "editorial_approval_missing" in x["reason_codes"]
                            for x in report["failures"]))

    def test_final_decision_gate_rejects_path_mismatch(self):
        from types import SimpleNamespace
        decision = SimpleNamespace(kind="music", item_id=self.song["asset_id"],
                                   media_path="other-file.mp3")
        result = self.store.decision_eligibility(decision)
        self.assertFalse(result.eligible)
        self.assertIn("asset_path_mismatch", result.reason_codes)

    def test_news_source_url_must_match_registered_domain(self):
        source = self.store.register_news_source("Publisher", "https://news.example.org", "primary",
            True, "permission ref", "editor", (self.now + timedelta(days=2)).isoformat())
        with self.assertRaisesRegex(GovernanceError, "does not match"):
            self.store.create_news_candidate(self.news_asset["asset_id"], "മലയാളം വാർത്ത",
                "കേരളത്തിൽ പുതിയ അറിയിപ്പ് പ്രസിദ്ധീകരിച്ചു.", source,
                "https://unrelated.example.net/story", self.now.isoformat(),
                "evidence/story", self.evidence_hash, self.now.isoformat())

    def test_final_decision_gate_requires_registered_rights(self):
        from types import SimpleNamespace
        decision = SimpleNamespace(kind="music", item_id=self.song["asset_id"], media_path="song.mp3")
        self.assertTrue(self.store.decision_eligibility(decision).eligible)
        unknown = SimpleNamespace(kind="music", item_id="not-registered", media_path="song.mp3")
        self.assertFalse(self.store.decision_eligibility(unknown).eligible)

    def test_duplicate_source_url_rejected(self):
        source, _, _ = self._news_source_and_candidate()
        with self.assertRaisesRegex(GovernanceError, "possible_duplicate"):
            self.store.create_news_candidate(self.news_asset["asset_id"], "മറ്റൊരു തലക്കെട്ട്",
                "കേരളത്തിൽ പുതിയ അറിയിപ്പ് പ്രസിദ്ധീകരിച്ചു.", source,
                "https://news.example.org/releases/item-1", self.now.isoformat(),
                "evidence/duplicate", self.evidence_hash, self.now.isoformat())

    def test_normalized_malayalam_headline_duplicate_is_rejected(self):
        source, _, _ = self._news_source_and_candidate()
        with self.assertRaisesRegex(GovernanceError, "possible_duplicate"):
            self.store.create_news_candidate(self.news_asset["asset_id"], "കേരളത്തിലെ പ്രധാന വാർത്ത!",
                "കേരളത്തിൽ പുതിയ അറിയിപ്പ് പ്രസിദ്ധീകരിച്ചു.", source,
                "https://news.example.org/releases/item-2", self.now.isoformat(),
                "evidence/item-2", self.evidence_hash, self.now.isoformat())

    def test_approved_correction_invalidates_original_bulletin(self):
        source, original, _ = self._news_source_and_candidate()
        self.store.approve_news(original, "Editor", "Audio reviewer", self.start, self.end)
        replacement = self.store.create_news_candidate(
            self.news_asset["asset_id"], "കേരളത്തിലെ പ്രധാന വാർത്ത തിരുത്തൽ",
            "കേരളത്തിൽ തിരുത്തിയ ഔദ്യോഗിക അറിയിപ്പ് പ്രസിദ്ധീകരിച്ചു.",
            source, "https://news.example.org/releases/item-1-correction",
            self.now.isoformat(), "evidence/correction", self.evidence_hash,
            self.now.isoformat(), correction_of=original)
        self.store.approve_news(replacement, "Editor", "Audio reviewer", self.start, self.end)
        old_result = self.store.news_eligibility(original, at=self.now.isoformat())
        new_result = self.store.news_eligibility(replacement, at=self.now.isoformat())
        self.assertFalse(old_result.eligible)
        self.assertIn("editorial_approval_missing", old_result.reason_codes)
        self.assertTrue(new_result.eligible)

    def test_withdrawn_news_cannot_be_played(self):
        _, news_id, _ = self._news_source_and_candidate()
        self.store.approve_news(news_id, "Editor", "Audio reviewer", self.start, self.end)
        self.store.withdraw_news(news_id, "Editor", "Source correction required")
        result = self.store.news_eligibility(news_id, at=self.now.isoformat())
        self.assertFalse(result.eligible)
        self.assertIn("editorial_approval_missing", result.reason_codes)

    def test_rights_revocation_immediately_blocks_asset(self):
        self.store.set_rights_status(self.rights, "revoked", "rights-operator")
        result = self.store.eligibility(self.song["asset_id"], "IN", "linear_radio")
        self.assertFalse(result.eligible)
        self.assertIn("no_current_matching_rights", result.reason_codes)

    def test_audit_is_append_only_and_readable(self):
        events = self.store.audit_events()
        self.assertGreaterEqual(len(events), 2)
        self.assertEqual(events[-1]["event_type"], "asset.registered")

    def test_metadata_rejects_unknown_fields_and_malformed_language_tags(self):
        with self.assertRaisesRegex(GovernanceError, "unsupported metadata fields"):
            self.store.register_asset("music", "song.mp3", {"language": "en", "licence": "assumed"}, "operator")
        with self.assertRaisesRegex(GovernanceError, "BCP-47-style"):
            self.store.register_asset("music", "song.mp3", {"languages": ["English language"]}, "operator")

    def test_metadata_rejects_malformed_duration_and_boolean_fields(self):
        with self.assertRaisesRegex(GovernanceError, "duration_ms must be a positive integer"):
            self.store.register_asset("music", "song.mp3", {"duration_ms": True}, "operator")
        with self.assertRaisesRegex(GovernanceError, "explicit must be boolean"):
            self.store.register_asset("music", "song.mp3", {"explicit": "no"}, "operator")

    def test_news_approval_requires_independent_audio_reviewer(self):
        _, news_id, _ = self._news_source_and_candidate()
        with self.assertRaisesRegex(GovernanceError, "different people"):
            self.store.approve_news(news_id, "Same Person", "same person", self.start, self.end)
        self.assertFalse(self.store.news_eligibility(news_id, at=self.now.isoformat()).eligible)

    def test_news_requires_source_publication_timestamp(self):
        source = self.store.register_news_source("Publisher", "https://news.example.org", "primary",
            True, "permission reference", "reviewer", (self.now + timedelta(days=2)).isoformat())
        with self.assertRaisesRegex(GovernanceError, "source_published_at is required"):
            self.store.create_news_candidate(self.news_asset["asset_id"], "മലയാളം വാർത്ത",
                "കേരളത്തിൽ പുതിയ അറിയിപ്പ് പ്രസിദ്ധീകരിച്ചു.", source, "https://news.example.org/a",
                self.now.isoformat(), "evidence/a", self.evidence_hash)

    def test_news_source_url_rejects_credentials_and_fragments(self):
        source = self.store.register_news_source("Publisher", "https://news.example.org", "primary",
            True, "permission reference", "reviewer", (self.now + timedelta(days=2)).isoformat())
        for url in ("https://user:pass@news.example.org/a", "https://news.example.org/a#fragment"):
            with self.assertRaisesRegex(GovernanceError, "without credentials or fragments"):
                self.store.create_news_candidate(self.news_asset["asset_id"], "മലയാളം വാർത്ത",
                    "കേരളത്തിൽ പുതിയ അറിയിപ്പ് പ്രസിദ്ധീകരിച്ചു.", source, url, self.now.isoformat(),
                    "evidence/a", self.evidence_hash, self.now.isoformat())

    def test_duplicate_media_sha256_is_rejected_at_registration(self):
        with self.assertRaisesRegex(GovernanceError, "duplicate_media_sha256:" + self.song["asset_id"]):
            self.store.register_asset("music", "song.mp3", {"language": "en"}, "operator", asset_id="duplicate-track")
        with self.assertRaisesRegex(GovernanceError, "duplicate_media_sha256:" + self.song["asset_id"]):
            self.store.register_asset("continuity", "song.mp3", {}, "operator", asset_id="duplicate-continuity")

    def test_release_audit_flags_legacy_duplicate_media_hashes(self):
        import sqlite3
        duplicate_path = self.media / "legacy-copy.mp3"
        duplicate_path.write_bytes(b"different-bytes-before-registry-corruption")
        duplicate = self.store.register_asset("music", "legacy-copy.mp3", {}, "operator", asset_id="legacy-copy")
        with sqlite3.connect(self.store.database) as db:
            db.execute("CREATE TABLE tracks(id TEXT,path TEXT,enabled INTEGER)")
            db.execute("CREATE TABLE news(id TEXT,media_path TEXT,enabled INTEGER)")
            db.execute("INSERT INTO tracks VALUES(?,?,1)", (self.song["asset_id"], "song.mp3"))
            db.execute("INSERT INTO tracks VALUES(?,?,1)", (duplicate["asset_id"], "legacy-copy.mp3"))
            db.execute("UPDATE content_assets SET sha256=? WHERE asset_id=?",
                       (self.song["sha256"], duplicate["asset_id"]))
        report = self.store.audit_catalogue(at=self.now.isoformat())
        self.assertFalse(report["ok"])
        self.assertTrue(all("duplicate_media_sha256" in item["reason_codes"]
                            for item in report["failures"] if item["asset_id"] in {self.song["asset_id"], duplicate["asset_id"]}))

    def test_news_duplicate_source_url_is_canonicalised(self):
        source, _, _ = self._news_source_and_candidate()
        with self.assertRaisesRegex(GovernanceError, "possible_duplicate"):
            self.store.create_news_candidate(self.news_asset["asset_id"], "വ്യത്യസ്ത വാർത്താ തലക്കെട്ട്",
                "കേരളത്തിൽ പുതിയ അറിയിപ്പ് പ്രസിദ്ധീകരിച്ചു.", source,
                "https://NEWS.EXAMPLE.ORG:443/releases/item-1/", self.now.isoformat(),
                "evidence/canonical-duplicate", self.evidence_hash, self.now.isoformat())

    def test_news_source_url_rejects_invalid_port(self):
        source = self.store.register_news_source("Publisher", "https://news.example.org", "primary",
            True, "permission reference", "reviewer", (self.now + timedelta(days=2)).isoformat())
        with self.assertRaisesRegex(GovernanceError, "invalid port"):
            self.store.create_news_candidate(self.news_asset["asset_id"], "മലയാളം വാർത്ത",
                "കേരളത്തിൽ പുതിയ അറിയിപ്പ് പ്രസിദ്ധീകരിച്ചു.", source, "https://news.example.org:bad/a",
                self.now.isoformat(), "evidence/bad-port", self.evidence_hash, self.now.isoformat())

    def test_governance_audit_rejects_update_and_delete(self):
        import sqlite3
        with sqlite3.connect(self.store.database) as db:
            event_id = db.execute("SELECT event_id FROM governance_audit LIMIT 1").fetchone()[0]
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                db.execute("UPDATE governance_audit SET actor='rewritten' WHERE event_id=?", (event_id,))
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                db.execute("DELETE FROM governance_audit WHERE event_id=?", (event_id,))
        self.assertTrue(any(item["actor"] != "rewritten" for item in self.store.audit_events()))

    def test_metadata_rejects_malformed_mood_codec_energy_and_language_combinations(self):
        invalid = [
            {"mood": 7},
            {"codec": []},
            {"energy": True},
            {"energy": 101},
            {"language": "en", "languages": ["ml"]},
            {"language": 7},
            {"languages": ["en", "EN"]},
        ]
        for metadata in invalid:
            with self.subTest(metadata=metadata), self.assertRaises(GovernanceError):
                self.store.register_asset("music", "news.mp3", metadata, "operator")

    def test_rights_reject_malformed_use_territory_and_restrictions(self):
        invalid = [
            {"uses": None, "territories": ["IN"], "restrictions": ""},
            {"uses": [None], "territories": ["IN"], "restrictions": ""},
            {"uses": ["linear_radio"], "territories": [None], "restrictions": ""},
            {"uses": ["linear_radio"], "territories": ["IN"], "restrictions": 7},
        ]
        for case in invalid:
            with self.subTest(case=case), self.assertRaises(GovernanceError):
                self.store.add_rights(self.song["asset_id"], "Holder", "evidence/ref",
                    self.evidence_hash, case["uses"], case["territories"], self.start,
                    self.end, "reviewer", restrictions=case["restrictions"])

    def test_rejected_and_expired_rights_never_allow_playout(self):
        rejected = self.store.register_asset("music", "rejected.mp3", {}, "operator")
        self.store.add_rights(rejected["asset_id"], "Holder", "evidence/rejected",
            self.evidence_hash, ["linear_radio"], ["IN"], self.start, self.end,
            "reviewer", status="rejected")
        self.assertFalse(self.store.eligibility(rejected["asset_id"], "IN", "linear_radio").eligible)
        expired = self.store.register_asset("music", "expired.mp3", {}, "operator")
        expired_start = (self.now - timedelta(days=3)).isoformat()
        expired_end = (self.now - timedelta(days=1)).isoformat()
        self.store.add_rights(expired["asset_id"], "Holder", "evidence/expired",
            self.evidence_hash, ["linear_radio"], ["IN"], expired_start, expired_end,
            "reviewer", status="approved")
        result = self.store.eligibility(expired["asset_id"], "IN", "linear_radio")
        self.assertFalse(result.eligible)
        self.assertIn("no_current_matching_rights", result.reason_codes)

if __name__ == "__main__":
    unittest.main()
