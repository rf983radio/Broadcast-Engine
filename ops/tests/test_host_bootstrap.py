import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from host_bootstrap import DIRECTORIES, REPO_PATH, UNIT_NAMES, build_plan, execute_plan, package_commands, run_package_install


class HostBootstrapTests(unittest.TestCase):
    def test_debian_and_ubuntu_package_commands(self):
        for distro in ("debian", "ubuntu"):
            commands = package_commands(distro)
            self.assertEqual(commands[0], ["apt-get", "update"])
            self.assertIn("icecast2", commands[1])
            self.assertIn("ffmpeg", commands[1])
            self.assertIn("nginx", commands[1])

    def test_unknown_distribution_rejected(self):
        with self.assertRaises(ValueError):
            package_commands("fedora")

    def test_plan_requires_canonical_checkout_path(self):
        with self.assertRaises(ValueError):
            build_plan("/tmp/Broadcast-Engine")

    def test_plan_has_expected_units_and_directories(self):
        self.assertEqual(len(UNIT_NAMES), 12)
        self.assertIn("rf983-egress.service", UNIT_NAMES)
        self.assertIn("rf983-egress.timer", UNIT_NAMES)
        self.assertIn("rf983-recovery.service", UNIT_NAMES)
        self.assertIn("rf983-recovery.timer", UNIT_NAMES)
        self.assertIn(("/var/backups/rf983", "0700"), DIRECTORIES)
        self.assertIn(("/var/backups/rf983/media", "0700"), DIRECTORIES)
        self.assertEqual(REPO_PATH.as_posix(), "/opt/rf983/Broadcast-Engine")

    def test_plan_installs_recovery_controller_as_root_owned_executable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            required = [
                root / "engine" / "server.py",
                root / "engine" / "playout.py",
                root / "ops" / "rf983.env.example",
                root / "ops" / "recovery_controller.py",
                *(root / "ops" / name for name in UNIT_NAMES),
            ]
            for path in required:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("# test fixture\\n", encoding="utf-8")
            with unittest.mock.patch("host_bootstrap.REPO_PATH", root):
                commands = build_plan(root)
            expected = ["install", "-o", "root", "-g", "root", "-m", "0755",
                        str(root / "ops" / "recovery_controller.py"),
                        "/usr/local/libexec/rf983-recovery-controller.py"]
            self.assertIn(expected, commands)

    def test_execute_plan_skips_existing_env_file(self):
        calls = []
        def runner(command, **kwargs):
            calls.append(command)
            result = Mock()
            result.returncode = 2 if command[0] == "getent" else 0
            return result
        execute_plan(
            [["getent", "passwd", "rf983"],
             ["useradd", "--system", "--user-group", "rf983"],
             ["install", "-o", "root", "-g", "rf983", "-m", "0640",
              "/source/rf983.env.example", "/etc/rf983/rf983.env"],
             ["systemctl", "daemon-reload"]],
            run=runner,
            exists=lambda path: str(path) == "/etc/rf983/rf983.env",
        )
        self.assertEqual([c[0] for c in calls], ["getent", "useradd", "systemctl"])

    def test_execute_plan_stops_on_failure(self):
        calls = []
        def runner(command, **kwargs):
            calls.append(command)
            result = Mock()
            result.returncode = 1
            return result
        with self.assertRaises(RuntimeError):
            execute_plan([["install", "-d", "/var/lib/rf983"],
                          ["systemctl", "daemon-reload"]], run=runner, exists=lambda _: False)
        self.assertEqual(len(calls), 1)

    def test_existing_service_account_skips_useradd(self):
        calls = []
        def runner(command, **kwargs):
            calls.append(command)
            result = Mock()
            result.returncode = 0
            return result
        execute_plan([["getent", "passwd", "rf983"],
                      ["useradd", "--system", "rf983"]], run=runner)
        self.assertEqual([c[0] for c in calls], ["getent"])

    def test_missing_service_account_is_created(self):
        calls = []
        def runner(command, **kwargs):
            calls.append(command)
            result = Mock()
            result.returncode = 2 if command[0] == "getent" else 0
            return result
        execute_plan([["getent", "passwd", "rf983"],
                      ["useradd", "--system", "rf983"]], run=runner)
        self.assertEqual([c[0] for c in calls], ["getent", "useradd"])

    def test_package_install_policy_is_valid_executable_shell_script(self):
        with tempfile.TemporaryDirectory() as directory:
            policy = Path(directory) / "policy-rc.d"
            observed = []
            def runner(command, **kwargs):
                content = policy.read_text(encoding="utf-8")
                syntax = subprocess.run(["sh", "-n", str(policy)], check=False)
                observed.append((command, content, kwargs["env"]["DEBIAN_FRONTEND"],
                                 syntax.returncode))
                result = Mock()
                result.returncode = 0
                return result
            result = run_package_install(["apt-get", "install", "-y", "icecast2"],
                                         run=runner, policy_path=policy)
            self.assertEqual(result.returncode, 0)
            expected = "#!/bin/sh\n# Temporary RF983 bootstrap guard\nexit 101\n"
            self.assertEqual(observed[0][1], expected)
            self.assertEqual(observed[0][2], "noninteractive")
            self.assertEqual(observed[0][3], 0)
            self.assertFalse(policy.exists())

    def test_package_install_preserves_existing_service_policy(self):
        with tempfile.TemporaryDirectory() as directory:
            policy = Path(directory) / "policy-rc.d"
            policy.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            def runner(command, **kwargs):
                self.assertEqual(policy.read_text(encoding="utf-8"), "#!/bin/sh\nexit 0\n")
                result = Mock()
                result.returncode = 0
                return result
            run_package_install(["apt-get", "install", "-y", "nginx"],
                                run=runner, policy_path=policy)
            self.assertEqual(policy.read_text(encoding="utf-8"), "#!/bin/sh\nexit 0\n")

    def test_package_install_removes_temporary_policy_after_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            policy = Path(directory) / "policy-rc.d"
            def runner(command, **kwargs):
                result = Mock()
                result.returncode = 100
                return result
            result = run_package_install(["apt-get", "install", "-y", "ffmpeg"],
                                         run=runner, policy_path=policy)
            self.assertEqual(result.returncode, 100)
            self.assertFalse(policy.exists())

    def test_package_install_removes_policy_when_runner_raises(self):
        with tempfile.TemporaryDirectory() as directory:
            policy = Path(directory) / "policy-rc.d"
            def runner(command, **kwargs):
                raise OSError("simulated apt failure")
            with self.assertRaises(OSError):
                run_package_install(["apt-get", "install", "-y", "nginx"],
                                    run=runner, policy_path=policy)
            self.assertFalse(policy.exists())


if __name__ == "__main__":
    unittest.main()
