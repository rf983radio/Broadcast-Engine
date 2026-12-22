import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from recovery_controller import (
    ALLOWED_UNIT, _empty_state, _write_state, recovery_decision, run_controller,
)


class RecoveryDecisionTests(unittest.TestCase):
    def test_active_service_is_never_restarted(self):
        self.assertEqual(recovery_decision(_empty_state(), "active", 1000)["reason"],
                         "service_already_active")

    def test_transitional_or_unknown_service_state_is_never_restarted(self):
        for value in ("activating", "deactivating", "reloading", "unknown"):
            with self.subTest(value=value):
                self.assertFalse(recovery_decision(_empty_state(), value, 1000)["eligible"])

    def test_only_inactive_and_failed_are_eligible(self):
        for value in ("inactive", "failed"):
            with self.subTest(value=value):
                self.assertTrue(recovery_decision(_empty_state(), value, 1000)["eligible"])

    def test_circuit_breaker_opens_after_three_attempts_in_window(self):
        state = {"schema_version": 1, "attempts": [200, 300, 400], "last_attempt": 400}
        result = recovery_decision(state, "failed", 1000)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["reason"], "circuit_breaker_open")

    def test_exponential_cooldown_is_bounded(self):
        state = {"schema_version": 1, "attempts": [900, 950], "last_attempt": 950}
        result = recovery_decision(state, "failed", 970)
        self.assertEqual(result["reason"], "backoff_cooldown")
        self.assertEqual(result["retry_after"], 40)

    def test_old_attempts_expire_from_window(self):
        state = {"schema_version": 1, "attempts": [1, 2, 3], "last_attempt": 3}
        result = recovery_decision(state, "failed", 2000)
        self.assertTrue(result["eligible"])

    def test_future_attempt_timestamp_fails_closed(self):
        state = {"schema_version": 1, "attempts": [2000], "last_attempt": 2000}
        result = recovery_decision(state, "failed", 1000)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["reason"], "recovery_state_clock_invalid")

    def test_future_last_attempt_fails_closed_even_without_recent_attempts(self):
        state = {"schema_version": 1, "attempts": [], "last_attempt": 2000}
        result = recovery_decision(state, "failed", 1000)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["reason"], "recovery_state_clock_invalid")


class RecoveryControllerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.state = root / "state.json"
        self.lock = root / "controller.lock"

    def tearDown(self):
        self.temp.cleanup()

    def runner_for(self, active="failed", restart_code=0):
        calls = []
        def runner(command, **kwargs):
            calls.append(command)
            if command[1] == "show":
                return subprocess.CompletedProcess(command, 0, active + "\n", "")
            return subprocess.CompletedProcess(command, restart_code, "", "")
        return runner, calls

    def test_dry_run_never_restarts_or_writes_budget(self):
        runner, calls = self.runner_for()
        report = run_controller(state_path=self.state, lock_path=self.lock,
                                now_fn=lambda: 1000, runner=runner)
        self.assertTrue(report["ok"])
        self.assertEqual(report["action"], "restart_would_be_allowed")
        self.assertEqual(len(calls), 1)
        self.assertFalse(self.state.exists())

    def test_automatic_recovery_is_disabled_by_default(self):
        runner, calls = self.runner_for()
        report = run_controller(apply=True, automatic=True,
                                auto_recovery_enabled=False,
                                state_path=self.state, lock_path=self.lock,
                                now_fn=lambda: 1000, runner=runner)
        self.assertEqual(report["reason"], "automatic_recovery_disabled")
        self.assertEqual(report["action"], "none")
        self.assertEqual(calls, [])
        self.assertFalse(self.state.exists())

    def test_automatic_recovery_never_restarts_inactive_service(self):
        runner, calls = self.runner_for(active="inactive")
        report = run_controller(apply=True, automatic=True,
                                auto_recovery_enabled=True,
                                state_path=self.state, lock_path=self.lock,
                                now_fn=lambda: 1000, runner=runner)
        self.assertEqual(report["reason"], "inactive_service_not_auto_restarted")
        self.assertEqual(report["action"], "none")
        self.assertEqual(len(calls), 1)
        self.assertFalse(self.state.exists())

    def test_opted_in_automatic_recovery_restarts_only_failed_playout(self):
        runner, calls = self.runner_for(active="failed")
        report = run_controller(apply=True, automatic=True,
                                auto_recovery_enabled=True,
                                state_path=self.state, lock_path=self.lock,
                                now_fn=lambda: 1000, runner=runner)
        self.assertEqual(report["mode"], "automatic_apply")
        self.assertEqual(report["action"], "restart_requested")
        self.assertEqual(calls[1], ["systemctl", "restart", ALLOWED_UNIT])

    def test_apply_records_attempt_before_restart(self):
        runner, calls = self.runner_for()
        report = run_controller(apply=True, state_path=self.state, lock_path=self.lock,
                                now_fn=lambda: 1000, runner=runner)
        self.assertTrue(report["ok"])
        self.assertEqual(report["action"], "restart_requested")
        self.assertEqual(calls[1], ["systemctl", "restart", ALLOWED_UNIT])
        saved = json.loads(self.state.read_text())
        self.assertEqual(saved["attempts"], [1000])
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)

    def test_restart_failure_still_consumes_budget(self):
        runner, calls = self.runner_for(restart_code=1)
        report = run_controller(apply=True, state_path=self.state, lock_path=self.lock,
                                now_fn=lambda: 1000, runner=runner)
        self.assertFalse(report["ok"])
        self.assertEqual(report["action"], "restart_failed")
        self.assertEqual(json.loads(self.state.read_text())["attempts"], [1000])

    def test_active_service_does_not_restart(self):
        runner, calls = self.runner_for(active="active")
        report = run_controller(apply=True, state_path=self.state, lock_path=self.lock,
                                now_fn=lambda: 1000, runner=runner)
        self.assertEqual(report["action"], "none")
        self.assertEqual(len(calls), 1)
        self.assertFalse(self.state.exists())

    def test_unallowlisted_unit_rejected_before_systemctl(self):
        runner, calls = self.runner_for()
        with self.assertRaises(ValueError):
            run_controller(apply=True, unit="sshd.service", state_path=self.state,
                           lock_path=self.lock, now_fn=lambda: 1000, runner=runner)
        self.assertEqual(calls, [])

    def test_corrupt_state_fails_closed_without_restart(self):
        self.state.write_text("{broken")
        runner, calls = self.runner_for()
        with self.assertRaisesRegex(ValueError, "recovery_state_unreadable"):
            run_controller(apply=True, state_path=self.state, lock_path=self.lock,
                           now_fn=lambda: 1000, runner=runner)
        self.assertEqual(len(calls), 0)

    def test_systemd_query_failure_never_restarts(self):
        calls = []
        def runner(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 1, "", "")
        with self.assertRaisesRegex(RuntimeError, "systemd_state_query_failed"):
            run_controller(apply=True, state_path=self.state, lock_path=self.lock,
                           now_fn=lambda: 1000, runner=runner)
        self.assertEqual(len(calls), 1)


    def test_systemd_query_timeout_fails_closed_without_traceback_or_restart(self):
        calls = []
        def runner(command, **kwargs):
            calls.append(command)
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        with self.assertRaisesRegex(RuntimeError, "systemd_state_query_failed"):
            run_controller(apply=True, state_path=self.state, lock_path=self.lock,
                           now_fn=lambda: 1000, runner=runner)
        self.assertEqual(len(calls), 1)
        self.assertFalse(self.state.exists())

    def test_circuit_breaker_blocks_fourth_restart(self):
        _write_state(self.state, {"schema_version": 1,
                                  "attempts": [200, 300, 400],
                                  "last_attempt": 400})
        runner, calls = self.runner_for()
        report = run_controller(apply=True, state_path=self.state, lock_path=self.lock,
                                now_fn=lambda: 1000, runner=runner)
        self.assertEqual(report["reason"], "circuit_breaker_open")
        self.assertEqual(report["action"], "none")
        self.assertEqual(len(calls), 1)

    def test_cooldown_blocks_restart(self):
        _write_state(self.state, {"schema_version": 1, "attempts": [990],
                                  "last_attempt": 990})
        runner, calls = self.runner_for()
        report = run_controller(apply=True, state_path=self.state, lock_path=self.lock,
                                now_fn=lambda: 1000, runner=runner)
        self.assertEqual(report["reason"], "backoff_cooldown")
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
