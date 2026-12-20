import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from readiness_report import collect_readiness, load_environment_file


class ReadinessReportTests(unittest.TestCase):
    def test_environment_file_parser_does_not_execute_shell(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_HOST=127.0.0.1\nRF983_OPERATOR_TOKEN='abc=123'\n"
                            "BAD-NAME=ignored\n", encoding="utf-8")
            path.chmod(0o640)
            values, checks = load_environment_file(path)
            self.assertEqual(values["RF983_HOST"], "127.0.0.1")
            self.assertEqual(values["RF983_OPERATOR_TOKEN"], "abc=123")
            self.assertNotIn("BAD-NAME", values)
            self.assertTrue(any(not x["ok"] for x in checks))

    def test_missing_environment_file_fails_closed(self):
        values, checks = load_environment_file("/no/such/rf983.env")
        self.assertEqual(values, {})
        self.assertFalse(checks[0]["ok"])

    def test_process_environment_overrides_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_HOST=127.0.0.1\n", encoding="utf-8")
            path.chmod(0o640)
            seen = {}
            def host(env):
                seen.update(env)
                return {"ready": True, "checks": [{"name": "host", "ok": True, "detail": "ok"}]}
            report = collect_readiness(
                env_file=path, unit_dir=directory,
                process_env={"RF983_HOST": "localhost"},
                host_check=host,
                deployment_check=lambda env, check_filesystem: [],
                units_check=lambda directory: {"ready": True, "checks": [
                    {"name": "units", "ok": True, "detail": "ok"}]},
                icecast_check=lambda path, source_url: {"ready": True, "checks": [
                    {"name": "icecast", "ok": True, "detail": "ok"}]},
            )
            self.assertEqual(seen["RF983_HOST"], "localhost")
            self.assertTrue(report["ready"])

    def test_any_failed_section_blocks_overall_readiness(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_HOST=127.0.0.1\n", encoding="utf-8")
            path.chmod(0o640)
            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={},
                host_check=lambda env: {"ready": False, "checks": [
                    {"name": "icecast", "ok": False, "detail": "inactive"}]},
                deployment_check=lambda env, check_filesystem: ["token missing"],
                units_check=lambda directory: {"ready": True, "checks": [
                    {"name": "unit", "ok": True, "detail": "ok"}]},
                icecast_check=lambda path, source_url: {"ready": True, "checks": [
                    {"name": "icecast", "ok": True, "detail": "ok"}]},
            )
            self.assertFalse(report["ready"])
            self.assertGreaterEqual(report["failed"], 2)

    def test_secret_values_are_not_in_report(self):
        secret = "super-secret-test-value"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text(f"RF983_OPERATOR_TOKEN={secret}\n", encoding="utf-8")
            path.chmod(0o640)
            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={},
                host_check=lambda env: {"ready": False, "checks": [
                    {"name": "token", "ok": False, "detail": "token invalid"}]},
                deployment_check=lambda env, check_filesystem: ["token invalid"],
                units_check=lambda directory: {"ready": True, "checks": []},
                icecast_check=lambda path, source_url: {"ready": True, "checks": []},
            )
            self.assertNotIn(secret, str(report))



    def test_require_running_adds_runtime_section_and_blocks_when_services_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_HOST=127.0.0.1\\n", encoding="utf-8")
            path.chmod(0o640)
            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={},
                host_check=lambda env: {"ready": True, "checks": [
                    {"name": "host", "ok": True, "detail": "ok"}]},
                deployment_check=lambda env, check_filesystem: [],
                units_check=lambda directory: {"ready": True, "checks": [
                    {"name": "units", "ok": True, "detail": "ok"}]},
                icecast_check=lambda path, source_url: {"ready": True, "checks": []},
                require_running=True,
                runtime_security_check=lambda: {"ready": True, "checks": []},
                runtime_check=lambda: {"ready": False, "checks": [
                    {"name": "rf983-playout.service_is-active", "ok": False,
                     "detail": "rf983-playout.service is not is-active"}]},
            )
            self.assertIn("runtime_services", report["sections"])
            self.assertFalse(report["ready"])
            self.assertEqual(report["schema_version"], 3)

    def test_runtime_section_is_omitted_before_activation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_HOST=127.0.0.1\\n", encoding="utf-8")
            path.chmod(0o640)
            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={},
                host_check=lambda env: {"ready": True, "checks": []},
                deployment_check=lambda env, check_filesystem: [],
                units_check=lambda directory: {"ready": True, "checks": []},
            )
            self.assertNotIn("runtime_services", report["sections"])


if __name__ == "__main__":
    unittest.main()
