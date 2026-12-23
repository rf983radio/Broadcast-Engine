"""Tests for fail-closed newsroom release monitoring."""
import unittest

from engine.newsroom_monitor import inspect_releases


class NewsroomMonitorTests(unittest.TestCase):
    def row(self, **changes):
        value = {
            "schedule_id": "slot-1", "news_id": "story-1",
            "starts_at": "2026-12-23T10:00:00+05:30",
            "ends_at": "2026-12-23T10:10:00+05:30",
            "governance_state": "approved", "validation_state": "passed",
            "broadcast_state": "not_broadcast",
        }
        value.update(changes)
        return value

    def test_future_approved_release_is_scheduled_not_broadcast(self):
        result = inspect_releases([self.row()], now="2026-12-23T04:00:00Z")
        item = result["items"][0]
        self.assertEqual(item["release_state"], "scheduled")
        self.assertEqual(item["broadcast_state"], "not_broadcast")
        self.assertEqual(result["summary"]["broadcast_confirmed"], 0)

    def test_expired_slot_without_confirmation_is_blocked(self):
        result = inspect_releases([self.row()], now="2026-12-23T05:00:00Z")
        self.assertEqual(result["state"], "blocked")
        self.assertIn("slot_ended_without_broadcast_confirmation",
                      result["items"][0]["blockers"])

    def test_missing_news_reference_is_blocked(self):
        result = inspect_releases([self.row(news_id=None)],
                                  now="2026-12-23T04:00:00Z")
        self.assertIn("missing_news_reference", result["items"][0]["blockers"])

    def test_validation_failure_is_reported(self):
        result = inspect_releases([self.row(validation_state="failed")],
                                  now="2026-12-23T04:00:00Z")
        self.assertIn("validation_failed", result["items"][0]["blockers"])

    def test_broadcast_requires_explicit_confirmation(self):
        result = inspect_releases([self.row(broadcast_state="broadcast")],
                                  now="2026-12-23T04:31:00Z")
        self.assertEqual(result["state"], "clear")
        self.assertEqual(result["summary"]["broadcast_confirmed"], 1)
        self.assertEqual(result["items"][0]["release_state"], "broadcast_confirmed")

    def test_naive_timestamps_are_rejected(self):
        with self.assertRaises(ValueError):
            inspect_releases([self.row(starts_at="2026-12-23T10:00:00")])

    def test_duplicate_schedule_ids_are_rejected(self):
        with self.assertRaises(ValueError):
            inspect_releases([self.row(), self.row()])

    def test_non_ten_minute_bulletin_is_blocked(self):
        result = inspect_releases(
            [self.row(ends_at="2026-12-23T10:11:00+05:30")],
            now="2026-12-23T04:00:00Z",
        )
        self.assertIn("bulletin_duration_not_600_seconds",
                      result["items"][0]["blockers"])

    def test_off_grid_news_start_is_blocked(self):
        result = inspect_releases(
            [self.row(starts_at="2026-12-23T10:15:00+05:30",
                      ends_at="2026-12-23T10:25:00+05:30")],
            now="2026-12-23T04:00:00Z",
        )
        self.assertIn("news_slot_not_on_half_hour_ist_grid",
                      result["items"][0]["blockers"])

    def test_future_broadcast_confirmation_is_inconsistent(self):
        result = inspect_releases(
            [self.row(broadcast_state="broadcast")],
            now="2026-12-23T03:00:00Z",
        )
        self.assertIn("broadcast_confirmation_precedes_slot_start",
                      result["items"][0]["blockers"])

    def test_non_string_news_reference_is_rejected(self):
        with self.assertRaises(ValueError):
            inspect_releases([self.row(news_id=123)])

    def test_invalid_states_fail_closed(self):
        result = inspect_releases([self.row(governance_state="maybe")],
                                  now="2026-12-23T04:00:00Z")
        self.assertIn("governance_unknown", result["items"][0]["blockers"])


if __name__ == "__main__":
    unittest.main()
