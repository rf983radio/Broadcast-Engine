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
            "rf983-monitor.service", "rf983-watchdog.service", "rf983-egress.service",
        )
        for name in service_names:
            restart = "always" if name in {"rf983-monitor.service", "rf983-watchdog.service"} else "on-failure"
            writable = "/var/lib/rf983 /var/log/rf983" if name == "rf983-watchdog.service" else "/var/lib/rf983"
            notify = "Type=notify\nNotifyAccess=main\nWatchdogSec=30s\n" if name == "rf983-playout.service" else ""
            restart_line = "" if name == "rf983-egress.service" else f"Restart={restart}\\n"
            read_only = "ReadOnlyPaths=/opt/rf983/Broadcast-Engine\\n" if name == "rf983-egress.service" else ""
            (root / name).write_text(
                "[Service]\\n" + notify + "User=rf983\\nGroup=rf983\\nNoNewPrivileges=true\\n"
                "PrivateTmp=true\\nProtectSystem=strict\\nProtectHome=true\\nUMask=0077\\n"
                + restart_line + "ExecStart=/usr/bin/python3 /opt/rf983/task.py\\n"
                + read_only + f"ReadWritePaths={writable}\\n", encoding="utf-8")

        for name, source, destination in (
            ("rf983-backup.service", "/var/lib/rf983", "/var/backups/rf983"),
            ("rf983-media-backup.service", "/var/lib/rf983/media", "/var/backups/rf983/media"),
        ):
            (root / name).write_text(
                "[Service]\nUser=rf983\nGroup=rf983\nNoNewPrivileges=true\n"
                "PrivateTmp=true\nProtectSystem=strict\nProtectHome=true\nUMask=0077\n"
                f"ExecStart=/usr/bin/python3 /opt/rf983/{name}.py\n"
                f"ReadOnlyPaths={source}\nReadWritePaths={destination}\n", encoding="utf-8")

        for name, target, calendar in (
            ("rf983-backup.timer", "rf983-backup.service", "*-*-* 02:20:00"),
            ("rf983-media-backup.timer", "rf983-media-backup.service", "Sun *-*-* 03:40:00"),
            ("rf983-egress.timer", "rf983-egress.service", "*:0/15"),
        ):
            (root / name).write_text(
                f"[Timer]\nOnCalendar={calendar}\nPersistent=true\nUnit={target}\n",
                encoding="utf-8")

    def test_parse_unit_sections_and_repeated_values(self):
        parsed = parse_unit("# comment\n[Service]\nUser=rf983\nRestart=on-failure\n")
        self.assertEqual(parsed["Service"]["User"], ["rf983"])
        self.assertEqual(parsed["Service"]["Restart"], ["on-failure"])

    def test_complete_ten_unit_set_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture_units(root)
            report = audit_units(root)
            self.assertTrue(report["ready"], report["checks"])
            self.assertEqual(report["failed"], 0)
            self.assertEqual(report["schema_version"], 2)
            self.assertEqual(len([x for x in report["checks"] if x["name"].startswith("present_")]), 10)

    def test_missing_media_backup_timer_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture_units(root)
            (root / "rf983-media-backup.timer").unlink()
            report = audit_units(root)
            self.assertFalse(report["ready"])
            self.assertTrue(any(x["name"] == "present_rf983-media-backup.timer" and not x["ok"]
                                for x in report["checks"]))

    def test_playout_requires_systemd_watchdog(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture_units(root)
            path = root / "rf983-playout.service"
            path.write_text(path.read_text().replace("WatchdogSec=30s\n", ""))
            report = audit_units(root)
            self.assertFalse(report["ready"])
            self.assertTrue(any(x["name"] == "rf983-playout.service_WatchdogSec" and not x["ok"]
                                for x in report["checks"]))

    def test_wrong_playout_notify_type_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture_units(root)
            path = root / "rf983-playout.service"
            path.write_text(path.read_text().replace("Type=notify", "Type=simple"))
            report = audit_units(root)
            self.assertFalse(report["ready"])
            self.assertTrue(any(x["name"] == "rf983-playout.service_Type" and not x["ok"]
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
            self.assertTrue(any(x["name"] == "rf983-backup.timer_persistent" and not x["ok"]
                                for x in report["checks"]))

    def test_one_shot_services_do_not_require_restart_policy(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture_units(root)
            for name in ("rf983-backup.service", "rf983-media-backup.service"):
                path = root / name
                path.write_text("\n".join(line for line in path.read_text().splitlines()
                                           if not line.startswith("Restart=")))
            report = audit_units(root)
            self.assertTrue(report["ready"], report["checks"])

    def test_state_backup_cannot_write_outside_backup_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture_units(root)
            path = root / "rf983-backup.service"
            path.write_text(path.read_text().replace(
                "ReadWritePaths=/var/backups/rf983",
                "ReadWritePaths=/var/backups/rf983 /var/lib/rf983"))
            report = audit_units(root)
            self.assertFalse(report["ready"])
            self.assertTrue(any(x["name"] == "rf983-backup.service_destination_write_only" and not x["ok"]
                                for x in report["checks"]))

    def test_media_backup_cannot_write_outside_media_backup_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture_units(root)
            path = root / "rf983-media-backup.service"
            path.write_text(path.read_text().replace(
                "ReadWritePaths=/var/backups/rf983/media",
                "ReadWritePaths=/var/backups/rf983/media /var/lib/rf983/media"))
            report = audit_units(root)
            self.assertFalse(report["ready"])
            self.assertTrue(any(x["name"] == "rf983-media-backup.service_destination_write_only" and not x["ok"]
                                for x in report["checks"]))

    def test_media_backup_source_must_be_read_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture_units(root)
            path = root / "rf983-media-backup.service"
            path.write_text(path.read_text().replace("ReadOnlyPaths=/var/lib/rf983/media", ""))
            report = audit_units(root)
            self.assertFalse(report["ready"])
            self.assertTrue(any(x["name"] == "rf983-media-backup.service_source_read_only" and not x["ok"]
                                for x in report["checks"]))

    def test_wrong_media_backup_timer_target_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture_units(root)
            path = root / "rf983-media-backup.timer"
            path.write_text(path.read_text().replace(
                "rf983-media-backup.service", "other.service"))
            self.assertFalse(audit_units(root)["ready"])


if __name__ == "__main__":
    unittest.main()
