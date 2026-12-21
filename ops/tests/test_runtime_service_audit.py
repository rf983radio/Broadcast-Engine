import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runtime_service_audit import REQUIRED_ACTIVE, audit_runtime_services


class RuntimeServiceAuditTests(unittest.TestCase):
    def test_all_required_units_must_be_active_and_enabled(self):
        calls = []
        def runner(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0)
        report = audit_runtime_services(runner)
        self.assertTrue(report["ready"], report["checks"])
        self.assertEqual(len(report["checks"]), len(REQUIRED_ACTIVE) * 2)
        self.assertEqual(len(calls), len(REQUIRED_ACTIVE) * 2)

    def test_inactive_playout_blocks_readiness(self):
        def runner(command, **kwargs):
            failed = command[1] == "is-active" and command[3] == "rf983-playout.service"
            return subprocess.CompletedProcess(command, 3 if failed else 0)
        report = audit_runtime_services(runner)
        self.assertFalse(report["ready"])
        failed = [item for item in report["checks"] if not item["ok"]]
        self.assertEqual([item["name"] for item in failed],
                         ["rf983-playout.service_is-active"])

    def test_disabled_backup_timer_blocks_readiness(self):
        def runner(command, **kwargs):
            failed = command[1] == "is-enabled" and command[3] == "rf983-media-backup.timer"
            return subprocess.CompletedProcess(command, 1 if failed else 0)
        report = audit_runtime_services(runner)
        self.assertFalse(report["ready"])
        self.assertTrue(any(item["name"] == "rf983-media-backup.timer_is-enabled"
                            for item in report["checks"] if not item["ok"]))

    def test_missing_systemctl_fails_closed_without_leaking_exception(self):
        def runner(command, **kwargs):
            raise FileNotFoundError("systemctl unavailable; secret=never-report")
        report = audit_runtime_services(runner)
        self.assertFalse(report["ready"])
        self.assertNotIn("secret", str(report))
        self.assertEqual(report["failed"], len(REQUIRED_ACTIVE) * 2)

    def test_timeout_fails_closed(self):
        def runner(command, **kwargs):
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        report = audit_runtime_services(runner)
        self.assertFalse(report["ready"])
        self.assertEqual(report["failed"], len(REQUIRED_ACTIVE) * 2)


if __name__ == "__main__":
    unittest.main()
