import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import news_cadence_audit as cadence_module
from news_cadence_audit import audit_news_cadence, run_audit


START = "2026-12-26T18:00:00+05:30"
END = "2026-12-26T20:00:00+05:30"


def bulletin(item_id, start, duration=600, language="ml", enabled=True):
    return {"id": item_id, "start_at": start, "duration_seconds": duration,
            "language": language, "enabled": enabled}


class NewsCadenceAuditTests(unittest.TestCase):
    def expected(self):
        return [
            bulletin("n1", "2026-12-26T18:00:00+05:30"),
            bulletin("n2", "2026-12-26T18:30:00+05:30"),
            bulletin("n3", "2026-12-26T19:00:00+05:30"),
            bulletin("n4", "2026-12-26T19:30:00+05:30"),
        ]

    def audit(self, items=None):
        return audit_news_cadence(self.expected() if items is None else items, START, END)

    def test_exact_half_hour_malayalam_schedule_returns_go(self):
        report = self.audit()
        self.assertTrue(report["ok"])
        self.assertEqual(report["decision"], "GO")
        self.assertEqual(report["summary"]["expected_slots"], 4)
        self.assertEqual(report["summary"]["scheduled_slots"], 4)
        self.assertEqual(report["findings"], [])

    def test_full_launch_night_window_has_twelve_half_hour_slots(self):
        start = "2026-12-26T18:00:00+05:30"
        end = "2026-12-27T00:00:00+05:30"
        items = []
        for index in range(12):
            hour = 18 + index // 2
            minute = 30 if index % 2 else 0
            slot = f"2026-12-26T{hour:02d}:{minute:02d}:00+05:30"
            items.append(bulletin(f"launch-{index + 1}", slot))
        # The exclusive midnight boundary is not an additional slot.
        items.append(bulletin("outside-window", end))
        report = audit_news_cadence(items, start, end)
        self.assertTrue(report["ok"])
        self.assertEqual(report["summary"]["expected_slots"], 12)
        self.assertEqual(report["summary"]["scheduled_slots"], 12)
        self.assertEqual(report["summary"]["missing_slots"], 0)
        self.assertEqual(report["summary"]["duplicate_slots"], 0)

    def test_missing_bulletin_fails_closed(self):
        report = self.audit(self.expected()[:-1])
        self.assertFalse(report["ok"])
        self.assertEqual(report["decision"], "NO_GO")
        self.assertTrue(any(x["code"] == "missing_bulletin_slots" for x in report["findings"]))

    def test_duplicate_bulletins_in_slot_fail_closed(self):
        items = self.expected() + [bulletin("duplicate", "2026-12-26T18:30:00+05:30")]
        report = self.audit(items)
        self.assertTrue(any(x["code"] == "duplicate_bulletin_slots" for x in report["findings"]))

    def test_off_grid_bulletin_fails_closed(self):
        items = self.expected() + [bulletin("off-grid", "2026-12-26T18:15:00+05:30")]
        report = self.audit(items)
        self.assertTrue(any(x["code"] == "off_cadence_bulletin" for x in report["findings"]))

    def test_non_malayalam_bulletin_fails_closed(self):
        items = self.expected()
        items[0] = bulletin("wrong-language", "2026-12-26T18:00:00+05:30", language="en")
        report = self.audit(items)
        self.assertTrue(any(x["code"] == "non_malayalam_news" for x in report["findings"]))
        self.assertTrue(any(x["code"] == "missing_bulletin_slots" for x in report["findings"]))

    def test_bulletin_duration_must_be_exactly_ten_minutes(self):
        for duration in (599, 601):
            with self.subTest(duration=duration):
                items = self.expected()
                items[0] = bulletin(
                    "wrong-duration", "2026-12-26T18:00:00+05:30",
                    duration=duration,
                )
                report = self.audit(items)
                self.assertFalse(report["ok"])
                mismatch = [
                    item for item in report["findings"]
                    if item["code"] == "bulletin_duration_mismatch"
                ]
                self.assertEqual(len(mismatch), 1)
                self.assertEqual(mismatch[0]["expected_duration_seconds"], 600)
                self.assertEqual(mismatch[0]["duration_seconds"], duration)

    def test_overlong_bulletin_fails_closed(self):
        items = self.expected()
        items[1] = bulletin("too-long", "2026-12-26T18:30:00+05:30", duration=1801)
        report = self.audit(items)
        self.assertTrue(any(x["code"] == "bulletin_exceeds_cadence_interval" for x in report["findings"]))

    def test_invalid_duration_and_timestamp_are_reported(self):
        items = self.expected()
        items[0] = bulletin("bad-duration", "2026-12-26T18:00:00+05:30", duration=True)
        items[1] = bulletin("naive-time", "2026-12-26T18:30:00", duration=300)
        report = self.audit(items)
        self.assertEqual(sum(x["code"] == "news_record_invalid" for x in report["findings"]), 2)

    def test_invalid_enabled_flags_fail_closed_instead_of_being_treated_as_disabled(self):
        for invalid in (2, -1, "false", None, 1.0):
            with self.subTest(enabled=invalid):
                items = self.expected()
                items[0]["enabled"] = invalid
                report = self.audit(items)
                self.assertFalse(report["ok"])
                self.assertTrue(any(
                    item["code"] == "news_enabled_flag_invalid"
                    for item in report["findings"]
                ))
                self.assertTrue(any(
                    item["code"] == "missing_bulletin_slots"
                    for item in report["findings"]
                ))

    def test_duplicate_news_ids_across_slots_fail_closed(self):
        items = self.expected()
        items[1]["id"] = items[0]["id"]
        report = self.audit(items)
        self.assertFalse(report["ok"])
        self.assertTrue(any(
            item["code"] == "duplicate_news_id"
            for item in report["findings"]
        ))

    def test_missing_news_id_fails_closed(self):
        items = self.expected()
        items[0]["id"] = None
        report = self.audit(items)
        self.assertFalse(report["ok"])
        self.assertTrue(any(
            item["code"] == "news_id_invalid"
            for item in report["findings"]
        ))

    def test_disabled_records_are_ignored(self):
        items = self.expected() + [bulletin("disabled", "2026-12-26T18:15:00+05:30", enabled=False)]
        self.assertTrue(self.audit(items)["ok"])

    def test_timestamps_are_compared_as_instants_and_projected_to_station_zone(self):
        items = [
            bulletin("n1", "2026-12-26T12:30:00+00:00"),
            bulletin("n2", "2026-12-26T13:00:00+00:00"),
            bulletin("n3", "2026-12-26T13:30:00+00:00"),
            bulletin("n4", "2026-12-26T14:00:00+00:00"),
        ]
        report = self.audit(items)
        self.assertTrue(report["ok"])
        self.assertTrue(all(x["slot"].endswith("+05:30") for x in report["scheduled"]))

    def test_window_must_be_half_hour_aligned_and_bounded(self):
        with self.assertRaisesRegex(ValueError, "align"):
            audit_news_cadence([], "2026-12-26T18:01:00+05:30", END)
        with self.assertRaisesRegex(ValueError, "cannot_exceed_seven_days"):
            audit_news_cadence([], START, "2027-01-04T18:00:00+05:30")
        with self.assertRaises(ValueError):
            audit_news_cadence([], END, START)

    def test_database_audit_uses_read_only_connection(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "automation.sqlite3"
            with sqlite3.connect(database) as db:
                db.execute("CREATE TABLE news(id TEXT,language TEXT,start_at TEXT,duration_seconds INTEGER,enabled INTEGER)")
                db.executemany("INSERT INTO news VALUES(?,?,?,?,?)", [
                    (x["id"], x["language"], x["start_at"], x["duration_seconds"], int(x["enabled"]))
                    for x in self.expected()
                ])
            before = database.read_bytes()
            report = run_audit(database, START, END)
            self.assertTrue(report["ok"])
            self.assertEqual(database.read_bytes(), before)

    def test_missing_database_returns_no_go_without_creating_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "absent.sqlite3"
            report = run_audit(database, START, END)
            self.assertFalse(report["ok"])
            self.assertFalse(database.exists())

    def test_database_replacement_during_read_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "automation.sqlite3"
            replacement = Path(tmp) / "replacement.sqlite3"
            for path in (database, replacement):
                with sqlite3.connect(path) as db:
                    db.execute("CREATE TABLE news(id TEXT,language TEXT,start_at TEXT,duration_seconds INTEGER,enabled INTEGER)")
                    db.executemany("INSERT INTO news VALUES(?,?,?,?,?)", [
                        (x["id"], x["language"], x["start_at"], x["duration_seconds"], int(x["enabled"]))
                        for x in self.expected()
                    ])
            original_connect = sqlite3.connect
            moved = Path(tmp) / "original.sqlite3"

            def replace_then_connect(*args, **kwargs):
                database.rename(moved)
                replacement.rename(database)
                return original_connect(*args, **kwargs)

            with patch.object(cadence_module.sqlite3, "connect", side_effect=replace_then_connect):
                report = run_audit(database, START, END)
            self.assertFalse(report["ok"])
            self.assertEqual(
                report["error"], "automation_database_changed_during_audit"
            )

    def test_symlink_database_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "real.sqlite3"
            with sqlite3.connect(target) as db:
                db.execute("CREATE TABLE news(id TEXT,language TEXT,start_at TEXT,duration_seconds INTEGER,enabled INTEGER)")
            link = root / "linked.sqlite3"
            link.symlink_to(target)
            report = run_audit(link, START, END)
            self.assertEqual(report["error"], "automation_database_must_be_regular_file")


if __name__ == "__main__":
    unittest.main()
