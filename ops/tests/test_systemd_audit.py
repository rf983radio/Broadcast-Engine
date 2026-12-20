import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from systemd_audit import audit_units, parse_unit


class SystemdAuditTests(unittest.TestCase):
    def fixture_units(self, root):
        service_names = (
            "rf983-control.service", "rf983-playout.service",
            "rf983-monitor.service", "rf983-watchdog.service",
        )
        for name in service_names:
            restart = "always" if name in {"rf983-monitor.service", "rf983-watchdog.service"} else "on-failure"
            extra = ""
            if name == "rf983-backup.service":
                continue
            (root / name).write_text(
                "[Service]\nUser=rf983\nGroup=rf983\nNoNewPrivileges=true\n"
                "PrivateTmp=true\nProtectSystem=strict\nProtectHome=true\nUMask=0077\n"
                f"Restart={restart}\nExecStart=/usr/bin/python3 /opt/rf983/task.py\n"
                "ReadWritePaths=/var/lib/rf983\n", encoding="utf-8")
        (root / "rf983-backup.service").write_text(
            "[Service]\nUser=rf983\nGroup=rf983\nNoNewPrivileges=true\n"
            "PrivateTmp=true\nProtectSystem=strict\nProtectHome=true\nUMask=0077\n"
            "Restart=no\nExecStart=/usr/bin/python3 /opt/rf983/backup.py\n"
            "ReadOnlyPaths=/var/lib/rf983\nReadWritePaths=/var/backups/rf983\n",
            encoding="utf-8")
        (root / "rf983-backup.timer").write_text(
            "[Timer]\nOnCalendar=*-*-* 02:20:00\nPersistent=true\n"
            "Unit=rf983-backup.service\n", encoding="utf-8")

    def test_parse_unit_sections_and_repeated_values(self):
        parsed = parse_unit("# comment\n[Service]\nUser=rf983\nRestart=on-failure\n")
        self.assertEqual(parsed["Service"]["User"], ["rf983"])
        self.assertEqual(parsed["Service"]["Restart"], ["on-failure"])

    def test_complete_unit_set_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture_units(root)
            report = audit_units(root)
            self.assertTrue(report["ready"], report["checks"])
            self.assertEqual(report["failed"], 0)

    def test_missing_unit_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture_units(root)
            (root / "rf983-watchdog.service").unlink()
            report = audit_units(root)
            self.assertFalse(report["ready"])
            self.assertTrue(any(x["name"] == "present_rf983-watchdog.service" and not x["ok"]
                                for x in report["checks"]))

    def test_wrong_service_identity_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture_units(root)
            path = root / "rf983-playout.service"
            path.write_text(path.read_text().replace("User=rf983", "User=root"))
            report = audit_units(root)
            self.assertFalse(report["ready"])
            self.assertTrue(any(x["name"] == "rf983-playout.service_User" and not x["ok"]
                                for x in report["checks"]))

    def test_unrestricted_writable_path_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture_units(root)
            path = root / "rf983-control.service"
            path.write_text(path.read_text().replace("/var/lib/rf983", "/"))
            self.assertFalse(audit_units(root)["ready"])

    def test_non_persistent_backup_timer_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture_units(root)
            path = root / "rf983-backup.timer"
            path.write_text(path.read_text().replace("Persistent=true", "Persistent=false"))
            report = audit_units(root)
            self.assertFalse(report["ready"])
            self.assertTrue(any(x["name"] == "backup_timer_persistent" and not x["ok"]
                                for x in report["checks"]))

    def test_backup_one_shot_service_does_not_require_restart_policy(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture_units(root)
            path = root / "rf983-backup.service"
            path.write_text(path.read_text().replace("Restart=no\\n", ""))
            report = audit_units(root)
            self.assertTrue(report["ready"], report["checks"])

    def test_backup_cannot_write_outside_backup_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture_units(root)
            path = root / "rf983-backup.service"
            path.write_text(path.read_text().replace(
                "ReadWritePaths=/var/backups/rf983",
                "ReadWritePaths=/var/backups/rf983 /var/lib/rf983"))
            report = audit_units(root)
            self.assertFalse(report["ready"])
            self.assertTrue(any(x["name"] == "backup_destination_write_only" and not x["ok"]
                                for x in report["checks"]))

    def test_wrong_backup_target_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture_units(root)
            path = root / "rf983-backup.timer"
            path.write_text(path.read_text().replace("rf983-backup.service", "other.service"))
            self.assertFalse(audit_units(root)["ready"])


if __name__ == "__main__":
    unittest.main()
