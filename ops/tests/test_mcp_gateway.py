import importlib.util
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "rf983_mcp_gateway.py"
SPEC = importlib.util.spec_from_file_location("rf983_mcp_gateway", SCRIPT)
gateway = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = gateway
SPEC.loader.exec_module(gateway)


class McpGatewayTests(unittest.TestCase):
    def test_initialize_advertises_tools_capability(self):
        response = gateway.handle_message({
            "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}
        })
        self.assertEqual(response["result"]["protocolVersion"], "2024-11-05")
        self.assertEqual(response["result"]["capabilities"], {"tools": {}})

    def test_tools_list_contains_only_read_only_allowlist(self):
        response = gateway.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = {tool["name"] for tool in response["result"]["tools"]}
        self.assertEqual(names, set(gateway.TOOLS))
        self.assertFalse(any("restart" in name or "delete" in name for name in names))

    def test_unknown_method_returns_method_not_found(self):
        response = gateway.handle_message({"jsonrpc": "2.0", "id": 3, "method": "shell/execute"})
        self.assertEqual(response["error"]["code"], -32601)

    def test_notification_has_no_response(self):
        self.assertIsNone(gateway.handle_message({
            "jsonrpc": "2.0", "method": "notifications/initialized"
        }))

    def test_rejects_non_loopback_control_api(self):
        with patch.dict(os.environ, {"RF983_MCP_CONTROL_API_URL": "https://example.com"}):
            with self.assertRaises(RuntimeError):
                gateway._base_url()

    def test_requires_strong_operator_token(self):
        with patch.dict(os.environ, {"RF983_OPERATOR_TOKEN": "short"}):
            with self.assertRaises(RuntimeError):
                gateway._call_control_api("/health")

    def test_rejects_unexpected_tool_arguments(self):
        with self.assertRaises(ValueError):
            gateway._tool_call("rf983.system.health", {"path": "/etc/passwd"})

    def test_listener_hours_are_bounded_and_encoded(self):
        with patch.object(gateway, "_call_control_api", return_value={"available": False}) as call:
            self.assertEqual(gateway._tool_call("rf983.listeners.summary", {"hours": 24}),
                             {"available": False})
            call.assert_called_once_with("/api/v2/listeners/summary", "?hours=24")
        for invalid in (0, 721, True, "24"):
            with self.assertRaises(ValueError):
                gateway._tool_call("rf983.listeners.summary", {"hours": invalid})

    def test_sanitizes_secret_fields_and_values(self):
        safe = gateway._sanitize({
            "access_token": "do-not-show",
            "message": "Authorization: Bearer abc.def",
            "url": "https://user:pass@example.test/path",
        }, "local-secret-token")
        self.assertEqual(safe["access_token"], "[REDACTED]")
        self.assertNotIn("abc.def", safe["message"])
        self.assertNotIn("user:pass", safe["url"])


if __name__ == "__main__":
    unittest.main()
