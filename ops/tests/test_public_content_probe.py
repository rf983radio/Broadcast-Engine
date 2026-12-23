import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from public_content_probe import probe_public_content, _validate_feed, _expected_news_slots


class FakeResponse:
    def __init__(self, payload, status=200, content_type="application/json"):
        self.status = status
        self.headers = {"Content-Type": content_type}
        self.body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")

    def __enter__(self): return self
    def __exit__(self, *args): return False
    def getcode(self): return self.status
    def read(self, size=-1): return self.body[:size]


class FakeOpener:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def feed(kind):
    item = {
        "id": "item-1", "kind": kind, "title": "RF983 test item",
        "start_at": "2026-12-23T09:00:00+05:30",
        "end_at": "2026-12-23T09:10:00+05:30" if kind == "news" else "2026-12-23T10:00:00+05:30",
        "timezone": "Asia/Kolkata",
    }
    if kind == "news":
        item["language"] = "ml"
    return {"items": [item], "range": {
        "from": "2026-12-22T00:00:00+00:00",
        "to": "2026-12-29T00:00:00+00:00",
    }}



def news_feed_for_window(start, end):
    items = []
    for index, slot in enumerate(sorted(_expected_news_slots(start, end))):
        local = datetime.fromisoformat(slot).astimezone(ZoneInfo("Asia/Kolkata"))
        items.append({
            "id": "news-" + str(index), "kind": "news",
            "title": "RF983 Malayalam bulletin",
            "start_at": local.isoformat(),
            "end_at": (local + timedelta(seconds=600)).isoformat(),
            "timezone": "Asia/Kolkata", "language": "ml",
        })
    return {"items": items, "range": {"from": start.isoformat(), "to": end.isoformat()}}


