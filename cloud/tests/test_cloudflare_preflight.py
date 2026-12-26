import unittest

from cloud.ops.cloudflare_preflight import CloudflareAPIError, inspect_cloudflare

ACCOUNT = "a" * 32
TOKEN = "test-token-value-that-is-long-enough"


class CloudflarePreflightTests(unittest.TestCase):
    def fake_api(self, mapping):
        calls = []

        def get_json(path, token):
            calls.append((path, token))
            for suffix, result in mapping.items():
                if suffix in path:
                    if isinstance(result, Exception):
                        raise result
                    return result
            raise AssertionError(f"Unexpected API path: {path}")

        return get_json, calls

    @staticmethod
    def result(items):
        return {"success": True, "result": items, "result_info": {"total_pages": 1}}

    def test_all_resource_classes_present_is_ready_and_read_only(self):
        get_json, calls = self.fake_api({
            "/workers/scripts?": self.result([{"id": "radio-worker"}]),
            "/r2/buckets?": {"success": True, "result": {"buckets": [{"name": "radio-media"}], "cursor": None}},
            "/pages/projects?": self.result([{"name": "listener-site"}]),
            "/zones?": self.result([{"name": "radio.example"}]),
        })
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertTrue(report["ready"])
        self.assertTrue(report["read_only"])
        self.assertEqual({k: v["count"] for k, v in report["components"].items()},
                         {"workers": 1, "r2": 1, "pages": 1, "zones": 1})
        self.assertTrue(all(token == TOKEN for _, token in calls))

    def test_empty_account_fails_closed_with_explicit_missing_components(self):
        get_json, _ = self.fake_api({
            "/workers/scripts?": self.result([]),
            "/r2/buckets?": {"success": True, "result": {"buckets": [], "cursor": None}},
            "/pages/projects?": self.result([]),
            "/zones?": self.result([]),
        })
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertFalse(report["ready"])
        self.assertEqual(len(report["blockers"]), 4)
        self.assertTrue(all(v["state"] == "missing" for v in report["components"].values()))

    def test_r2_not_enabled_is_reported_as_disabled_not_api_success(self):
        get_json, _ = self.fake_api({
            "/workers/scripts?": self.result([]),
            "/r2/buckets?": CloudflareAPIError(400, (10042,)),
            "/pages/projects?": self.result([]),
            "/zones?": self.result([]),
        })
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["r2"], {"state": "disabled", "count": 0})
        self.assertFalse(report["ready"])

    def test_other_api_failure_is_an_error_and_never_ready(self):
        get_json, _ = self.fake_api({
            "/workers/scripts?": CloudflareAPIError(403, (10000,)),
            "/r2/buckets?": {"success": True, "result": {"buckets": [], "cursor": None}},
            "/pages/projects?": self.result([]),
            "/zones?": self.result([]),
        })
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["workers"]["state"], "error")
        self.assertEqual(report["components"]["workers"]["error_codes"], [10000])
        self.assertFalse(report["ready"])

    def test_invalid_account_and_missing_token_are_rejected_before_network(self):
        get_json, calls = self.fake_api({})
        with self.assertRaises(ValueError):
            inspect_cloudflare("not-an-account", TOKEN, get_json)
        with self.assertRaises(ValueError):
            inspect_cloudflare(ACCOUNT, "", get_json)
        self.assertEqual(calls, [])

    def test_response_does_not_echo_token_or_raw_api_error(self):
        get_json, _ = self.fake_api({
            "/workers/scripts?": CloudflareAPIError(403, (10000,)),
            "/r2/buckets?": self.result([]),
            "/pages/projects?": self.result([]),
            "/zones?": self.result([]),
        })
        rendered = str(inspect_cloudflare(ACCOUNT, TOKEN, get_json))
        self.assertNotIn(TOKEN, rendered)
        self.assertNotIn("secret", rendered.lower())

    def test_paginates_all_resource_pages(self):
        pages_seen = []

        def get_json(path, token):
            pages_seen.append(path)
            if "page=1" in path:
                return {"success": True, "result": [{"id": "one"}],
                        "result_info": {"total_pages": 2}}
            return {"success": True, "result": [{"id": "two"}],
                    "result_info": {"total_pages": 2}}

        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["workers"]["count"], 2)
        self.assertTrue(any("page=2" in path for path in pages_seen))

    def test_r2_cursor_pagination_collects_every_bucket(self):
        calls = []

        def get_json(path, token):
            calls.append(path)
            if "/r2/buckets" not in path:
                return {"success": True, "result": [], "result_info": {"total_pages": 1}}
            if "cursor=" not in path:
                return {"success": True, "result": {
                    "buckets": [{"name": "first"}], "cursor": "next-page"
                }}
            return {"success": True, "result": {
                "buckets": [{"name": "second"}], "cursor": None
            }}

        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["r2"]["count"], 2)
        self.assertEqual(len(calls), 5)
        self.assertTrue(any("cursor=next-page" in path for path in calls))

    def test_rejects_invalid_pagination_metadata(self):
        def get_json(path, token):
            return {"success": True, "result": [], "result_info": {"total_pages": "many"}}
        report = inspect_cloudflare(ACCOUNT, TOKEN, get_json)
        self.assertEqual(report["components"]["workers"]["state"], "error")
        self.assertFalse(report["ready"])


if __name__ == "__main__":
    unittest.main()
