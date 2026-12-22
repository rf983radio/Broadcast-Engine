import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from service_activation_audit import REQUIRED_SERVICES, _inspect_service, audit_services


class ServiceActivationAuditTests(unittest.TestCase):
    def test_all_required_services_enabled_and_running_pass(self):
        runner = Mock(return_value=Mock(
            returncode=0, stdout="loaded\nactive\nrunning\nenabled\n"
        ))
        report = audit_services(runner=runner, systemctl="/usr/bin/systemctl")
        self.assertTrue(report["ready"], report["checks"])
        self.assertEqual(report["summary"], {"passed": 6, "failed": 0, "total": 6})
        self.assertEqual(runner.call_count, 6)
        for call in runner.call_args_list:
            self.assertEqual(call.kwargs["timeout"], 5)
            self.assertFalse(call.kwargs["check"])

    def test_each_required_state_must_match_exactly(self):
        bad_states = (
            "not-found\nactive\nrunning\nenabled\n",
            "loaded\ninactive\ndead\nenabled\n",
            "loaded\nactive\nexited\nenabled\n",
            "loaded\nactive\nrunning\ndisabled\n",
            "loaded\nactive\nrunning\nstatic\n",
        )
        for output in bad_states:
            with self.subTest(output=output):
                result = _inspect_service(
                    "rf983-playout.service",
                    runner=Mock(return_value=Mock(returncode=0, stdout=output)),
                    systemctl="/usr/bin/systemctl",
                )
                self.assertFalse(result["ok"])

    def test_missing_or_failed_unit_fails_closed(self):
        runner = Mock(return_value=Mock(returncode=4, stdout=""))
        report = audit_services(runner=runner, systemctl="/usr/bin/systemctl")
        self.assertFalse(report["ready"])
        self.assertEqual(report["summary"]["failed"], 6)

    def test_incomplete_or_extra_systemd_output_fails_closed(self):
        for output in ("loaded\nactive\nrunning\n", "loaded\nactive\nrunning\nenabled\nextra\n"):
            with self.subTest(output=output):
                result = _inspect_service(
                    "nginx.service",
                    runner=Mock(return_value=Mock(returncode=0, stdout=output)),
                    systemctl="/usr/bin/systemctl",
                )
                self.assertFalse(result["ok"])

    def test_timeout_and_missing_binary_fail_closed(self):
        timed_out = Mock(side_effect=subprocess.TimeoutExpired("systemctl", 5))
        result = _inspect_service("icecast2.service", runner=timed_out, systemctl="systemctl")
        self.assertFalse(result["ok"])
        self.assertIn("TimeoutExpired", result["detail"])
        report = audit_services(systemctl="")
        self.assertFalse(report["ready"])
        self.assertEqual(report["summary"]["failed"], len(REQUIRED_SERVICES))

    def test_os_error_is_redacted(self):
        runner = Mock(side_effect=PermissionError("private host detail"))
        result = _inspect_service("nginx.service", runner=runner, systemctl="systemctl")
        self.assertFalse(result["ok"])
        self.assertNotIn("private host detail", result["detail"])

    def test_report_does_not_echo_command_output(self):
        runner = Mock(return_value=Mock(
            returncode=0, stdout="loaded\nfailed\nfailed\ndisabled\n"
        ))
        report = audit_services(runner=runner, systemctl="systemctl")
        self.assertNotIn("secret", str(report))
        self.assertEqual([item["name"] for item in report["checks"]], list(REQUIRED_SERVICES))


if __name__ == "__main__":
    unittest.main()
