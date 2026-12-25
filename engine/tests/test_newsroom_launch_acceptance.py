"""Cross-component launch rehearsal tests for Part 7 Malayalam news releases.

These tests exercise the real SQLite scheduler and the existing read-only
release audit/monitor. Fixtures are synthetic and never represent real news.
"""
import sys
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "engine"))
sys.path.insert(0, str(ROOT / "ops"))

from automation import AutomationStore
from newsroom_release_report import build_report, classify_release
from newsroom_monitor import inspect_releases


class NewsroomLaunchAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.media = root / "media"
        self.media.mkdir()
        for name in ("song-a.mp3", "song-b.mp3", "bulletin.mp3", "fallback.mp3"):
            (self.media / name).write_bytes(b"synthetic-test-audio")
        self.store = AutomationStore(root / "automation.sqlite3", self.media)
        self.track_a = self.store.add_track(
            "Test song A", "Test artist A", "ml", "test", "song-a.mp3", 180
        )
        self.track_b = self.store.add_track(
            "Test song B", "Test artist B", "ml", "test", "song-b.mp3", 190
        )
        self.playlist = self.store.create_playlist(
            "Acceptance test rotation", [self.track_a.id, self.track_b.id]
        )
        self.slot = "2026-12-24T10:00:00+05:30"
        self.during = datetime.fromisoformat("2026-12-24T10:02:00+05:30")

    def tearDown(self):
        self.tmp.cleanup()

    def add_bulletin(self):
        return self.store.add_news(
            "Synthetic Malayalam bulletin fixture", "bulletin.mp3", self.slot, 600
        )

    def test_valid_due_bulletin_preempts_music(self):
        news_id = self.add_bulletin()
        decision = self.store.next_decision(
            self.playlist, self.during, cooldown_tracks=0
        )
        self.assertEqual(decision.kind, "news")
        self.assertEqual(decision.item_id, news_id)
        self.assertEqual(decision.scheduled_item_id, news_id)

    def test_governance_suppression_returns_to_music_without_news_loop(self):
        news_id = self.add_bulletin()
        decision = self.store.next_decision(
            self.playlist, self.during, exclude_news_ids={news_id},
            cooldown_tracks=0,
        )
        self.assertEqual(decision.kind, "music")
        self.assertNotEqual(decision.item_id, news_id)

    def test_terminal_playout_failure_quarantines_bulletin_and_music_resumes(self):
        news_id = self.add_bulletin()
        failure = self.store.record_news_failure(
            news_id, "synthetic_decoder_failure", self.during, max_attempts=1
        )
        self.assertEqual(failure["status"], "failed")
        decision = self.store.next_decision(
            self.playlist, self.during, cooldown_tracks=0
        )
        self.assertEqual(decision.kind, "music")

    def test_completion_persists_across_restart_and_prevents_replay(self):
        news_id = self.add_bulletin()
        self.store.record_news_completion(
            news_id, datetime.fromisoformat("2026-12-24T10:09:58+05:30")
        )
        restarted = AutomationStore(self.store.database, self.media)
        decision = restarted.next_decision(
            self.playlist,
            datetime.fromisoformat("2026-12-24T10:10:00+05:30"),
            cooldown_tracks=0,
        )
        self.assertEqual(decision.kind, "music")
        self.assertNotEqual(decision.item_id, news_id)

    def test_due_is_not_broadcast_confirmation(self):
        row = {
            "id": "synthetic-story",
            "start_at": self.slot,
            "duration_seconds": 600,
            "playback_status": None,
            "completed_at": None,
        }
        result = classify_release(
            row, datetime.fromisoformat("2026-12-24T10:02:00+05:30").astimezone(timezone.utc)
        )
        self.assertEqual(result["state"], "due_or_pending")
        self.assertEqual(result["playout_state"], "not_attempted")

    def test_release_audit_passes_media_fields_to_part5_binding(self):
        self.add_bulletin()
        with patch("newsroom_release_report.audit_news_schedule_approval_binding") as audit:
            audit.return_value = {"ok": True, "checked": 1, "failures": []}
            report = build_report(
                self.store.database,
                at="2026-12-24T10:02:00+05:30",
            )
        self.assertTrue(report["ok"])
        rows = audit.call_args.args[1]
        self.assertEqual(len(rows), 1)
        self.assertIn("media_path", rows[0].keys())
        self.assertIn("language", rows[0].keys())

    def test_read_only_release_audit_blocks_missing_part5_governance_schema(self):
        self.add_bulletin()
        report = build_report(
            self.store.database,
            at="2026-12-24T10:02:00+05:30",
        )
        self.assertFalse(report["ok"])
        self.assertEqual(report["state"], "blocked")
        self.assertFalse(report["broadcast_authorized"])
        self.assertGreater(report["summary"]["items_with_blockers"], 0)

    def test_monitor_does_not_infer_broadcast_from_approval_and_validation(self):
        record = {
            "schedule_id": "synthetic-slot",
            "news_id": "synthetic-story",
            "starts_at": self.slot,
            "ends_at": "2026-12-24T10:10:00+05:30",
            "governance_state": "approved",
            "validation_state": "passed",
            "broadcast_state": "not_broadcast",
        }
        # 10:00 IST is 04:30 UTC. 04:32 UTC is two minutes into the slot.
        result = inspect_releases([record], now="2026-12-24T04:32:00Z")
        self.assertEqual(result["items"][0]["release_state"], "due_or_in_progress")
        self.assertEqual(result["summary"]["broadcast_confirmed"], 0)

    def test_expired_slot_without_trusted_confirmation_is_blocked(self):
        record = {
            "schedule_id": "synthetic-slot",
            "news_id": "synthetic-story",
            "starts_at": self.slot,
            "ends_at": "2026-12-24T10:10:00+05:30",
            "governance_state": "approved",
            "validation_state": "passed",
            "broadcast_state": "unknown",
        }
        result = inspect_releases([record], now="2026-12-24T05:00:00Z")
        self.assertEqual(result["state"], "blocked")
        self.assertEqual(result["summary"]["missed_or_unconfirmed"], 1)

    def test_off_grid_or_wrong_duration_is_blocked(self):
        record = {
            "schedule_id": "synthetic-bad-slot",
            "news_id": "synthetic-story",
            "starts_at": "2026-12-24T10:05:00+05:30",
            "ends_at": "2026-12-24T10:14:00+05:30",
            "governance_state": "approved",
            "validation_state": "passed",
            "broadcast_state": "not_broadcast",
        }
        result = inspect_releases([record], now="2026-12-24T04:32:00Z")
        blockers = result["items"][0]["blockers"]
        self.assertIn("news_slot_not_on_half_hour_ist_grid", blockers)
        self.assertIn("bulletin_duration_not_600_seconds", blockers)
        self.assertEqual(result["state"], "blocked")

    def test_broadcast_claim_with_rejected_governance_is_blocked(self):
        record = {
            "schedule_id": "synthetic-inconsistent-slot",
            "news_id": "synthetic-story",
            "starts_at": self.slot,
            "ends_at": "2026-12-24T10:10:00+05:30",
            "governance_state": "rejected",
            "validation_state": "passed",
            "broadcast_state": "broadcast",
        }
        result = inspect_releases([record], now="2026-12-24T04:45:00Z")
        self.assertEqual(result["items"][0]["release_state"], "broadcast_confirmed")
        self.assertIn(
            "broadcast_record_has_inconsistent_release_evidence",
            result["items"][0]["blockers"],
        )
        self.assertEqual(result["state"], "blocked")

    def test_duplicate_schedule_identifiers_are_rejected(self):
        record = {
            "schedule_id": "same-slot",
            "news_id": "synthetic-story",
            "starts_at": self.slot,
            "ends_at": "2026-12-24T10:10:00+05:30",
            "governance_state": "approved",
            "validation_state": "passed",
            "broadcast_state": "not_broadcast",
        }
        with self.assertRaisesRegex(ValueError, "duplicate schedule_id"):
            inspect_releases([record, dict(record)], now="2026-12-24T04:32:00Z")


if __name__ == "__main__":
    unittest.main()
