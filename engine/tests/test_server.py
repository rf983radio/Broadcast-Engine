import json
from contextlib import redirect_stderr
from io import StringIO
import os
import stat
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

class EngineApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ["RF983_DATA_DIR"] = cls.tmp.name
        os.environ["RF983_OPERATOR_TOKEN"] = "test-token"
        os.environ["RF983_HOST"] = "127.0.0.1"
        os.environ["RF983_PORT"] = "18783"
        media = Path(cls.tmp.name) / "media"
        media.mkdir()
        (media / "fixture.mp3").write_bytes(b"fake-audio-fixture")
        os.environ["RF983_MEDIA_ROOT"] = str(media)
        os.environ["RF983_AUTOMATION_DB"] = str(Path(cls.tmp.name) / "automation.sqlite3")
        os.environ["RF983_PLAYOUT_STATUS_FILE"] = str(Path(cls.tmp.name) / "playout-status.json")
        os.environ["RF983_HEALTH_DB"] = str(Path(cls.tmp.name) / "health.sqlite3")
        os.environ["RF983_PUBLIC_STREAM_URL"] = ""
        os.environ["RF983_PUBLIC_WEB_ORIGINS"] = "https://radio.example.test,https://www.radio.example.test"
        os.environ["RF983_CORS_ORIGIN"] = ""
        os.environ["RF983_MONITOR_REPORT_FILE"] = str(Path(cls.tmp.name) / "monitor-report.json")
        os.environ["RF983_WATCHDOG_STATUS_FILE"] = str(Path(cls.tmp.name) / "watchdog-status.json")
        os.environ["RF983_WATCHDOG_EVENTS_FILE"] = str(Path(cls.tmp.name) / "watchdog-events.jsonl")
        os.environ["RF983_LISTENER_DB"] = str(Path(cls.tmp.name) / "listener-intelligence.sqlite3")
        import server
        cls.server_module = server
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 18783), server.Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = "http://127.0.0.1:18783"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.tmp.cleanup()

    def request(self, path, method="GET", payload=None, auth=True):
        data = None if payload is None else json.dumps(payload).encode()
        headers = {"Authorization": "Bearer test-token"} if auth else {}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urlopen(req) as response:
                return response.status, json.loads(response.read())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_unified_incident_timeline_is_authenticated_and_correlates_sources(self):
        self.assertEqual(self.request("/api/v2/incident-timeline", auth=False)[0], 401)
        from datetime import datetime, timezone
        stamp = datetime.now(timezone.utc).isoformat()
        monitor = Path(os.environ["RF983_MONITOR_REPORT_FILE"])
        monitor.write_text(json.dumps({
            "ok": False, "status": "degraded", "checked_at": stamp,
            "checks": [
                {"name": "runtime_heartbeat", "ok": True},
                {"name": "control_api", "ok": True},
                {"name": "public_stream", "ok": False},
            ],
            "history": [{"event": "incident_opened", "status": "degraded",
                         "at": stamp, "occurrences": 2}],
        }), encoding="utf-8")
        events = Path(os.environ["RF983_WATCHDOG_EVENTS_FILE"])
        events.write_text(json.dumps({
            "event": "state_changed", "from": "healthy", "to": "degraded",
            "at": stamp, "reason": "listener timeout at https://secret.example/private",
        }) + "\n", encoding="utf-8")
        code, report = self.request("/api/v2/incident-timeline?limit=10")
        self.assertEqual(code, 200)
        self.assertEqual(report["schema_version"], 1)
        self.assertTrue(report["summary"]["sources"]["independent_monitor"])
        self.assertTrue(report["summary"]["sources"]["public_audio_watchdog"])
        sources = {item["source"] for item in report["items"]}
        self.assertIn("independent_monitor", sources)
        self.assertIn("public_audio_watchdog", sources)
        self.assertNotIn("secret.example", json.dumps(report))
        self.assertEqual(self.request("/api/v2/incident-timeline?limit=0")[0], 400)

    def test_listener_summary_api_is_authenticated_and_bounded(self):
        self.assertEqual(self.request("/api/v2/listeners/summary", auth=False)[0], 401)
        status, empty = self.request("/api/v2/listeners/summary")
        self.assertEqual(status, 200)
        self.assertFalse(empty["available"])
        from datetime import datetime, timezone
        from listener_intelligence import ListenerStore
        ListenerStore(os.environ["RF983_LISTENER_DB"]).record(6, datetime.now(timezone.utc))
        status, report = self.request("/api/v2/listeners/summary?hours=24")
        self.assertEqual(status, 200)
        self.assertEqual(report["current_listeners"], 6)
        self.assertFalse(report["privacy"]["stores_ip_addresses"])
        self.assertEqual(self.request("/api/v2/listeners/summary?hours=721")[0], 400)

    def test_watchdog_api_requires_auth_and_missing_report_is_unavailable(self):
        self.assertEqual(self.request("/api/v2/watchdog/status", auth=False)[0], 401)
        self.assertEqual(self.request("/api/v2/watchdog/events?limit=20", auth=False)[0], 401)
        status, payload = self.request("/api/v2/watchdog/status")
        self.assertEqual(status, 200)
        self.assertFalse(payload["available"])
        self.assertEqual(payload["state"], "unknown")
        status, events = self.request("/api/v2/watchdog/events?limit=20")
        self.assertEqual(status, 200)
        self.assertFalse(events["available"])
        self.assertEqual(events["items"], [])

    def test_operator_studio_is_served_with_security_headers(self):
        with urlopen(self.base + "/operator") as response:
            page = response.read().decode("utf-8")
            self.assertEqual(response.status, 200)
            self.assertIn("OPERATOR STUDIO", page)
            self.assertIn("livebar", page)
            self.assertIn("/api/v2/playout/status", page)
            self.assertIn("Independent broadcast monitor", page)
            self.assertIn("Unified incident timeline", page)
            self.assertIn("/api/v2/incident-timeline?limit=50", page)
            self.assertIn("/api/v2/monitor/status", page)
            self.assertIn("Continuous public-stream watchdog", page)
            self.assertIn("/api/v2/watchdog/status", page)
            self.assertIn("Content-Security-Policy", response.headers)
            self.assertEqual(response.headers.get("Cache-Control"), "no-store")
            self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(response.headers.get("X-Frame-Options"), "DENY")

    def test_operator_api_endpoint_validation_precedes_authenticated_requests(self):
        with urlopen(self.base + "/operator") as response:
            page = response.read().decode("utf-8")
        self.assertIn("function validateApiBase(value)", page)
        self.assertIn("parsed.username||parsed.password", page)
        self.assertIn("parsed.search||parsed.hash", page)
        self.assertIn("Use HTTPS for non-local API addresses.", page)
        self.assertIn("function confirmApiOrigin(apiBase)", page)
        self.assertIn("target.origin===location.origin", page)
        self.assertIn("window.confirm(", page)
        self.assertIn("target.origin", page)
        self.assertIn('base=validateApiBase($("base").value.trim())', page)
        connect_handler = page[page.index('$("connect").onclick='):]
        validate_at = connect_handler.index('base=validateApiBase($("base").value.trim())')
        confirm_at = connect_handler.index("if(!confirmApiOrigin(base))")
        authenticated_at = connect_handler.index("await refresh();")
        self.assertLess(validate_at, confirm_at)
        self.assertLess(confirm_at, authenticated_at)
        self.assertIn('token="";status("Connection cancelled; API origin was not trusted.",true);return;', connect_handler)

    def test_health_and_metadata(self):
        status, health = self.request("/health")
        self.assertEqual(status, 200)
        self.assertEqual(health["audio_pipeline"], "not_connected")
        self.assertEqual(self.request("/api/now-playing")[0], 200)

    def test_operator_auth_required(self):
        status, _ = self.request("/api/playlists", "POST", {"name": "Test"}, auth=False)
        self.assertEqual(status, 401)

    def test_operator_json_body_requires_json_content_type(self):
        data = json.dumps({"name": "Rejected"}).encode()
        req = Request(self.base + "/api/playlists", data=data, method="POST",
                      headers={"Authorization": "Bearer test-token", "Content-Type": "text/plain"})
        try:
            urlopen(req)
            self.fail("expected HTTP 400")
        except HTTPError as exc:
            self.assertEqual(exc.code, 400)
            self.assertIn("application/json", json.loads(exc.read())["error"])

    def test_operator_rate_limit_returns_retry_after(self):
        from request_guard import RequestRateLimiter
        original = self.server_module._OPERATOR_LIMITER
        self.server_module._OPERATOR_LIMITER = RequestRateLimiter(limit=2, window_seconds=60)
        try:
            self.assertEqual(self.request("/api/v2/monitor/status")[0], 200)
            self.assertEqual(self.request("/api/v2/monitor/status")[0], 200)
            code, payload = self.request("/api/v2/monitor/status")
            self.assertEqual(code, 429)
            self.assertGreaterEqual(payload["retry_after"], 1)
        finally:
            self.server_module._OPERATOR_LIMITER = original

    def test_playlist_create_and_persist(self):
        status, result = self.request("/api/playlists", "POST", {"name": "World Mix", "track_ids": []})
        self.assertEqual(status, 201)
        self.assertEqual(result["item"]["name"], "World Mix")
        self.assertEqual(self.request("/api/playlists")[1]["items"][0]["name"], "World Mix")

    def test_invalid_playlist_track_ids_rejected(self):
        status, _ = self.request("/api/playlists", "POST", {"name": "Bad", "track_ids": "not-list"})
        self.assertEqual(status, 400)

    def test_v2_automation_routes_require_authentication(self):
        status, _ = self.request("/api/v2/tracks", auth=False)
        self.assertEqual(status, 401)

    def test_public_live_status_endpoint_and_health(self):
        from playout_status import RuntimeStatus
        status_file = Path(os.environ["RF983_PLAYOUT_STATUS_FILE"])
        RuntimeStatus(status_file).update(
            "playing", item_id="public-track-1", title="Public Test Song", kind="music",
            artist="RF983 Artist", language="en", programme="Evening Mix",
            started_at="2026-12-20T18:00:00+05:30"
        )
        code, payload = self.request("/api/live")
        self.assertEqual(code, 200)
        self.assertEqual(payload["status"], "playing")
        self.assertEqual(payload["title"], "Public Test Song")
        self.assertEqual(payload["item_id"], "public-track-1")
        self.assertFalse(payload["stale"])
        self.assertEqual(set(payload), {
            "status", "title", "kind", "item_id", "updated_at", "stale",
            "listener_status", "listener_verified", "listener_checked_at",
        })
        from datetime import datetime
        self.assertIsInstance(payload["updated_at"], str)
        self.assertIsNotNone(datetime.fromisoformat(payload["updated_at"].replace("Z", "+00:00")).tzinfo)
        self.assertIsInstance(payload["listener_status"], str)
        self.assertIsInstance(payload["listener_verified"], bool)
        self.assertNotIn("error", payload)
        legacy_now = self.request("/api/now-playing")[1]
        self.assertEqual(legacy_now["title"], "Public Test Song")
        self.assertEqual(legacy_now["artist"], "RF983 Artist")
        public_code, public_now = self.request("/api/public/now-playing")
        self.assertEqual(public_code, 200)
        self.assertEqual(public_now["title"], "Public Test Song")
        self.assertEqual(public_now["artist"], "RF983 Artist")
        self.assertEqual(public_now["programme"], "Evening Mix")
        self.assertFalse(public_now["stale"])
        anonymous_code, anonymous_now = self.request("/api/public/now-playing", auth=False)
        self.assertEqual(anonymous_code, 200)
        self.assertEqual(anonymous_now["status"], "playing")
        health_code, health = self.request("/health")
        self.assertEqual(health_code, 200)
        self.assertEqual(health["audio_pipeline"], "connected")
        self.assertEqual(health["live_status"], "playing")

    def test_public_live_status_requires_fresh_listener_audio_decode(self):
        from datetime import datetime, timedelta, timezone
        status_file = Path(os.environ["RF983_WATCHDOG_STATUS_FILE"])
        now = datetime.now(timezone.utc)
        status_file.write_text(json.dumps({
            "state": "healthy",
            "updated_at": now.isoformat(),
            "last_checked_at": now.isoformat(),
            "last_probe": {
                "ok": True, "audio_decoded": True, "decoded_seconds": 8,
                "stream_url": "https://secret.example/private-mount"
            },
            "private_url": "https://secret.example/source"
        }), encoding="utf-8")
        code, payload = self.request("/api/live")
        self.assertEqual(code, 200)
        self.assertEqual(payload["listener_status"], "healthy")
        self.assertTrue(payload["listener_verified"])
        self.assertEqual(payload["listener_checked_at"], now.isoformat())
        self.assertNotIn("secret.example", json.dumps(payload))

        stale = (now - timedelta(minutes=10)).isoformat()
        status_file.write_text(json.dumps({
            "state": "healthy", "updated_at": stale, "last_checked_at": stale,
            "last_probe": {"ok": True, "audio_decoded": True}
        }), encoding="utf-8")
        _, payload = self.request("/api/live")
        self.assertEqual(payload["listener_status"], "stale")
        self.assertFalse(payload["listener_verified"])

        status_file.unlink()
        _, payload = self.request("/api/live")
        self.assertEqual(payload["listener_status"], "unknown")
        self.assertFalse(payload["listener_verified"])

    def test_public_cors_is_exact_origin_allowlisted_and_read_only(self):
        allowed = Request(self.base + "/api/live", headers={"Origin": "https://radio.example.test"})
        with urlopen(allowed) as response:
            self.assertEqual(response.headers.get("Access-Control-Allow-Origin"), "https://radio.example.test")
            self.assertIn("Origin", response.headers.get("Vary", ""))

        denied = Request(self.base + "/api/live", headers={"Origin": "https://attacker.example"})
        with urlopen(denied) as response:
            self.assertIsNone(response.headers.get("Access-Control-Allow-Origin"))

        public_feed = Request(self.base + "/api/public/now-playing",
                              headers={"Origin": "https://www.radio.example.test"})
        with urlopen(public_feed) as response:
            self.assertEqual(response.headers.get("Access-Control-Allow-Origin"),
                             "https://www.radio.example.test")

        operator = Request(self.base + "/api/v2/playout/status",
                           headers={"Origin": "https://radio.example.test",
                                    "Authorization": "Bearer test-token"})
        with urlopen(operator) as response:
            self.assertIsNone(response.headers.get("Access-Control-Allow-Origin"))

    def test_cors_preflight_allows_only_public_get_routes(self):
        allowed = Request(self.base + "/api/live",
                          headers={"Origin": "https://radio.example.test",
                                   "Access-Control-Request-Method": "GET"},
                          method="OPTIONS")
        with urlopen(allowed) as response:
            self.assertEqual(response.status, 204)
            self.assertEqual(response.headers.get("Access-Control-Allow-Methods"), "GET, OPTIONS")
            self.assertEqual(response.headers.get("Access-Control-Allow-Headers"), "Accept")

        denied = Request(self.base + "/api/v2/playout/commands",
                         headers={"Origin": "https://radio.example.test",
                                  "Access-Control-Request-Method": "POST"},
                         method="OPTIONS")
        with self.assertRaises(HTTPError) as error:
            urlopen(denied)
        self.assertEqual(error.exception.code, 403)

        unlisted = Request(self.base + "/api/public/news",
                           headers={"Origin": "https://attacker.example"},
                           method="OPTIONS")
        with self.assertRaises(HTTPError) as error:
            urlopen(unlisted)
        self.assertEqual(error.exception.code, 403)

    def test_public_stream_probe_requires_operator_auth_and_configuration(self):
        self.assertEqual(self.request("/api/v2/stream/probe", auth=False)[0], 401)
        status, payload = self.request("/api/v2/stream/probe")
        self.assertEqual(status, 503)
        self.assertFalse(payload["ok"])
        self.assertIn("not configured", payload["message"])
    def test_authenticated_playout_status_endpoint(self):
        status_file = Path(os.environ["RF983_PLAYOUT_STATUS_FILE"])
        status_file.write_text(json.dumps({
            "state": "playing", "updated_at": "2026-12-20T10:00:00+00:00",
            "item_id": "track-1", "title": "Fixture Song", "kind": "music",
            "restart_count": 0
        }), encoding="utf-8")
        code, payload = self.request("/api/v2/playout/status")
        self.assertEqual(code, 200)
        self.assertEqual(payload["state"], "playing")
        self.assertEqual(payload["item_id"], "track-1")
        self.assertEqual(self.request("/api/v2/playout/status", auth=False)[0], 401)

    def test_v2_track_playlist_and_preview(self):
        status, track = self.request("/api/v2/tracks", "POST", {
            "title": "Fixture Song", "artist": "RF983 Test", "language": "en",
            "category": "pop", "path": "fixture.mp3", "duration_seconds": 180
        })
        self.assertEqual(status, 201)
        playlist_status, playlist = self.request("/api/v2/playlists", "POST", {
            "name": "API Test Playlist", "track_ids": [track["item"]["id"]]
        })
        self.assertEqual(playlist_status, 201)
        preview_status, preview = self.request(
            "/api/v2/automation/next?playlist_id=" + playlist["id"] + "&cooldown_tracks=0"
        )
        self.assertEqual(preview_status, 200)
        self.assertEqual(preview["decision"]["item_id"], track["item"]["id"])

    def test_news_is_marked_malayalam(self):
        status, result = self.request("/api/news", "POST", {
            "title": "വാർത്ത", "media_path": "news/item.mp3", "scheduled_at": "2026-12-20T18:00:00+05:30"
        })
        self.assertEqual(status, 201)
        self.assertEqual(result["item"]["language"], "ml")

    def test_v2_schedule_report_and_conflict_detection(self):
        first = self.request("/api/v2/programmes", "POST", {
            "title": "Morning", "start_at": "2026-12-20T09:00:00+05:30",
            "end_at": "2026-12-20T11:00:00+05:30", "timezone": "Asia/Kolkata"
        })
        second = self.request("/api/v2/programmes", "POST", {
            "title": "Special", "start_at": "2026-12-20T10:00:00+05:30",
            "end_at": "2026-12-20T12:00:00+05:30", "timezone": "Asia/Kolkata"
        })
        self.assertEqual(first[0], 201)
        self.assertEqual(second[0], 201)
        status, report = self.request(
            "/api/v2/schedule?from=2026-12-20T08:00:00%2B05:30&to=2026-12-20T13:00:00%2B05:30"
        )
        self.assertEqual(status, 200)
        self.assertEqual(report["counts"]["conflicts"], 1)
        self.assertEqual(self.request("/api/v2/playlists")[0], 200)
        self.assertEqual(self.request("/api/v2/programmes")[0], 200)
        self.assertEqual(self.request("/api/v2/news")[0], 200)

    def test_recurring_programme_api_expansion_update_and_delete(self):
        status, created = self.request("/api/v2/recurring-programmes", "POST", {
            "title": "Weekly Malayalam Hour", "weekday": 0,
            "start_time": "08:00", "end_time": "09:00",
            "timezone": "Asia/Kolkata", "effective_from": "2026-12-01",
            "effective_until": "2027-01-31"
        })
        self.assertEqual(status, 201)
        item_id = created["item"]["id"]
        status, report = self.request(
            "/api/v2/recurring-programmes/occurrences?from=2026-12-20T00:00:00%2B05:30&to=2026-12-22T00:00:00%2B05:30"
        )
        self.assertEqual(status, 200)
        self.assertEqual(report["counts"]["occurrences"], 1)
        status, updated = self.request(
            "/api/v2/recurring-programmes/" + item_id, "PATCH", {"title": "Updated Weekly Hour"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["item"]["title"], "Updated Weekly Hour")
        self.assertEqual(self.request("/api/v2/audit")[0], 200)
        status, deleted = self.request("/api/v2/recurring-programmes/" + item_id, "DELETE")
        self.assertEqual(status, 200)
        self.assertTrue(deleted["deleted"])

    def test_v2_operator_crud_and_audit(self):
        status, created = self.request("/api/v2/tracks", "POST", {
            "title": "CRUD Track", "artist": "RF983", "language": "ml",
            "category": "film", "path": "fixture.mp3", "duration_seconds": 200
        })
        self.assertEqual(status, 201)
        track_id = created["item"]["id"]
        status, updated = self.request(
            "/api/v2/tracks/" + track_id, "PUT", {"title": "Renamed Track", "enabled": False}
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["item"]["title"], "Renamed Track")
        self.assertFalse(updated["item"]["enabled"])
        self.assertEqual(self.request("/api/v2/audit")[0], 200)
        patch_status, patched = self.request(
            "/api/v2/tracks/" + track_id, "PATCH", {"title": "Patched Track"}
        )
        self.assertEqual(patch_status, 200)
        self.assertEqual(patched["item"]["title"], "Patched Track")
        self.assertEqual(self.request("/api/v2/audit")[0], 200)
        status, deleted = self.request("/api/v2/tracks/" + track_id, "DELETE")
        self.assertEqual(status, 200)
        self.assertTrue(deleted["deleted"])

    def test_v2_put_and_delete_require_operator_auth(self):
        status, _ = self.request("/api/v2/tracks/not-real", "PUT", {"title": "x"}, auth=False)
        self.assertEqual(status, 401)
        status, _ = self.request("/api/v2/tracks/not-real", "DELETE", auth=False)
        self.assertEqual(status, 401)

    def test_playout_commands_require_auth_and_target_live_track(self):
        from playout_status import RuntimeStatus
        status_path = Path(os.environ["RF983_PLAYOUT_STATUS_FILE"])
        RuntimeStatus(status_path).update("playing", item_id="live-track-1", title="Live Song")
        self.assertEqual(self.request("/api/v2/playout/commands", "POST", {"action": "skip"}, auth=False)[0], 401)
        code, queued = self.request("/api/v2/playout/commands", "POST", {"action": "skip"})
        self.assertEqual(code, 202)
        self.assertEqual(queued["target_item_id"], "live-track-1")
        self.assertEqual(self.request("/api/v2/playout/commands", "POST", {"action": "pause"})[0], 400)
        self.assertEqual(self.request("/api/v2/playout/commands/latest", auth=False)[0], 401)
        self.assertEqual(self.request("/api/v2/playout/commands/latest")[0], 200)

    def test_monitor_api_requires_auth_and_returns_unavailable(self):
        self.assertEqual(self.request("/api/v2/monitor/status", auth=False)[0], 401)
        status, payload = self.request("/api/v2/monitor/status")
        self.assertEqual(status, 200)
        self.assertFalse(payload["available"])
        self.assertEqual(self.request("/api/v2/monitor/history?limit=20")[0], 200)

    def test_audit_integrity_endpoint_requires_auth_and_reports_chain(self):
        self.assertEqual(self.request("/api/v2/audit/verify", auth=False)[0], 401)
        code, report = self.request("/api/v2/audit/verify")
        self.assertEqual(code, 200)
        self.assertTrue(report["valid"])
        self.assertGreaterEqual(report["entries"], 0)

    def test_create_routes_are_recorded_in_operator_audit(self):
        media = Path(os.environ["RF983_MEDIA_ROOT"]) / "audit-fixture.mp3"
        media.write_bytes(b"unique-audit-fixture")
        code, track = self.request("/api/v2/tracks", "POST", {
            "title": "Audited Track", "artist": "RF983", "language": "en",
            "category": "pop", "path": "audit-fixture.mp3", "duration_seconds": 180
        })
        self.assertEqual(code, 201)
        code, report = self.request("/api/v2/audit")
        self.assertEqual(code, 200)
        self.assertTrue(any(x["action"] == "create" and x["resource"] == "track"
                            and x["resource_id"] == track["item"]["id"] for x in report["items"]))

    def test_audit_integrity_failure_blocks_operator_mutations(self):
        from automation import AutomationStore
        from automation_api import dispatch
        from audit_integrity import append_audit
        with tempfile.TemporaryDirectory() as root:
            media = Path(root) / "media"; media.mkdir()
            isolated = AutomationStore(Path(root) / "audit.sqlite3", media)
            append_audit(isolated, action="seed", resource="test", resource_id="1", details={})
            with isolated._connect() as db:
                db.execute("INSERT INTO operator_audit(at,action,resource,resource_id,details_json) VALUES(?,?,?,?,?)",
                           ("2026-12-20T00:00:00+00:00", "tampered", "track", "forged", "{}"))
            import automation_api
            previous = automation_api.STORE
            automation_api.STORE = isolated
            try:
                code, payload = dispatch("POST", "/api/v2/recurring-programmes", {
                    "title": "Must not be created", "weekday": 0, "start_time": "08:00",
                    "end_time": "09:00", "timezone": "Asia/Kolkata",
                    "effective_from": "2026-12-20", "effective_until": "2026-12-27"
                })
            finally:
                automation_api.STORE = previous
            self.assertEqual(code, 503)
            self.assertIn("integrity", payload["error"])

    def test_unified_schedule_analysis_endpoint_correlates_all_schedule_types(self):
        self.assertEqual(self.request("/api/v2/schedule/analysis", auth=False)[0], 401)
        self.assertEqual(self.request("/api/v2/programmes", "POST", {
            "title": "Unified Sunday Show", "start_at": "2026-12-27T09:00:00+05:30",
            "end_at": "2026-12-27T11:00:00+05:30", "timezone": "Asia/Kolkata"
        })[0], 201)
        self.assertEqual(self.request("/api/v2/recurring-programmes", "POST", {
            "title": "Unified Weekly Hour", "weekday": 6, "start_time": "10:00",
            "end_time": "11:00", "timezone": "Asia/Kolkata",
            "effective_from": "2026-12-01", "effective_until": "2027-01-31"
        })[0], 201)
        news_status, first_news = self.request("/api/v2/news", "POST", {
            "news_id": "part5-news-001",
            "title": "Unified Bulletin A", "path": "fixture.mp3",
            "start_at": "2026-12-27T10:00:00+05:30", "duration_seconds": 600,
            "language": "ml"
        })
        self.assertEqual(news_status, 201)
        self.assertEqual(first_news["id"], "part5-news-001")
        self.assertEqual(self.request("/api/v2/news", "POST", {
            "title": "Unified Bulletin B", "path": "fixture.mp3",
            "start_at": "2026-12-27T10:30:00+05:30", "duration_seconds": 600,
            "language": "ml"
        })[0], 201)
        code, report = self.request(
            "/api/v2/schedule/analysis?from=2026-12-27T00:00:00%2B05:30&to=2026-12-28T00:00:00%2B05:30")
        self.assertEqual(code, 200)
        self.assertEqual(report["counts"]["programmes"], 1)
        self.assertEqual(report["counts"]["recurring_occurrences"], 1)
        self.assertEqual(report["counts"]["news_bulletins"], 2)
        self.assertFalse(any(x["type"] == "overlapping_news_bulletins" for x in report["conflicts"]))
        self.assertTrue(report["notices"])
        self.assertNotIn("fixture.mp3", json.dumps(report))



    def test_request_logging_redacts_query_string_values(self):
        captured = StringIO()
        with redirect_stderr(captured):
            status, _payload = self.request(
                "/api/v2/monitor/status?access_token=do-not-log-this-value"
            )
        self.assertEqual(status, 200)
        output = captured.getvalue()
        self.assertIn("/api/v2/monitor/status", output)
        self.assertNotIn("do-not-log-this-value", output)
        self.assertNotIn("access_token=", output)


    def test_state_loader_rejects_symlinked_state_file(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            data_dir = base / "data"
            data_dir.mkdir(mode=0o700)
            outside = base / "outside.json"
            outside.write_text(json.dumps({"operator_token": "must-not-be-read"}), encoding="utf-8")
            state_file = data_dir / "state.json"
            state_file.symlink_to(outside)
            previous_dir, previous_file = self.server_module.DATA_DIR, self.server_module.DATA_FILE
            self.server_module.DATA_DIR, self.server_module.DATA_FILE = data_dir, state_file
            try:
                with self.assertRaisesRegex(RuntimeError, "Cannot load broadcast state"):
                    self.server_module._load_state()
            finally:
                self.server_module.DATA_DIR, self.server_module.DATA_FILE = previous_dir, previous_file
            self.assertTrue(state_file.is_symlink())
            self.assertIn("must-not-be-read", outside.read_text(encoding="utf-8"))

    def test_state_writer_replaces_destination_symlink_without_following_it(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            data_dir = base / "data"
            data_dir.mkdir(mode=0o700)
            outside = base / "outside.json"
            outside.write_text('{"preserve":true}', encoding="utf-8")
            state_file = data_dir / "state.json"
            state_file.symlink_to(outside)
            previous_dir, previous_file = self.server_module.DATA_DIR, self.server_module.DATA_FILE
            self.server_module.DATA_DIR, self.server_module.DATA_FILE = data_dir, state_file
            try:
                self.server_module._save_state({"safe": True})
            finally:
                self.server_module.DATA_DIR, self.server_module.DATA_FILE = previous_dir, previous_file
            self.assertFalse(state_file.is_symlink())
            self.assertEqual(json.loads(state_file.read_text(encoding="utf-8")), {"safe": True})
            self.assertEqual(outside.read_text(encoding="utf-8"), '{"preserve":true}')
            self.assertEqual(stat.S_IMODE(state_file.stat().st_mode), 0o600)

    def test_state_writer_rejects_symlinked_data_directory(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            real_dir = base / "real"
            real_dir.mkdir(mode=0o700)
            linked_dir = base / "linked"
            linked_dir.symlink_to(real_dir, target_is_directory=True)
            previous_dir, previous_file = self.server_module.DATA_DIR, self.server_module.DATA_FILE
            self.server_module.DATA_DIR, self.server_module.DATA_FILE = linked_dir, linked_dir / "state.json"
            try:
                with self.assertRaises(OSError):
                    self.server_module._save_state({"safe": True})
            finally:
                self.server_module.DATA_DIR, self.server_module.DATA_FILE = previous_dir, previous_file
            self.assertFalse((real_dir / "state.json").exists())

    def test_state_loader_rejects_hard_linked_state_file(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            data_dir = base / "data"
            data_dir.mkdir(mode=0o700)
            state_file = data_dir / "state.json"
            state_file.write_text(json.dumps({"safe": True}), encoding="utf-8")
            alias = base / "alias.json"
            os.link(state_file, alias)
            previous_dir, previous_file = self.server_module.DATA_DIR, self.server_module.DATA_FILE
            self.server_module.DATA_DIR, self.server_module.DATA_FILE = data_dir, state_file
            try:
                with self.assertRaisesRegex(RuntimeError, "Cannot load broadcast state"):
                    self.server_module._load_state()
            finally:
                self.server_module.DATA_DIR, self.server_module.DATA_FILE = previous_dir, previous_file


if __name__ == "__main__":
    unittest.main()
