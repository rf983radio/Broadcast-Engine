import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from recurring import RecurringScheduleStore
from automation import AutomationError, AutomationStore
from audit_integrity import ensure_audit_chain, verify_audit_chain


class RecurringScheduleTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        database=Path(self.tmp.name)/"schedule.sqlite3"
        self.store=RecurringScheduleStore(database)
        self.automation=AutomationStore(database,Path(self.tmp.name)/"media")
        ensure_audit_chain(self.automation)

    def tearDown(self):
        self.tmp.cleanup()

    def create(self, **overrides):
        values={"title":"Morning Malayalam show","weekday":0,"start_time":"08:00",
                "end_time":"09:30","timezone_name":"Asia/Kolkata",
                "effective_from":"2026-12-01","effective_until":"2027-01-31"}
        values.update(overrides)
        return self.store.create(**values)

    def test_create_update_delete_roll_back_when_audit_append_fails(self):
        from unittest.mock import patch
        with patch("audit_integrity.append_audit_in_transaction",
                   side_effect=RuntimeError("audit unavailable")):
            with self.assertRaisesRegex(RuntimeError, "audit unavailable"):
                self.store.create("No commit",0,"08:00","09:00","Asia/Kolkata",
                    "2026-12-01",audit_event=("create","recurring_programme",{}))
        self.assertEqual(self.store.list(),[])
        item=self.create()
        with patch("audit_integrity.append_audit_in_transaction",
                   side_effect=RuntimeError("audit unavailable")):
            with self.assertRaisesRegex(RuntimeError, "audit unavailable"):
                self.store.update(item["id"],{"title":"No commit"},
                    audit_event=("update","recurring_programme",{}))
            with self.assertRaisesRegex(RuntimeError, "audit unavailable"):
                self.store.delete(item["id"],audit_event=("delete","recurring_programme",{}))
        self.assertEqual(self.store.get(item["id"])["title"],"Morning Malayalam show")
        self.assertTrue(verify_audit_chain(self.automation)["valid"])

    def test_weekly_occurrences_use_local_timezone(self):
        item=self.create()
        report=self.store.report("2026-12-20T18:00:00+05:30","2026-12-28T00:00:00+05:30")
        self.assertEqual(report["counts"]["occurrences"],1)
        self.assertEqual(report["items"][0]["id"],item["id"])
        self.assertEqual(report["items"][0]["start_at"],"2026-12-21T08:00:00+05:30")

    def test_overnight_occurrence_crosses_midnight(self):
        self.create(start_time="23:00",end_time="01:00")
        items=self.store.occurrences("2026-12-21T00:00:00+05:30","2026-12-22T00:00:00+05:30")
        self.assertEqual(len(items),1)
        self.assertEqual(items[0]["end_at"],"2026-12-22T01:00:00+05:30")

    def test_previous_day_overnight_rule_is_visible_after_midnight(self):
        self.create(weekday=6,start_time="23:00",end_time="01:00")
        items=self.store.occurrences("2026-12-20T23:30:00+05:30","2026-12-21T00:30:00+05:30")
        self.assertEqual(len(items),1)
        self.assertEqual(items[0]["end_at"],"2026-12-21T01:00:00+05:30")

    def test_overlapping_rules_are_reported(self):
        self.create()
        self.create(title="Second show",start_time="09:00",end_time="10:00")
        report=self.store.report("2026-12-20T00:00:00+05:30","2026-12-22T00:00:00+05:30")
        self.assertEqual(report["counts"]["conflicts"],1)

    def test_effective_dates_and_enabled_filter(self):
        item=self.create(effective_until="2026-12-21")
        self.store.update(item["id"],{"enabled":False})
        self.assertEqual(self.store.occurrences("2026-12-20T00:00:00+05:30","2026-12-28T00:00:00+05:30"),[])
        self.assertEqual(len(self.store.list()),1)

    def test_reject_invalid_weekday_and_naive_range(self):
        with self.assertRaises(AutomationError):
            self.create(weekday=7)
        with self.assertRaises(AutomationError):
            self.store.occurrences("2026-12-20T00:00:00","2026-12-21T00:00:00+05:30")

    def test_range_is_bounded(self):
        with self.assertRaises(AutomationError):
            self.store.occurrences("2026-01-01T00:00:00+00:00","2026-06-01T00:00:00+00:00")


    def test_occurrence_expansion_has_a_hard_result_limit(self):
        for index in range(3):
            self.store.create(
                "Weekly " + str(index), 6, "08:00", "09:00", "Asia/Kolkata",
                "2026-01-01", "2027-12-31")
        with self.assertRaises(AutomationError):
            self.store.occurrences(
                "2026-12-01T00:00:00+00:00",
                "2026-12-31T00:00:00+00:00",
                max_occurrences=2)
        with self.assertRaises(AutomationError):
            self.store.occurrences(
                "2026-12-01T00:00:00+00:00",
                "2026-12-31T00:00:00+00:00",
                max_occurrences=0)

if __name__=="__main__":
    unittest.main()
