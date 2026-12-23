from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
CLOUD = ROOT / "cloud"


class ComposeBootUnitTests(unittest.TestCase):
    def test_compose_stack_has_systemd_boot_supervision(self):
        unit = (CLOUD / "systemd" / "rf983-cloud-compose.service").read_text(encoding="utf-8")
        self.assertIn("Requires=docker.service", unit)
        self.assertIn("After=docker.service network-online.target", unit)
        self.assertIn("Type=oneshot", unit)
        self.assertIn("RemainAfterExit=yes", unit)
        self.assertIn("WantedBy=multi-user.target", unit)

    def test_compose_boot_unit_validates_config_before_start(self):
        unit = (CLOUD / "systemd" / "rf983-cloud-compose.service").read_text(encoding="utf-8")
        lines = [line for line in unit.splitlines() if line.startswith("ExecStartPre=")]
        self.assertEqual(len(lines), 3)
        self.assertIn("test -r /opt/rf983/Broadcast-Engine/cloud/.env", lines[0])
        self.assertIn("compose_image_pin_audit.py", lines[1])
        self.assertIn("--env-file /opt/rf983/Broadcast-Engine/cloud/.env", lines[1])
        self.assertIn("config --quiet", lines[2])

    def test_start_and_stop_use_same_stack_without_destroying_volumes(self):
        unit = (CLOUD / "systemd" / "rf983-cloud-compose.service").read_text(encoding="utf-8")
        start = next(line for line in unit.splitlines() if line.startswith("ExecStart="))
        stop = next(line for line in unit.splitlines() if line.startswith("ExecStop="))
        for token in ("--env-file cloud/.env", "-f cloud/compose.yaml"):
            self.assertIn(token, start)
            self.assertIn(token, stop)
        self.assertIn(" up -d", start)
        self.assertIn(" stop", stop)
        self.assertNotIn(" down", stop)
        self.assertNotIn("--volumes", stop)
        self.assertNotIn("--remove-orphans", start)

    def test_unit_is_hardened_and_does_not_run_as_application_user(self):
        unit = (CLOUD / "systemd" / "rf983-cloud-compose.service").read_text(encoding="utf-8")
        for setting in (
            "User=root", "NoNewPrivileges=true", "PrivateTmp=true",
            "ProtectSystem=strict", "ProtectHome=true",
            "ProtectKernelTunables=true", "ProtectKernelModules=true",
            "ProtectControlGroups=true", "RestrictAddressFamilies=AF_UNIX",
        ):
            self.assertIn(setting, unit)
        self.assertNotIn("Group=docker", unit)

    def test_compose_services_have_container_restart_policies(self):
        compose = (CLOUD / "compose.yaml").read_text(encoding="utf-8")
        self.assertEqual(compose.count("restart: unless-stopped"), 4)


if __name__ == "__main__":
    unittest.main()