class PublicContentProbeTests(unittest.TestCase):
    def test_duplicate_json_keys_in_public_feeds_fail_closed(self):
        now = datetime(2026, 12, 22, tzinfo=timezone.utc)
        duplicate_documents = (
            b'{"items": [], "items": [], "range": {"from": "2026-12-22T00:00:00+00:00", "to": "2026-12-29T00:00:00+00:00"}}',
            b'{"items": [{"id":"one","id":"two"}], "range": {"from":"2026-12-22T00:00:00+00:00","to":"2026-12-29T00:00:00+00:00"}}',
            b'{"items": [{"id":"one","kind":"news","title":"Bulletin","start_at":"2026-12-22T00:00:00+05:30","end_at":"2026-12-22T00:10:00+05:30","timezone":"Asia/Kolkata","language":"ml","language":"en"}], "range":{"from":"2026-12-22T00:00:00+00:00","to":"2026-12-29T00:00:00+00:00"}}',
        )
        for document in duplicate_documents:
            with self.subTest(document=document):
                opener = FakeOpener([
                    FakeResponse(document),
                    FakeResponse(news_feed_for_window(now, now + timedelta(days=7))),
                ])
                report = probe_public_content(
                    "https://radio.rf983.in", opener_factory=lambda: opener, now=now,
                )
                schedule_json = next(
                    item for item in report["checks"]
                    if item["name"] == "public_schedule_json"
                )
                self.assertFalse(schedule_json["ok"])
                self.assertIn("duplicate", schedule_json["detail"])
                self.assertFalse(report["ok"])

    def test_duplicate_news_json_key_fails_closed_without_echoing_feed(self):
        now = datetime(2026, 12, 22, tzinfo=timezone.utc)
        duplicate_news = b'{"items": [], "range": {"from":"2026-12-22T00:00:00+00:00","to":"2026-12-29T00:00:00+00:00"}, "range":{"from":"2026-12-22T00:00:00+00:00","to":"2026-12-29T00:00:00+00:00"}}'
        opener = FakeOpener([
            FakeResponse(feed("programme")),
            FakeResponse(duplicate_news),
        ])
        report = probe_public_content(
            "https://radio.rf983.in", opener_factory=lambda: opener, now=now,
        )
        news_json = next(
            item for item in report["checks"]
            if item["name"] == "public_malayalam_news_json"
        )
        self.assertFalse(news_json["ok"])
        self.assertNotIn("2026-12-22", str(report))
        self.assertFalse(report["ok"])

    def test_both_public_feeds_pass_and_use_read_only_get(self):
        now = datetime(2026, 12, 22, tzinfo=timezone.utc)
        programme = feed("programme")
        programme["items"][0]["start_at"] = "2026-12-23T09:10:00+05:30"
        programme["items"][0]["end_at"] = "2026-12-23T09:30:00+05:30"
        opener = FakeOpener([
            FakeResponse(programme),
            FakeResponse(news_feed_for_window(now, now + timedelta(days=7))),
        ])
        report = probe_public_content(
            "https://radio.rf983.in", opener_factory=lambda: opener, now=now,
        )
        self.assertTrue(report["ok"])
        self.assertEqual(len(opener.requests), 2)
        self.assertEqual([item[0].get_method() for item in opener.requests], ["GET", "GET"])
        self.assertIn("/api/public/schedule?", opener.requests[0][0].full_url)
        self.assertIn("/api/public/news?", opener.requests[1][0].full_url)
        self.assertTrue(all(item[1] == 10.0 for item in opener.requests))

    def test_public_probe_rejects_programme_overlapping_malayalam_news(self):
        now = datetime(2026, 12, 22, tzinfo=timezone.utc)
        programme = feed("programme")
        programme["items"][0]["start_at"] = "2026-12-23T09:05:00+05:30"
        programme["items"][0]["end_at"] = "2026-12-23T10:00:00+05:30"
        news = news_feed_for_window(now, now + timedelta(days=7))
        overlapping = next(item for item in news["items"]
                           if item["start_at"] == "2026-12-23T09:00:00+05:30")
        opener = FakeOpener([FakeResponse(programme), FakeResponse(news)])
        report = probe_public_content(
            "https://radio.rf983.in", opener_factory=lambda: opener, now=now,
        )
        overlap_check = next(item for item in report["checks"]
                             if item["name"] == "public_schedule_news_overlap")
        self.assertFalse(overlap_check["ok"])
        self.assertIn("overlaps", overlap_check["detail"])
        self.assertEqual(report["decision"], "NO_GO")

    def test_public_probe_accepts_non_overlapping_programme_and_news(self):
        now = datetime(2026, 12, 22, tzinfo=timezone.utc)
        programme = feed("programme")
        programme["items"][0]["start_at"] = "2026-12-23T09:10:00+05:30"
        programme["items"][0]["end_at"] = "2026-12-23T09:30:00+05:30"
        news = news_feed_for_window(now, now + timedelta(days=7))
        opener = FakeOpener([FakeResponse(programme), FakeResponse(news)])
        report = probe_public_content(
            "https://radio.rf983.in", opener_factory=lambda: opener, now=now,
        )
        overlap_check = next(item for item in report["checks"]
                             if item["name"] == "public_schedule_news_overlap")
        self.assertTrue(overlap_check["ok"], overlap_check["detail"])

    def test_empty_feeds_are_valid_and_do_not_invent_content(self):
        empty = {"items": [], "range": feed("programme")["range"]}
        self.assertTrue(_validate_feed(empty, "programme")[0])
        self.assertTrue(_validate_feed({"items": [], "range": empty["range"]}, "news")[0])


    def test_public_news_requires_every_half_hour_slot_in_requested_window(self):
        start = datetime(2026, 12, 22, tzinfo=timezone.utc)
        end = start + timedelta(days=7)
        payload = news_feed_for_window(start, end)
        self.assertTrue(_validate_feed(payload, "news", start, end)[0])
        payload["items"].pop(10)
        valid, detail = _validate_feed(payload, "news", start, end)
        self.assertFalse(valid)
        self.assertIn("missing", detail)

    def test_public_news_rejects_two_bulletins_for_the_same_half_hour_slot(self):
        start = datetime(2026, 12, 22, tzinfo=timezone.utc)
        end = start + timedelta(days=7)
        payload = news_feed_for_window(start, end)
        duplicate = dict(payload["items"][0])
        duplicate["id"] = "different-id-same-slot"
        payload["items"].append(duplicate)
        valid, detail = _validate_feed(payload, "news", start, end)
        self.assertFalse(valid)
        self.assertIn("more than one", detail)

    def test_expected_news_slots_reject_naive_or_reversed_windows(self):
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            _expected_news_slots(datetime(2026, 12, 22), datetime(2026, 12, 23))
        with self.assertRaisesRegex(ValueError, "after"):
            _expected_news_slots(
                datetime(2026, 12, 23, tzinfo=timezone.utc),
                datetime(2026, 12, 22, tzinfo=timezone.utc),
            )

    def test_public_news_requires_exact_ten_minute_bulletins(self):
        payload = feed("news")
        payload["items"][0]["end_at"] = "2026-12-23T09:11:00+05:30"
        self.assertFalse(_validate_feed(payload, "news")[0])

    def test_public_news_requires_station_timezone_and_half_hour_start(self):
        payload = feed("news")
        payload["items"][0]["timezone"] = "UTC"
        self.assertFalse(_validate_feed(payload, "news")[0])
        payload = feed("news")
        payload["items"][0]["start_at"] = "2026-12-23T09:15:00+05:30"
        payload["items"][0]["end_at"] = "2026-12-23T09:25:00+05:30"
        self.assertFalse(_validate_feed(payload, "news")[0])

    def test_rejects_private_fields_and_unexpected_feed_keys(self):
        payload = feed("programme")
        payload["items"][0]["media_path"] = "/private/audio.mp3"
        self.assertFalse(_validate_feed(payload, "programme")[0])
        payload = feed("programme")
        payload["debug"] = "private"
        self.assertFalse(_validate_feed(payload, "programme")[0])

    def test_rejects_duplicate_ids_wrong_kind_and_non_malayalam_news(self):
        payload = feed("programme")
        payload["items"].append(dict(payload["items"][0]))
        self.assertFalse(_validate_feed(payload, "programme")[0])
        payload = feed("news")
        payload["items"][0]["language"] = "en"
        self.assertFalse(_validate_feed(payload, "news")[0])
        payload = feed("programme")
        payload["items"][0]["kind"] = "news"
        self.assertFalse(_validate_feed(payload, "programme")[0])


    def test_recurring_programme_may_repeat_identifier_at_distinct_times(self):
        payload = feed("programme")
        second = dict(payload["items"][0])
        second["start_at"] = "2026-12-24T09:00:00+05:30"
        second["end_at"] = "2026-12-24T10:00:00+05:30"
        payload["items"].append(second)
        self.assertTrue(_validate_feed(payload, "programme")[0])

    def test_rejects_naive_or_reversed_timestamps(self):
        payload = feed("programme")
        payload["items"][0]["start_at"] = "2026-12-23T09:00:00"
        self.assertFalse(_validate_feed(payload, "programme")[0])
        payload = feed("programme")
        payload["items"][0]["end_at"] = payload["items"][0]["start_at"]
        self.assertFalse(_validate_feed(payload, "programme")[0])
        payload = feed("programme")
        payload["range"]["to"] = payload["range"]["from"]
        self.assertFalse(_validate_feed(payload, "programme")[0])

    def test_rejects_feed_range_that_does_not_cover_requested_window(self):
        payload = feed("programme")
        payload["range"]["from"] = "2026-12-23T00:00:00+00:00"
        self.assertFalse(_validate_feed(
            payload, "programme",
            datetime(2026, 12, 22, tzinfo=timezone.utc),
            datetime(2026, 12, 29, tzinfo=timezone.utc),
        )[0])
        payload = feed("news")
        payload["range"]["to"] = "2026-12-28T00:00:00+00:00"
        self.assertFalse(_validate_feed(
            payload, "news",
            datetime(2026, 12, 22, tzinfo=timezone.utc),
            datetime(2026, 12, 29, tzinfo=timezone.utc),
        )[0])

    def test_accepts_schedule_items_overlapping_both_window_boundaries(self):
        payload = feed("programme")
        payload["items"][0]["start_at"] = "2026-12-22T05:00:00+05:30"
        payload["items"][0]["end_at"] = "2026-12-22T06:30:00+05:30"
        self.assertTrue(_validate_feed(
            payload, "programme",
            datetime(2026, 12, 22, tzinfo=timezone.utc),
            datetime(2026, 12, 29, tzinfo=timezone.utc),
        )[0])
        payload = feed("programme")
        payload["items"][0]["start_at"] = "2026-12-29T05:00:00+05:30"
        payload["items"][0]["end_at"] = "2026-12-29T06:30:00+05:30"
        self.assertTrue(_validate_feed(
            payload, "programme",
            datetime(2026, 12, 22, tzinfo=timezone.utc),
            datetime(2026, 12, 29, tzinfo=timezone.utc),
        )[0])

    def test_rejects_schedule_items_that_do_not_overlap_the_window(self):
        payload = feed("programme")
        payload["items"][0]["start_at"] = "2026-12-21T04:00:00+05:30"
        payload["items"][0]["end_at"] = "2026-12-21T05:00:00+05:30"
        self.assertFalse(_validate_feed(
            payload, "programme",
            datetime(2026, 12, 22, tzinfo=timezone.utc),
            datetime(2026, 12, 29, tzinfo=timezone.utc),
        )[0])

    def test_rejects_items_outside_declared_range_and_invalid_iana_zone(self):
        payload = feed("programme")
        payload["items"][0]["start_at"] = "2026-12-30T09:00:00+05:30"
        payload["items"][0]["end_at"] = "2026-12-30T10:00:00+05:30"
        self.assertFalse(_validate_feed(payload, "programme")[0])
        payload = feed("programme")
        payload["items"][0]["timezone"] = "Not/A_Real_Zone"
        self.assertFalse(_validate_feed(payload, "programme")[0])
        payload = feed("programme")
        payload["items"][0]["timezone"] = None
        self.assertFalse(_validate_feed(payload, "programme")[0])
        payload = feed("programme")
        payload["items"][0]["timezone"] = ""
        self.assertFalse(_validate_feed(payload, "programme")[0])

    def test_rejects_timestamp_offsets_that_conflict_with_iana_timezone(self):
        payload = feed("programme")
        payload["items"][0]["timezone"] = "America/New_York"
        self.assertFalse(_validate_feed(payload, "programme")[0])

    def test_duplicate_occurrences_are_compared_as_utc_instants(self):
        payload = feed("programme")
        duplicate = dict(payload["items"][0])
        duplicate["start_at"] = "2026-12-23T03:30:00Z"
        duplicate["end_at"] = "2026-12-23T04:30:00Z"
        payload["items"].append(duplicate)
        self.assertFalse(_validate_feed(payload, "programme")[0])

    def test_rejects_private_and_local_api_hosts(self):
        for value in (
            "https://127.0.0.1", "https://10.0.0.5",
            "https://localhost", "https://radio.internal",
            "https://radio.local",
        ):
            with self.subTest(value=value):
                self.assertFalse(probe_public_content(value)["ok"])

    def test_wrong_content_type_and_http_failure_fail_closed(self):
        opener = FakeOpener([
            FakeResponse(feed("programme"), content_type="text/html"),
            FakeResponse(feed("news"), status=503),
        ])
        report = probe_public_content("https://radio.rf983.in", opener_factory=lambda: opener)
        self.assertFalse(report["ok"])
        self.assertTrue(any(not item["ok"] for item in report["checks"]))

    def test_invalid_origin_and_naive_probe_clock_fail_closed(self):
        for value in ("http://radio.rf983.in", "https://radio.rf983.in/api",
                      "https://user:pass@radio.rf983.in", "https://radio.rf983.in:8443"):
            self.assertFalse(probe_public_content(value)["ok"])
        self.assertFalse(probe_public_content(
            "https://radio.rf983.in",
            now=datetime(2026, 12, 22),
        )["ok"])


if __name__ == "__main__":
    unittest.main()
