import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from cloud.control_api import (
    AuditError, AuditLog, ConfigurationError, ControlAPI, Diagnostics,
    check_nextcloud_status, parse_compose_services,
)


class ControlAPITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.audit_path = Path(self.temp.name) / "audit" / "events.jsonl"
        self.audit = AuditLog(self.audit_path)
        self.operator = "o" * 40
        self.admin = "a" * 40
        self.diag = Mock()
        self.diag.snapshot.return_value = {"healthy": True, "checks": {}}
        self.app = ControlAPI(operator_token=self.operator, admin_token=self.admin,
                              audit=self.audit, diagnostics=self.diag)

    def request(self, path, token=None, method="GET", query=""):
        environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query}
        if token is not None:
            environ["HTTP_AUTHORIZATION"] = "Bearer " + token
        captured = {}
        def start(status, headers):
            captured["status"] = status
            captured["headers"] = dict(headers)
        body = b"".join(self.app(environ, start))
        return captured, json.loads(body)

    def test_live_probe_is_public_and_does_not_require_audit(self):
        response, body = self.request("/health/live")
        self.assertEqual(response["status"], "200 OK")
        self.assertEqual(body, {"status": "alive"})
        self.assertFalse(self.audit_path.exists())

    def test_operator_can_read_inventory_and_diagnostics(self):
        response, body = self.request("/v1/inventory", self.operator)
        self.assertEqual(response["status"], "200 OK")
        self.assertFalse(body["mutations_enabled"])
        response, body = self.request("/v1/diagnostics", self.operator)
        self.assertEqual(response["status"], "200 OK")
        self.diag.snapshot.assert_called_once()

    def test_missing_and_invalid_tokens_are_rejected_and_audited(self):
        for token in (None, "wrong"):
            response, body = self.request("/v1/inventory", token)
            self.assertEqual(response["status"], "401 Unauthorized")
            self.assertEqual(body["error"], "unauthorized")
        events = self.audit.recent()
        self.assertEqual(len(events), 2)
        self.assertTrue(all(item["actor"] == "anonymous" for item in events))

    def test_operator_cannot_read_admin_audit(self):
        response, body = self.request("/v1/audit", self.operator)
        self.assertEqual(response["status"], "403 Forbidden")
        self.assertEqual(body["error"], "forbidden")

    def test_admin_can_read_bounded_audit(self):
        self.audit.append(route="inventory", actor="operator", outcome="allowed", status=200)
        response, body = self.request("/v1/audit", self.admin, query="limit=1")
        self.assertEqual(response["status"], "200 OK")
        self.assertEqual(len(body["events"]), 1)

    def test_write_methods_are_not_supported(self):
        response, _ = self.request("/v1/inventory", self.operator, method="POST")
        self.assertEqual(response["status"], "405 Method Not Allowed")

    def test_unknown_routes_do_not_expose_internal_details(self):
        response, body = self.request("/internal/host/config")
        self.assertEqual(response["status"], "404 Not Found")
        self.assertEqual(body, {"error": "not_found"})

    def test_credentials_never_appear_in_audit(self):
        self.request("/v1/inventory", self.operator)
        raw = self.audit_path.read_text(encoding="utf-8")
        self.assertNotIn(self.operator, raw)
        self.assertNotIn(self.admin, raw)
        self.assertNotIn("Authorization", raw)

    def test_audit_file_is_private_and_append_only(self):
        self.request("/v1/inventory", self.operator)
        if os.name != "nt":
            self.assertEqual(self.audit_path.stat().st_mode & 0o777, 0o600)

    def test_audit_symlink_is_rejected(self):
        if not hasattr(os, "symlink"):
            self.skipTest("symlinks unavailable")
        outside = Path(self.temp.name) / "outside"
        outside.write_text("keep", encoding="utf-8")
        self.audit_path.parent.mkdir(mode=0o700)
        self.audit_path.symlink_to(outside)
        with self.assertRaises((AuditError, OSError)):
            self.audit.append(route="inventory", actor="operator", outcome="allowed", status=200)
        self.assertEqual(outside.read_text(encoding="utf-8"), "keep")

    def test_audit_size_limit_fails_closed(self):
        small = AuditLog(Path(self.temp.name) / "small.jsonl", max_bytes=4096)
        small.path.parent.mkdir(mode=0o700, exist_ok=True)
        small.path.write_text("x" * 4090, encoding="utf-8")
        if os.name != "nt":
            small.path.chmod(0o600)
        with self.assertRaises(AuditError):
            small.append(route="inventory", actor="operator", outcome="allowed", status=200)

    def test_invalid_role_tokens_are_rejected_at_startup(self):
        with self.assertRaises(ConfigurationError):
            ControlAPI(operator_token="short", admin_token=self.admin, audit=self.audit)
        with self.assertRaises(ConfigurationError):
            ControlAPI(operator_token=self.admin, admin_token=self.admin, audit=self.audit)

    def test_compose_parser_rejects_duplicate_and_malformed_rows(self):
        self.assertEqual(parse_compose_services('{"Service":"redis","State":"running"}')["redis"]["state"], "running")
        for raw in ('{"Service":"redis"}\n{"Service":"redis"}', 'not-json'):
            with self.subTest(raw=raw), self.assertRaises((ValueError, json.JSONDecodeError)):
                parse_compose_services(raw)

    def test_nextcloud_probe_rejects_non_loopback_targets(self):
        for url in ("https://cloud.example.test/status.php", "http://127.0.0.1:8088/internal", "http://127.0.0.1:8088/status.php?token=x",
                    "http://user:pass@127.0.0.1/status.php", "http://127.0.0.1:8088/status.php#x"):
            with self.subTest(url=url):
                self.assertFalse(check_nextcloud_status(url)[0])

    def write_compose_snapshot(self, path, services=None, observed_at=None):
        services = services or {name: {"state": "running", "health": "healthy"}
                                for name in ("database", "redis", "nextcloud", "cron")}
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_text(json.dumps({"observed_at": observed_at or __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc).isoformat(), "services": services}), encoding="utf-8")
        if os.name != "nt":
            path.chmod(0o640)
        return path

    def test_compose_status_snapshot_reports_healthy_services(self):
        path = self.write_compose_snapshot(Path(self.temp.name) / "run" / "compose.json")
        diag = Diagnostics(compose_status_path=path, status_owner_uid=os.geteuid(),
                           data_path=Path(self.temp.name))
        with __import__("unittest").mock.patch("cloud.control_api.check_nextcloud_status", return_value=(True, "ok")):
            result = diag.snapshot()
        self.assertTrue(result["checks"]["compose"]["ok"])
        self.assertTrue(result["checks"]["nextcloud"]["ok"])
        self.assertEqual(set(result["services"]), {"database", "redis", "nextcloud", "cron"})
        self.assertIsNotNone(result["storage"])

    def test_compose_status_stale_or_invalid_fails_closed(self):
        path = self.write_compose_snapshot(Path(self.temp.name) / "run" / "compose.json",
            observed_at="2000-01-01T00:00:00+00:00")
        diag = Diagnostics(compose_status_path=path, status_owner_uid=os.geteuid(),
                           data_path=Path(self.temp.name))
        result = diag.snapshot()
        self.assertFalse(result["checks"]["compose"]["ok"])
        self.assertEqual(result["services"], {})

    def test_compose_status_rejects_unknown_service(self):
        path = self.write_compose_snapshot(Path(self.temp.name) / "run" / "compose.json",
            services={"unexpected": {"state": "running", "health": "healthy"}})
        diag = Diagnostics(compose_status_path=path, status_owner_uid=os.geteuid())
        self.assertFalse(diag.snapshot()["checks"]["compose"]["ok"])

    def test_dependency_failures_are_isolated_and_sanitised(self):
        path = Path(self.temp.name) / "missing" / "compose.json"
        diag = Diagnostics(compose_status_path=path, status_owner_uid=os.geteuid(),
                           data_path=Path(self.temp.name) / "missing-data")
        diag.status_url = "http://127.0.0.1:1/status.php"
        result = diag.snapshot()
        self.assertFalse(result["healthy"])
        self.assertFalse(result["checks"]["compose"]["ok"])
        self.assertFalse(result["checks"]["nextcloud"]["ok"])
        self.assertFalse(result["checks"]["storage"]["ok"])
        rendered = json.dumps(result)
        self.assertNotIn("private-hostname", rendered)
        self.assertNotIn("credentials", rendered)

    def test_ready_endpoint_returns_service_unavailable_when_unhealthy(self):
        self.diag.snapshot.return_value = {"healthy": False, "checks": {}}
        response, body = self.request("/health/ready", self.operator)
        self.assertEqual(response["status"], "503 Service Unavailable")
        self.assertFalse(body["ready"])

    def test_audit_failure_blocks_authenticated_endpoint(self):
        self.audit.append = Mock(side_effect=AuditError("not safe"))
        response, body = self.request("/v1/inventory", self.operator)
        self.assertEqual(response["status"], "503 Service Unavailable")
        self.assertEqual(body["error"], "audit_unavailable")


if __name__ == "__main__":
    unittest.main()
