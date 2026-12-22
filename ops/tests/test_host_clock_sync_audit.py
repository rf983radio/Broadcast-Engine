import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from host_clock_sync_audit import audit_clock_sync


class HostClockSyncAuditTests(unittest.TestCase):
    def runner_for(self, responses):
        calls = []
        def runner(command):
            calls.append(command)
            value = responses.get(command[0])
            if isinstance(value, Exception):
                raise value
            return value
        return runner, calls

    @staticmethod
    def result(stdout="", returncode=0):
        return subprocess.CompletedProcess([], returncode, stdout, "")

    def test_systemd_synchronized_clock_passes_without_changing_host(self):
        runner, calls = self.runner_for({"timedatectl": self.result("yes\n")})
        report = audit_clock_sync(runner=runner)
        self.assertTrue(report["ok"])
        self.assertEqual(report["source"], "systemd-timesyncd")
        self.assertEqual(calls, [["timedatectl", "show", "--property=NTPSynchronized", "--value"]])

    def test_systemd_unsynchronized_clock_fails_closed(self):
        runner, _ = self.runner_for({"timedatectl": self.result("no\n")})
        report = audit_clock_sync(runner=runner)
        self.assertFalse(report["ok"])
        self.assertFalse(report["checks"][0]["ok"])

    def test_unknown_systemd_output_falls_back_to_chrony(self):
        output = "Leap status     : Normal\nSystem time     : 0.000120 seconds slow of NTP time\n"
        runner, calls = self.runner_for({"timedatectl": self.result("unknown"), "chronyc": self.result(output)})
        report = audit_clock_sync(runner=runner)
        self.assertTrue(report["ok"])
        self.assertEqual(report["source"], "chrony")
        self.assertEqual(len(calls), 2)

    def test_chrony_offset_over_limit_fails(self):
        output = "Leap status : Normal\nSystem time : 0.900000 seconds fast of NTP time\n"
        runner, _ = self.runner_for({"timedatectl": self.result("unknown"), "chronyc": self.result(output)})
        self.assertFalse(audit_clock_sync(runner=runner)["ok"])

    def test_chrony_abnormal_leap_status_fails(self):
        output = "Leap status : Not synchronised\nSystem time : 0.000100 seconds slow of NTP time\n"
        runner, _ = self.runner_for({"timedatectl": self.result("unknown"), "chronyc": self.result(output)})
        self.assertFalse(audit_clock_sync(runner=runner)["ok"])

    def test_missing_commands_fail_closed(self):
        runner, _ = self.runner_for({"timedatectl": FileNotFoundError(), "chronyc": FileNotFoundError()})
        report = audit_clock_sync(runner=runner)
        self.assertFalse(report["ok"])
        self.assertEqual(report["source"], "unavailable")

    def test_nonzero_command_exit_falls_back_and_fails_closed(self):
        runner, _ = self.runner_for({
            "timedatectl": self.result("", 1),
            "chronyc": self.result("", 1),
        })
        self.assertFalse(audit_clock_sync(runner=runner)["ok"])

    def test_offset_limit_is_validated(self):
        runner, _ = self.runner_for({"timedatectl": self.result("yes")})
        for value in (0, -1, 5.1, True):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    audit_clock_sync(runner=runner, max_offset_seconds=value)


if __name__ == "__main__":
    unittest.main()
