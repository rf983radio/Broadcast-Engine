import io
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from cloud.ops.cloudflare_preflight import CloudflareAPIError, _request_json, inspect_cloudflare

ACCOUNT = "a" * 32
TOKEN = "test-token-value-that-is-long-enough"


class CloudflarePreflightTests(unittest.TestCase):
    def fake_api(self, mapping):
        calls = []

        def get_json(path, token):
            calls.append((path, token))
            for suffix, result in mapping.items():
                if path.split("?", 1)[0].endswith(suffix):
                    if isinstance(result, Exception):
                        raise result
                    return result
            if path == "/accounts/" + ACCOUNT:
                return {"success": True, "result": {
                    "id": ACCOUNT, "settings": {"enforce_twofactor": True}
                }}
            if path == "/accounts/" + ACCOUNT + "/workers/subdomain":
                return {"success": True, "result": {"subdomain": "rf983-test"}}
            raise AssertionError(f"Unexpected API path: {path}")

        return get_json, calls

    @staticmethod
    def result(items):
        return {"success": True, "result": items, "result_info": {"total_pages": 1}}

    def test_all_resource_classes_present_is_ready_and_read_only(self):
        get_json, calls = self.fake_api({
            "/workers/scripts": self.result([{"id": "radio-worker"}]),
            "/r2/buckets": {"success": True, "result": {"buckets": [{"name": "radio-media"}]}, "result_info": {"cursor": None}},
            "/pages/projects": self.result([{"name": "listener-site"}]),
            "/zones": self.result([{"name": "radio.example"}]),
        })
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertTrue(report["ready"])
        self.assertTrue(report["read_only"])
        self.assertEqual({k: v["count"] for k, v in report["components"].items()},
                         {"account_security": 1, "workers_subdomain": 1, "workers": 1, "r2": 1, "pages": 1, "zones": 1})
        self.assertTrue(all(token == TOKEN for _, token in calls))
        requests = {path.split("?", 1)[0]: path for path, _ in calls}
        self.assertEqual(requests["/accounts/" + ACCOUNT + "/workers/scripts"],
                         "/accounts/" + ACCOUNT + "/workers/scripts")
        self.assertIn("per_page=1000", requests["/accounts/" + ACCOUNT + "/r2/buckets"])
        self.assertIn("per_page=10", requests["/accounts/" + ACCOUNT + "/pages/projects"])
        self.assertIn("account.id=" + ACCOUNT, requests["/zones"])
        self.assertIn("per_page=50", requests["/zones"])

    def test_expected_resource_names_must_match_exactly(self):
        get_json, _ = self.fake_api({
            "/workers/scripts": self.result([{"id": "other-worker"}]),
            "/r2/buckets": {"success": True, "result": {"buckets": [{"name": "rf983-audio"}]}, "result_info": {"cursor": None}},
            "/pages/projects": self.result([{"name": "rf983-site"}]),
            "/zones": self.result([{"name": "rf983.example"}]),
        })
        report = inspect_cloudflare(
            ACCOUNT, TOKEN, get_json,
            expected_worker="rf983-broadcast",
            expected_r2_bucket="rf983-audio",
            expected_pages_project="rf983-site",
            expected_zone="rf983.example",
        )
        self.assertEqual(report["components"]["workers"]["state"], "missing")
        self.assertEqual(report["components"]["workers"]["count"], 1)
        self.assertFalse(report["components"]["workers"]["matched"])
        for component in ("r2", "pages", "zones"):
            with self.subTest(component=component):
                self.assertEqual(report["components"][component]["state"], "configured")
                self.assertTrue(report["components"][component]["matched"])
        self.assertIn("workers: missing", report["blockers"])
        self.assertFalse(report["ready"])

    def test_expected_dns_zone_comparison_is_case_insensitive_and_dot_safe(self):
        get_json, _ = self.fake_api({
            "/workers/scripts": self.result([]),
            "/r2/buckets": {"success": True, "result": {"buckets": []}, "result_info": {"cursor": None}},
            "/pages/projects": self.result([]),
            "/zones": self.result([{"name": "RF983.Example."}]),
        })
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json, expected_zone="rf983.example")
        self.assertTrue(report["components"]["zones"]["matched"])
        self.assertEqual(report["components"]["zones"]["state"], "configured")

    def test_invalid_expected_resource_name_is_rejected_before_network(self):
        get_json, calls = self.fake_api({})
        with self.assertRaises(ValueError):
            inspect_cloudflare(ACCOUNT, TOKEN, get_json, expected_worker=" rf983-worker")
        self.assertEqual(calls, [])

    def test_account_two_factor_enforcement_is_required(self):
        get_json, _ = self.fake_api({
            "/accounts/" + ACCOUNT: {"success": True, "result": {
                "id": ACCOUNT, "settings": {"enforce_twofactor": False}
            }},
            "/workers/scripts": self.result([]),
            "/r2/buckets": {"success": True, "result": {"buckets": []}, "result_info": {"cursor": None}},
            "/pages/projects": self.result([]),
            "/zones": self.result([]),
        })
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["account_security"],
                         {"state": "not_enforced", "count": 1})
        self.assertIn("account_security: not_enforced", report["blockers"])
        self.assertFalse(report["ready"])

    def test_malformed_account_security_setting_fails_closed(self):
        get_json, _ = self.fake_api({
            "/accounts/" + ACCOUNT: {"success": True, "result": {
                "id": ACCOUNT, "settings": {"enforce_twofactor": "false"}
            }},
            "/workers/scripts": self.result([]),
            "/r2/buckets": {"success": True, "result": {"buckets": []}, "result_info": {"cursor": None}},
            "/pages/projects": self.result([]),
            "/zones": self.result([]),
        })
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["account_security"]["state"], "error")
        self.assertFalse(report["ready"])
    def test_empty_account_fails_closed_with_explicit_missing_components(self):
        get_json, _ = self.fake_api({
            "/workers/subdomain": CloudflareAPIError(404, (10007,)),
            "/workers/scripts": self.result([]),
            "/r2/buckets": {"success": True, "result": {"buckets": []}, "result_info": {"cursor": None}},
            "/pages/projects": self.result([]),
            "/zones": self.result([]),
        })
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertFalse(report["ready"])
        self.assertEqual(len(report["blockers"]), 5)
        self.assertEqual(report["components"]["account_security"]["state"], "configured")
        self.assertTrue(all(
            value["state"] == "missing"
            for name, value in report["components"].items()
            if name != "account_security"
        ))

    def test_r2_not_enabled_is_reported_as_disabled_not_api_success(self):
        get_json, _ = self.fake_api({
            "/workers/scripts": self.result([]),
            "/r2/buckets": CloudflareAPIError(400, (10042,)),
            "/pages/projects": self.result([]),
            "/zones": self.result([]),
        })
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["r2"], {"state": "disabled", "count": 0})
        self.assertFalse(report["ready"])

    def test_other_api_failure_is_an_error_and_never_ready(self):
        get_json, _ = self.fake_api({
            "/workers/scripts": CloudflareAPIError(403, (10000,)),
            "/r2/buckets": {"success": True, "result": {"buckets": [], "cursor": None}},
            "/pages/projects": self.result([]),
            "/zones": self.result([]),
        })
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["workers"]["state"], "error")
        self.assertEqual(report["components"]["workers"]["error_codes"], [10000])
        self.assertFalse(report["ready"])

    def test_missing_workers_dev_subdomain_is_reported_without_provisioning(self):
        get_json, calls = self.fake_api({
            "/workers/subdomain": CloudflareAPIError(404, (10007,)),
            "/workers/scripts": self.result([]),
            "/r2/buckets": {"success": True, "result": {"buckets": []}, "result_info": {"cursor": None}},
            "/pages/projects": self.result([]),
            "/zones": self.result([]),
        })
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["workers_subdomain"],
                         {"state": "missing", "count": 0})
        self.assertIn("workers_subdomain: missing", report["blockers"])
        self.assertFalse(report["ready"])
        self.assertTrue(any(path == "/accounts/" + ACCOUNT + "/workers/subdomain" for path, _ in calls))

    def test_invalid_account_and_missing_token_are_rejected_before_network(self):
        get_json, calls = self.fake_api({})
        with self.assertRaises(ValueError):
            inspect_cloudflare("not-an-account", TOKEN, get_json)
        with self.assertRaises(ValueError):
            inspect_cloudflare(ACCOUNT, "", get_json)
        self.assertEqual(calls, [])

    def test_response_does_not_echo_token_or_raw_api_error(self):
        get_json, _ = self.fake_api({
            "/workers/scripts": CloudflareAPIError(403, (10000,)),
            "/r2/buckets": self.result([]),
            "/pages/projects": self.result([]),
            "/zones": self.result([]),
        })
        rendered = str(inspect_cloudflare(ACCOUNT, TOKEN, get_json))
        self.assertNotIn(TOKEN, rendered)
        self.assertNotIn("secret", rendered.lower())

    def test_paginates_all_resource_pages(self):
        pages_seen = []

        def get_json(path, token):
            pages_seen.append(path)
            if "/pages/projects" not in path:
                if "/r2/buckets" in path:
                    return {"success": True, "result": {"buckets": [], "cursor": None}}
                return self.result([])
            if "page=1" in path:
                return {"success": True, "result": [{"id": "one"}],
                        "result_info": {"total_pages": 2}}
            return {"success": True, "result": [{"id": "two"}],
                    "result_info": {"total_pages": 2}}

        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["pages"]["count"], 2)
        self.assertTrue(any("/pages/projects" in path and "page=2" in path for path in pages_seen))

    def test_zero_total_pages_is_valid_for_empty_pages_and_zones(self):
        get_json, _ = self.fake_api({
            "/workers/scripts": self.result([]),
            "/r2/buckets": {"success": True, "result": {"buckets": []}, "result_info": {"cursor": None}},
            "/pages/projects": {"success": True, "result": [], "result_info": {"total_pages": 0}},
            "/zones": {"success": True, "result": [], "result_info": {"total_pages": 0}},
        })
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["pages"], {"state": "missing", "count": 0})
        self.assertEqual(report["components"]["zones"], {"state": "missing", "count": 0})
        self.assertFalse(report["ready"])
        self.assertNotIn("pages: error", report["blockers"])
        self.assertNotIn("zones: error", report["blockers"])

    def test_zero_total_pages_with_nonempty_result_is_rejected(self):
        get_json, _ = self.fake_api({
            "/workers/scripts": self.result([]),
            "/r2/buckets": {"success": True, "result": {"buckets": []}, "result_info": {"cursor": None}},
            "/pages/projects": {"success": True, "result": [{"name": "unexpected"}], "result_info": {"total_pages": 0}},
            "/zones": self.result([]),
        })
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["pages"]["state"], "error")
        self.assertFalse(report["ready"])

    def test_r2_cursor_pagination_collects_every_bucket(self):
        calls = []

        def get_json(path, token):
            calls.append(path)
            if "/r2/buckets" not in path:
                return {"success": True, "result": [], "result_info": {"total_pages": 1}}
            if "cursor=" not in path:
                return {"success": True, "result": {
                    "buckets": [{"name": "first"}]
                }, "result_info": {"cursor": "next-page"}}
            return {"success": True, "result": {
                "buckets": [{"name": "second"}]
            }, "result_info": {"cursor": None}}

        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["r2"]["count"], 2)
        self.assertEqual(len(calls), 6)
        self.assertTrue(any("cursor=next-page" in path for path in calls))

    def test_rejects_invalid_pagination_metadata(self):
        def get_json(path, token):
            return {"success": True, "result": [], "result_info": {"total_pages": "many"}}
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["pages"]["state"], "error")
        self.assertFalse(report["ready"])


    def test_rejects_redirects_without_following_them(self):
        class RedirectingOpener:
            def __init__(self):
                self.calls = 0
            def open(self, request, timeout):
                self.calls += 1
                raise HTTPError(request.full_url, 302, "Found", {}, io.BytesIO(b""))

        opener = RedirectingOpener()
        with patch("cloud.ops.cloudflare_preflight.build_opener", return_value=opener):
            with self.assertRaises(CloudflareAPIError) as raised:
                _request_json("/accounts", TOKEN)
        self.assertEqual(raised.exception.status, 302)
        self.assertEqual(opener.calls, 1)

    def test_rejects_pagination_over_safety_limit_without_partial_success(self):
        def get_json(path, token):
            return {"success": True, "result": [], "result_info": {"total_pages": 101}}
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["pages"]["state"], "error")
        self.assertFalse(report["ready"])

    def test_rejects_boolean_page_count_even_though_bool_is_an_int_subclass(self):
        def get_json(path, token):
            return {"success": True, "result": [], "result_info": {"total_pages": True}}
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["pages"]["state"], "error")

    def test_rejects_malformed_r2_cursor_type(self):
        def get_json(path, token):
            if "/r2/buckets" in path:
                return {"success": True, "result": {"buckets": []}, "result_info": {"cursor": 42}}
            return self.result([])
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["r2"]["state"], "error")

    def test_rejects_repeated_r2_cursor_instead_of_looping_until_page_limit(self):
        calls = []
        def get_json(path, token):
            calls.append(path)
            if "/r2/buckets" in path:
                return {"success": True, "result": {"buckets": []}, "result_info": {"cursor": "same-cursor"}}
            return self.result([])
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["r2"]["state"], "error")
        self.assertEqual(sum("/r2/buckets" in path for path in calls), 2)

    def test_http_error_parser_ignores_boolean_values_as_error_codes(self):
        class ErrorOpener:
            def open(self, request, timeout):
                body = b'{"errors":[{"code":true},{"code":10042}]}'
                raise HTTPError(request.full_url, 403, "Forbidden", {}, io.BytesIO(body))
        with patch("cloud.ops.cloudflare_preflight.build_opener", return_value=ErrorOpener()):
            with self.assertRaises(CloudflareAPIError) as raised:
                _request_json("/accounts", TOKEN)
        self.assertEqual(raised.exception.codes, (10042,))


    def test_malformed_account_api_envelope_fails_closed_without_traceback(self):
        get_json, _ = self.fake_api({
            "/accounts/" + ACCOUNT: None,
            "/workers/scripts": self.result([]),
            "/r2/buckets": {"success": True, "result": {"buckets": []}, "result_info": {"cursor": None}},
            "/pages/projects": self.result([]),
            "/zones": self.result([]),
        })
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["account_security"]["state"], "error")
        self.assertFalse(report["ready"])

    def test_malformed_list_api_envelope_fails_closed_without_traceback(self):
        get_json, _ = self.fake_api({
            "/workers/scripts": self.result([]),
            "/r2/buckets": {"success": True, "result": {"buckets": []}, "result_info": {"cursor": None}},
            "/pages/projects": None,
            "/zones": self.result([]),
        })
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["pages"]["state"], "error")
        self.assertFalse(report["ready"])

    def test_non_success_response_with_malformed_errors_is_safe(self):
        class Response:
            status = 200
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, limit):
                return b'{"success":false,"errors":null}'
        class ResponseOpener:
            def open(self, request, timeout):
                return Response()
        with patch("cloud.ops.cloudflare_preflight.build_opener", return_value=ResponseOpener()):
            with self.assertRaises(CloudflareAPIError) as raised:
                _request_json("/accounts", TOKEN)
        self.assertEqual(raised.exception.status, 200)
        self.assertEqual(raised.exception.codes, ())

    def test_invalid_json_response_fails_closed(self):
        class Response:
            status = 200
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, limit):
                return b"not-json"
        class ResponseOpener:
            def open(self, request, timeout):
                return Response()
        with patch("cloud.ops.cloudflare_preflight.build_opener", return_value=ResponseOpener()):
            with self.assertRaises(CloudflareAPIError) as raised:
                _request_json("/accounts", TOKEN)
        self.assertEqual(raised.exception.status, 200)

    def test_oversized_response_fails_closed(self):
        from cloud.ops.cloudflare_preflight import MAX_RESPONSE_BYTES
        class Response:
            status = 200
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, limit):
                return b"x" * (MAX_RESPONSE_BYTES + 1)
        class ResponseOpener:
            def open(self, request, timeout):
                return Response()
        with patch("cloud.ops.cloudflare_preflight.build_opener", return_value=ResponseOpener()):
            with self.assertRaises(CloudflareAPIError) as raised:
                _request_json("/accounts", TOKEN)
        self.assertEqual(raised.exception.status, 200)


    def test_non_list_results_fail_closed_for_list_endpoints(self):
        get_json, _ = self.fake_api({
            "/workers/scripts": {"success": True, "result": {"unexpected": "object"}},
            "/r2/buckets": {"success": True, "result": {"buckets": []},
                            "result_info": {"cursor": None}},
            "/pages/projects": {"success": True, "result": "not-a-list",
                                "result_info": {"total_pages": 1}},
            "/zones": {"success": True, "result": None,
                       "result_info": {"total_pages": 1}},
        })
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        for component in ("workers", "pages", "zones"):
            with self.subTest(component=component):
                self.assertEqual(report["components"][component]["state"], "error")
        self.assertFalse(report["ready"])

    def test_account_security_permission_failure_is_reported_without_skipping_inventory(self):
        calls = []

        def get_json(path, token):
            calls.append(path)
            # Inventory endpoints add pagination query parameters. Route on
            # the endpoint path while retaining the full request in calls.
            endpoint = path.partition("?")[0]
            if endpoint == "/accounts/" + ACCOUNT:
                raise CloudflareAPIError(403, (10000,))
            if endpoint == "/accounts/" + ACCOUNT + "/workers/subdomain":
                return {"success": True, "result": {"subdomain": "rf983-test"}}
            if endpoint == "/accounts/" + ACCOUNT + "/workers/scripts":
                return self.result([{"id": "existing-worker"}])
            if endpoint == "/accounts/" + ACCOUNT + "/r2/buckets":
                return {"success": True, "result": {"buckets": []},
                        "result_info": {"cursor": None}}
            if endpoint == "/accounts/" + ACCOUNT + "/pages/projects":
                return self.result([])
            if endpoint == "/zones":
                return self.result([])
            raise AssertionError(f"Unexpected API path: {path}")

        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["account_security"]["state"], "error")
        self.assertEqual(report["components"]["account_security"]["error_codes"], [10000])
        self.assertEqual(report["components"]["workers"]["state"], "configured")
        self.assertFalse(report["ready"])
        self.assertEqual(report["components"]["workers_subdomain"]["state"], "configured")
        self.assertEqual(len(calls), 7)

if __name__ == "__main__":
    unittest.main()
