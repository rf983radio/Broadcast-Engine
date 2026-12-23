import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from effective_systemd_audit import (
    audit_effective_units, UNIT_POLICY, BASE_PROPERTIES, WATCHDOG_HARDENING,
)


def good(unit):
    policy = UNIT_POLICY[unit]
    values = {
        "LoadState": "loaded",
        "FragmentPath": f"/etc/systemd/system/{unit}",
        "NeedDaemonReload": "no",
        "User": "rf983",
        "Group": "rf983",
        "NoNewPrivileges": "yes",
        "PrivateTmp": "yes",
        "ProtectSystem": "strict",
        "ProtectHome": "yes",
        "UMask": "0077",
        "Restart": policy["restart"] or "no",
        "ReadWritePaths": " ".join(sorted(policy["rw"])),
        "ReadOnlyPaths": " ".join(sorted(policy["ro"])),
        "Type": policy.get("type", "simple"),
        "NotifyAccess": policy.get("notify_access", "main"),
        "WatchdogUSec": policy.get("watchdog", "0"),
    }
    if unit == "rf983-watchdog.service":
        values.update(WATCHDOG_HARDENING)
    return "".join(f"{key}={values[key]}\n" for key in (
        BASE_PROPERTIES + (tuple(WATCHDOG_HARDENING) if unit == "rf983-watchdog.service" else ())
    ))


class EffectiveSystemdAuditTests(unittest.TestCase):
    def test_all_units_pass(self):
        def run(command, **kwargs):
            return subprocess.CompletedProcess(command, 0, good(command[-1]), "")
        report = audit_effective_units(run)
        self.assertTrue(report["ready"], report["checks"])
        self.assertEqual(len(UNIT_POLICY), 7)

    def test_weakened_dropin_fails(self):
        def run(command, **kwargs):
            output = good(command[-1]).replace("ProtectSystem=strict", "ProtectSystem=full")
            return subprocess.CompletedProcess(command, 0, output, "")
        report = audit_effective_units(run)
        self.assertFalse(report["ready"])
        self.assertIn("rf983-control.service_ProtectSystem",
                      [item["name"] for item in report["checks"] if not item["ok"]])

    def test_extra_writable_path_fails(self):
        def run(command, **kwargs):
            output = good(command[-1])
            if command[-1] == "rf983-playout.service":
                output = output.replace(
                    "ReadWritePaths=/var/lib/rf983",
                    "ReadWritePaths=/var/lib/rf983 /etc",
                )
            return subprocess.CompletedProcess(command, 0, output, "")
        report = audit_effective_units(run)
        self.assertFalse(report["ready"])
        self.assertIn("rf983-playout.service_ReadWritePaths",
                      [item["name"] for item in report["checks"] if not item["ok"]])

    def test_root_identity_fails(self):
        def run(command, **kwargs):
            output = good(command[-1]).replace("User=rf983", "User=root")
            return subprocess.CompletedProcess(command, 0, output, "")
        report = audit_effective_units(run)
        self.assertFalse(report["ready"])
        self.assertIn("rf983-control.service_User",
                      [item["name"] for item in report["checks"] if not item["ok"]])

    def test_timeout_fails_closed(self):
        def run(command, **kwargs):
            raise subprocess.TimeoutExpired(command, kwargs.get("timeout"))
        report = audit_effective_units(run)
        self.assertFalse(report["ready"])
        self.assertEqual(report["failed"], len(UNIT_POLICY))

    def test_disabled_effective_playout_watchdog_fails(self):
        def run(command, **kwargs):
            output = good(command[-1])
            if command[-1] == "rf983-playout.service":
                output = output.replace("WatchdogUSec=30s", "WatchdogUSec=0")
            return subprocess.CompletedProcess(command, 0, output, "")
        report = audit_effective_units(run)
        self.assertFalse(report["ready"])
        self.assertIn("rf983-playout.service_WatchdogUSec",
                      [item["name"] for item in report["checks"] if not item["ok"]])

    def test_missing_properties_fail_closed(self):
        def run(command, **kwargs):
            return subprocess.CompletedProcess(command, 0, "LoadState=loaded\n", "")
        report = audit_effective_units(run)
        self.assertFalse(report["ready"])
        self.assertTrue(any(
            item["name"].endswith("_properties_complete") and not item["ok"]
            for item in report["checks"]
        ))

    def test_watchdog_network_capabilities_are_restricted(self):
        def run(command, **kwargs):
            output = good(command[-1])
            if command[-1] == "rf983-watchdog.service":
                output = output.replace(
                    "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6",
                    "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK",
                )
            return subprocess.CompletedProcess(command, 0, output, "")
        report = audit_effective_units(run)
        self.assertFalse(report["ready"])
        self.assertIn("rf983-watchdog.service_RestrictAddressFamilies",
                      [item["name"] for item in report["checks"] if not item["ok"]])

    def test_watchdog_kernel_protection_cannot_be_weakened(self):
        def run(command, **kwargs):
            output = good(command[-1])
            if command[-1] == "rf983-watchdog.service":
                output = output.replace("ProtectKernelLogs=yes", "ProtectKernelLogs=no")
            return subprocess.CompletedProcess(command, 0, output, "")
        report = audit_effective_units(run)
        self.assertFalse(report["ready"])
        self.assertIn("rf983-watchdog.service_ProtectKernelLogs",
                      [item["name"] for item in report["checks"] if not item["ok"]])

    def test_watchdog_missing_sandbox_property_fails_closed(self):
        def run(command, **kwargs):
            output = good(command[-1])
            if command[-1] == "rf983-watchdog.service":
                output = output.replace("MemoryDenyWriteExecute=yes\n", "")
            return subprocess.CompletedProcess(command, 0, output, "")
        report = audit_effective_units(run)
        self.assertFalse(report["ready"])
        self.assertIn("rf983-watchdog.service_properties_complete",
                      [item["name"] for item in report["checks"] if not item["ok"]])



    def test_watchdog_unit_template_contains_every_required_sandbox_setting(self):
        unit_path = Path(__file__).resolve().parents[1] / "rf983-watchdog.service"
        source = unit_path.read_text(encoding="utf-8")
        configured = {}
        for line in source.splitlines():
            if not line or line.lstrip().startswith(("#", ";")) or "=" not in line:
                continue
            key, value = line.split("=", 1)
            configured[key.strip()] = value.strip()
        expected = {
            "PrivateDevices": "true",
            "ProtectKernelTunables": "true",
            "ProtectKernelModules": "true",
            "ProtectKernelLogs": "true",
            "ProtectControlGroups": "true",
            "ProtectClock": "true",
            "ProtectProc": "invisible",
            "ProcSubset": "pid",
            "RestrictSUIDSGID": "true",
            "RestrictRealtime": "true",
            "RestrictNamespaces": "true",
            "LockPersonality": "true",
            "MemoryDenyWriteExecute": "true",
            "SystemCallArchitectures": "native",
            "CapabilityBoundingSet": "",
            "AmbientCapabilities": "",
            "RestrictAddressFamilies": "AF_UNIX AF_INET AF_INET6",
        }
        for key, value in expected.items():
            with self.subTest(property=key):
                self.assertEqual(configured.get(key), value)


if __name__ == "__main__":
    unittest.main()
