import json
import os
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from datetime import datetime, timezone
from urllib.request import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from continuous_monitor import _RejectControlRedirects, evaluate_snapshot, probe_control, run_once, update_history, validate_report_path, write_report
from playout_status import RuntimeStatus


class ContinuousMonitorTests(unittest.TestCase):
    def test_control_probe_uses_redirect_rejecting_opener(self):
        response = Mock()
        response.status = 200
        response.read.return_value = b'{"ok":true,"live_status":"playing","audio_pipeline":"connected"}'
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        opener = Mock()
        opener.open.return_value = response
        with patch("continuous_monitor.build_opener", return_value=opener) as build:
            result = probe_control("http://127.0.0.1:8783/health", timeout=2)
        self.assertTrue(result["ok"])
        self.assertIsInstance(build.call_args.args[0], _RejectControlRedirects)
        opener.open.assert_called_once()

    def test_control_redirect_handler_refuses_redirects(self):
        handler = _RejectControlRedirects()
        redirected = handler.redirect_request(
            Request("http://127.0.0.1:8783/health"),
            None, 302, "Found", {}, "https://external.example/collect",
        )
        self.assertIsNone(redirected)

    def test_healthy_requires_all_three_independent_checks(self):
        runtime = {"state": "playing", "stale": False}
        control = {"ok": True, "detail": "confirmed"}
        stream = {"ok": True}
        result = evaluate_snapshot(runtime, control, stream)
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "healthy")
        self.assertEqual(len(result["checks"]), 3)

    def test_stale_heartbeat_or_failed_public_stream_degrades(self):
        result = evaluate_snapshot(
            {"state": "playing", "stale": True},
            {"ok": True, "detail": "confirmed"},
            {"ok": False},
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "degraded")

    def test_run_once_uses_private_status_and_injected_probes(self):
        with tempfile.TemporaryDirectory() as folder:
            status_path = Path(folder) / "status.json"
            RuntimeStatus(status_path).update("playing", title="Fixture")
            calls = []
            def control(url, timeout):
                calls.append(("control", url, timeout))
                return {"ok": True, "detail": "confirmed"}
            def stream(url, timeout, max_bytes):
                calls.append(("stream", url, timeout, max_bytes))
                return {"ok": True}
            result = run_once({
                "RF983_PLAYOUT_STATUS_FILE": str(status_path),
                "RF983_MONITOR_CONTROL_URL": "http://127.0.0.1:8783/health",
                "RF983_PUBLIC_STREAM_URL": "https://radio.example/stream",
            }, control_probe_fn=control, stream_probe_fn=stream)
            self.assertTrue(result["ok"])
            self.assertEqual(calls[0][0], "control")
            self.assertEqual(calls[1][0], "stream")
            self.assertNotIn("https://radio.example/stream", json.dumps(result))

    def test_missing_stream_configuration_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            status_path = Path(folder) / "status.json"
            RuntimeStatus(status_path).update("playing")
            result = run_once({
                "RF983_PLAYOUT_STATUS_FILE": str(status_path),
                "RF983_MONITOR_CONTROL_URL": "http://127.0.0.1:8783/health",
            }, control_probe_fn=lambda *_a, **_k: {"ok": True, "detail": "ok"})
            self.assertFalse(result["ok"])
            self.assertFalse(result["configuration"]["public_stream_configured"])

    def test_initial_healthy_sample_does_not_claim_a_recovery(self):
        report = update_history(
            {"ok": True, "status": "healthy", "checked_at": "2026-12-22T12:00:00+00:00"},
            None,
        )
        self.assertEqual(report["history"], [])

    def test_initial_degraded_sample_opens_an_incident(self):
        report = update_history(
            {"ok": False, "status": "degraded", "checked_at": "2026-12-22T12:00:00+00:00"},
            None,
        )
        self.assertEqual(len(report["history"]), 1)
        self.assertEqual(report["history"][0]["event"], "incident_opened")

    def test_incident_history_deduplicates_and_records_recovery(self):
        now = "2026-12-20T12:00:00+00:00"
        first = update_history({"ok": False, "status": "degraded", "checked_at": now}, None)
        second = update_history({"ok": False, "status": "degraded", "checked_at": now}, first)
        self.assertEqual(len(second["history"]), 1)
        self.assertEqual(second["history"][0]["occurrences"], 2)
        healthy = update_history({"ok": True, "status": "healthy", "checked_at": now}, second)
        self.assertEqual(healthy["history"][-1]["event"], "recovered")

    def test_report_path_must_be_absolute(self):
        with self.assertRaisesRegex(ValueError, "absolute file path"):
            validate_report_path("relative/report.json")

    def test_report_path_rejects_symlink_target(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            real = root / "real.json"
            real.write_text('{"protected":true}')
            link = root / "report.json"
            link.symlink_to(real)
            with self.assertRaisesRegex(ValueError, "symbolic links"):
                write_report(link, {"ok": True})
            self.assertEqual(json.loads(real.read_text()), {"protected": True})

    def test_report_path_rejects_non_regular_target(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder) / "report"
            directory.mkdir()
            with self.assertRaisesRegex(ValueError, "regular file"):
                write_report(directory, {"ok": True})

    def test_report_cannot_overwrite_playout_heartbeat(self):
        with tempfile.TemporaryDirectory() as folder:
            heartbeat = Path(folder) / "playout-status.json"
            heartbeat.write_text('{"state":"playing"}')
            with self.assertRaisesRegex(ValueError, "must not overwrite the playout heartbeat"):
                write_report(heartbeat, {"ok": True}, protected_paths=(heartbeat,))
            self.assertEqual(json.loads(heartbeat.read_text()), {"state": "playing"})

    def test_report_cannot_alias_heartbeat_through_parent_symlink(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            real = root / "runtime"; real.mkdir()
            heartbeat = real / "playout-status.json"
            heartbeat.write_text('{"state":"playing"}')
            alias = root / "alias"
            alias.symlink_to(real, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "symbolic links"):
                validate_report_path(alias / "playout-status.json", protected_paths=(heartbeat,))

    def test_report_is_atomic_and_private(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "monitor.json"
            write_report(path, {"ok": True})
            self.assertEqual(json.loads(path.read_text()), {"ok": True})
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)



    def test_invalid_timeout_and_heartbeat_age_fail_closed_without_crashing(self):
        with tempfile.TemporaryDirectory() as folder:
            status_path = Path(folder) / "status.json"
            RuntimeStatus(status_path).update("playing")
            for key, value in (
                ("RF983_MONITOR_TIMEOUT", "nan"),
                ("RF983_MONITOR_TIMEOUT", "inf"),
                ("RF983_MONITOR_TIMEOUT", "0"),
                ("RF983_MONITOR_MAX_STATUS_AGE", "not-a-number"),
                ("RF983_MONITOR_MAX_STATUS_AGE", "2"),
                ("RF983_MONITOR_MAX_STATUS_AGE", "601"),
            ):
                result = run_once({
                    "RF983_PLAYOUT_STATUS_FILE": str(status_path),
                    "RF983_MONITOR_CONTROL_URL": "http://127.0.0.1:8783/health",
                    "RF983_PUBLIC_STREAM_URL": "https://radio.example/live",
                    key: value,
                }, control_probe_fn=lambda *_a, **_k: {"ok": True, "detail": "ok"},
                   stream_probe_fn=lambda *_a, **_k: {"ok": True})
                self.assertFalse(result["ok"])
                config_check = next(x for x in result["checks"] if x["name"] == "monitor_configuration")
                self.assertFalse(config_check["ok"])

    def test_control_api_must_remain_loopback_and_credential_free(self):
        with tempfile.TemporaryDirectory() as folder:
            status_path = Path(folder) / "status.json"
            RuntimeStatus(status_path).update("playing")
            for url in (
                "https://control.example/health",
                "http://user:password@127.0.0.1:8783/health",
                "http://127.0.0.1:8783/health?token=secret",
                "file:///tmp/control",
                "http://127.0.0.1:99999/health",
            ):
                called = []
                result = run_once({
                    "RF983_PLAYOUT_STATUS_FILE": str(status_path),
                    "RF983_MONITOR_CONTROL_URL": url,
                    "RF983_PUBLIC_STREAM_URL": "https://radio.example/live",
                }, control_probe_fn=lambda *_a, **_k: called.append(True) or {"ok": True},
                   stream_probe_fn=lambda *_a, **_k: {"ok": True})
                self.assertFalse(result["ok"])
                self.assertEqual(called, [])
                self.assertFalse(result["configuration"]["control_endpoint_configured"])

    def test_invalid_public_stream_url_is_not_probed_or_disclosed(self):
        with tempfile.TemporaryDirectory() as folder:
            status_path = Path(folder) / "status.json"
            RuntimeStatus(status_path).update("playing")
            for url in ("ftp://radio.example/live", "https://user:pass@radio.example/live",
                        "https://radio.example/live?token=secret", "https://radio.example/live#fragment"):
                called = []
                result = run_once({
                    "RF983_PLAYOUT_STATUS_FILE": str(status_path),
                    "RF983_MONITOR_CONTROL_URL": "http://localhost:8783/health",
                    "RF983_PUBLIC_STREAM_URL": url,
                }, control_probe_fn=lambda *_a, **_k: {"ok": True},
                   stream_probe_fn=lambda *_a, **_k: called.append(True) or {"ok": True})
                self.assertFalse(result["ok"])
                self.assertEqual(called, [])
                self.assertNotIn("secret", str(result))
                self.assertFalse(result["configuration"]["public_stream_configured"])

    def test_relative_heartbeat_path_fails_closed(self):
        result = run_once({
            "RF983_PLAYOUT_STATUS_FILE": "relative/status.json",
            "RF983_MONITOR_CONTROL_URL": "http://127.0.0.1:8783/health",
            "RF983_PUBLIC_STREAM_URL": "https://radio.example/live",
        }, control_probe_fn=lambda *_a, **_k: {"ok": True},
           stream_probe_fn=lambda *_a, **_k: {"ok": True})
        self.assertFalse(result["ok"])
        self.assertFalse(result["configuration"]["runtime_status_configured"])

    def test_valid_ipv6_loopback_control_url_is_accepted(self):
        with tempfile.TemporaryDirectory() as folder:
            status_path = Path(folder) / "status.json"
            RuntimeStatus(status_path).update("playing")
            result = run_once({
                "RF983_PLAYOUT_STATUS_FILE": str(status_path),
                "RF983_MONITOR_CONTROL_URL": "http://[::1]:8783/health",
                "RF983_PUBLIC_STREAM_URL": "https://radio.example/live",
            }, control_probe_fn=lambda *_a, **_k: {"ok": True, "detail": "ok"},
               stream_probe_fn=lambda *_a, **_k: {"ok": True})
            self.assertTrue(result["ok"])
            self.assertTrue(result["configuration"]["control_endpoint_configured"])


    def test_corrupt_history_entries_are_ignored_without_crashing(self):
        report = {"ok": False, "status": "degraded", "checked_at": "2026-12-21T12:00:00+00:00"}
        previous = {"ok": False, "history": ["bad-entry", None, 42, {"event": "unknown"}, {"event": ["incident_opened"]}, {"event": {"bad": "shape"}}]}
        result = update_history(report, previous)
        self.assertEqual(len(result["history"]), 1)
        self.assertEqual(result["history"][0]["event"], "incident_opened")

    def test_invalid_occurrence_counter_is_repaired_and_bounded(self):
        report = {"ok": False, "status": "degraded", "checked_at": "2026-12-21T12:00:00+00:00"}
        previous = {"ok": False, "history": [
            {"event": "incident_opened", "at": "earlier", "occurrences": "not-a-number"}
        ]}
        result = update_history(report, previous)
        self.assertEqual(result["history"][0]["occurrences"], 2)
        previous["history"][0]["occurrences"] = True
        result = update_history(report, previous)
        self.assertEqual(result["history"][0]["occurrences"], 2)

    def test_non_list_history_and_non_boolean_previous_status_are_safe(self):
        report = {"ok": False, "status": "degraded", "checked_at": "now"}
        result = update_history(report, {"ok": "false", "history": {"event": "incident_opened"}})
        self.assertEqual(len(result["history"]), 1)
        self.assertEqual(result["history"][0]["event"], "incident_opened")


if __name__ == "__main__":
    unittest.main()
