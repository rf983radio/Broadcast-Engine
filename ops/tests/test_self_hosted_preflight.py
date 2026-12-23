import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from self_hosted_preflight import _private_icecast_url, run_preflight


class SelfHostedPreflightTests(unittest.TestCase):
    def setUp(self):
        self.env = {
            "RF983_HOST": "127.0.0.1",
            "RF983_OPERATOR_TOKEN": "a" * 48,
            "RF983_ICECAST_SOURCE_URL": "icecast://source:secret@127.0.0.1:8000/rf983.mp3",
            "RF983_DEFAULT_PLAYLIST_ID": "daily",
            "RF983_DATA_DIR": "/data/rf983",
            "RF983_MEDIA_ROOT": "/data/rf983/media",
            "RF983_AUTOMATION_DB": "/data/rf983/automation.sqlite3",
            "RF983_BACKUP_DIR": "/backup/rf983",
            "RF983_MEDIA_BACKUP_DIR": "/backup/rf983/media",
        }

    def which(self, name):
        return f"/usr/bin/{name}"

    def fake_run(self, args, **kwargs):
        result = Mock()
        result.returncode = 0
        result.stdout = (
            "yes" if Path(args[0]).name == "timedatectl"
            else " A..... libmp3lame MP3 (MPEG audio layer 3)"
        )
        result.stderr = ""
        return result

    def preflight(self, **kwargs):
        usage = Mock()
        usage.free = 2 * 1024 ** 3
        usage.f_favail = 20000
        defaults = {
            "which": self.which,
            "run": self.fake_run,
            "python_version": (3, 12),
            "is_dir": lambda path: True,
            "access": lambda path, mode: True,
            "disk_usage": lambda path: usage,
            "inode_usage": lambda path: usage,
        }
        defaults.update(kwargs)
        return run_preflight(self.env, **defaults)

    def test_complete_private_host_passes(self):
        report = self.preflight()
        self.assertTrue(report["ready"])
        self.assertEqual(report["failed"], 0)

    def test_missing_binary_fails(self):
        report = run_preflight(self.env, which=lambda name: None,
                               run=self.fake_run, python_version=(3, 12))
        self.assertFalse(report["ready"])
        self.assertIn("binary_icecast2", {x["name"] for x in report["checks"]})

    def test_old_python_fails(self):
        report = self.preflight(python_version=(3, 9))
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "python")["ok"])

    def test_public_control_bind_fails(self):
        self.env["RF983_HOST"] = "0.0.0.0"
        self.assertFalse(self.preflight()["ready"])

    def test_invalid_operator_token_fails(self):
        self.env["RF983_OPERATOR_TOKEN"] = "REPLACE_ME"
        self.assertFalse(self.preflight()["ready"])

    def test_missing_playlist_fails(self):
        self.env["RF983_DEFAULT_PLAYLIST_ID"] = ""
        self.assertFalse(self.preflight()["ready"])

    def test_external_stream_provider_is_rejected(self):
        self.env["RF983_ICECAST_SOURCE_URL"] = "icecast://source:secret@stream.example.com:8000/live"
        self.assertFalse(self.preflight()["ready"])

    def test_bad_source_scheme_is_rejected(self):
        self.env["RF983_ICECAST_SOURCE_URL"] = "https://127.0.0.1/live"
        self.assertFalse(self.preflight()["ready"])

    def test_missing_source_password_is_rejected(self):
        self.env["RF983_ICECAST_SOURCE_URL"] = "icecast://source@127.0.0.1:8000/live"
        self.assertFalse(self.preflight()["ready"])

    def test_public_ip_source_is_rejected(self):
        self.env["RF983_ICECAST_SOURCE_URL"] = "icecast://source:secret@8.8.8.8:8000/live"
        self.assertFalse(self.preflight()["ready"])

    def test_private_lan_source_is_accepted(self):
        self.env["RF983_ICECAST_SOURCE_URL"] = "icecast://source:secret@192.168.1.20:8000/live"
        self.assertTrue(self.preflight()["ready"])

    def test_local_hostname_source_is_accepted(self):
        self.env["RF983_ICECAST_SOURCE_URL"] = "icecast://source:secret@radio.local:8000/live"
        self.assertTrue(self.preflight()["ready"])

    def test_systemctl_checks_use_resolved_executable(self):
        calls = []

        def custom_which(name):
            return f"/srv/rf983/bin/{name}"

        def recording_run(args, **kwargs):
            calls.append(args)
            result = Mock()
            result.returncode = 0
            result.stdout = (
                "yes" if Path(args[0]).name == "timedatectl"
                else " A..... libmp3lame MP3 (MPEG audio layer 3)"
            )
            result.stderr = ""
            return result

        report = run_preflight(
            self.env, which=custom_which, run=recording_run,
            python_version=(3, 12), is_dir=lambda path: True,
            access=lambda path, mode: True,
            disk_usage=lambda path: Mock(free=2 * 1024 ** 3),
            inode_usage=lambda path: Mock(f_favail=20000),
        )
        self.assertTrue(report["ready"])
        self.assertIn(
            ["/srv/rf983/bin/systemctl", "is-active", "--quiet", "icecast2"],
            calls,
        )
        self.assertIn(
            ["/srv/rf983/bin/systemctl", "is-enabled", "--quiet", "icecast2"],
            calls,
        )

    def test_icecast_service_must_be_enabled_for_boot(self):
        def active_but_disabled(args, **kwargs):
            result = Mock()
            result.returncode = 1 if args[1] == "is-enabled" else 0
            result.stdout = result.stderr = ""
            return result

        report = run_preflight(
            self.env, which=self.which, run=active_but_disabled,
            python_version=(3, 12), is_dir=lambda path: True,
            access=lambda path, mode: True,
            disk_usage=lambda path: Mock(free=2 * 1024 ** 3),
        )
        active = next(item for item in report["checks"]
                      if item["name"] == "icecast_service")
        enabled = next(item for item in report["checks"]
                       if item["name"] == "icecast_service_enabled")
        self.assertTrue(active["ok"])
        self.assertFalse(enabled["ok"])
        self.assertFalse(report["ready"])

    def test_system_clock_must_report_ntp_synchronization(self):
        def unsynchronized(args, **kwargs):
            result = Mock()
            result.returncode = 0
            result.stdout = (
                "no" if Path(args[0]).name == "timedatectl"
                else " A..... libmp3lame MP3 (MPEG audio layer 3)"
            )
            result.stderr = ""
            return result

        report = self.preflight(run=unsynchronized)
        clock = next(item for item in report["checks"]
                     if item["name"] == "system_clock_synchronized")
        self.assertFalse(clock["ok"])
        self.assertFalse(report["ready"])

    def test_clock_sync_uses_resolved_timedatectl_binary(self):
        calls = []

        def custom_which(name):
            return f"/srv/rf983/bin/{name}"

        def recording_run(args, **kwargs):
            calls.append(args)
            result = Mock()
            result.returncode = 0
            result.stdout = "yes" if Path(args[0]).name == "timedatectl" else (
                " A..... libmp3lame MP3 (MPEG audio layer 3)"
            )
            result.stderr = ""
            return result

        report = run_preflight(
            self.env, which=custom_which, run=recording_run,
            python_version=(3, 12), is_dir=lambda path: True,
            access=lambda path, mode: True,
            disk_usage=lambda path: Mock(free=2 * 1024 ** 3),
            inode_usage=lambda path: Mock(f_favail=20000),
        )
        self.assertTrue(report["ready"])
        self.assertIn(
            ["/srv/rf983/bin/timedatectl", "show",
             "--property=NTPSynchronized", "--value"],
            calls,
        )

    def test_missing_icecast_service_fails(self):
        def stopped(args, **kwargs):
            result = Mock()
            result.returncode = 3
            result.stdout = result.stderr = ""
            return result
        report = run_preflight(self.env, which=self.which, run=stopped,
                               python_version=(3, 12))
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "icecast_service")["ok"])

    def test_missing_data_directory_fails(self):
        report = run_preflight(self.env, which=self.which, run=self.fake_run,
                               python_version=(3, 12), is_dir=lambda path: False,
                               access=lambda path, mode: True)
        self.assertFalse(report["ready"])

    def test_media_backup_directory_is_required(self):
        report = run_preflight(self.env, which=self.which, run=self.fake_run,
                               python_version=(3, 12),
                               is_dir=lambda path: str(path) != "/backup/rf983/media",
                               access=lambda path, mode: True)
        check = next(item for item in report["checks"]
                     if item["name"] == "media_backup_directory")
        self.assertFalse(check["ok"])
        self.assertFalse(report["ready"])

    def test_low_free_space_fails_each_persistent_destination(self):
        usage = Mock()
        usage.free = 512 * 1024 ** 2
        report = run_preflight(
            self.env, which=self.which, run=self.fake_run, python_version=(3, 12),
            is_dir=lambda path: True, access=lambda path, mode: True,
            disk_usage=lambda path: usage,
        )
        failed = {item["name"] for item in report["checks"] if not item["ok"]}
        self.assertTrue({
            "data_free_space", "media_free_space",
            "backup_free_space", "media_backup_free_space",
        }.issubset(failed))

    def test_free_space_threshold_can_be_configured(self):
        self.env["RF983_MIN_FREE_BYTES"] = str(256 * 1024 ** 2)
        usage = Mock()
        usage.free = 512 * 1024 ** 2
        report = run_preflight(
            self.env, which=self.which, run=self.fake_run, python_version=(3, 12),
            is_dir=lambda path: True, access=lambda path, mode: True,
            disk_usage=lambda path: usage,
            inode_usage=lambda path: type("InodeUsage", (), {"f_favail": 20000})(),
        )
        self.assertTrue(report["ready"])

    def test_invalid_free_space_threshold_fails_closed(self):
        self.env["RF983_MIN_FREE_BYTES"] = "not-a-number"
        report = self.preflight()
        check = next(item for item in report["checks"]
                     if item["name"] == "minimum_free_space_config")
        self.assertFalse(check["ok"])
        self.assertFalse(report["ready"])

    def test_unavailable_filesystem_capacity_fails_closed(self):
        def unavailable(path):
            raise OSError("unavailable")
        report = run_preflight(
            self.env, which=self.which, run=self.fake_run, python_version=(3, 12),
            is_dir=lambda path: True, access=lambda path, mode: True,
            disk_usage=unavailable,
        )
        self.assertFalse(report["ready"])
        self.assertIn("data_free_space", {item["name"] for item in report["checks"]})

    def test_missing_mp3_encoder_fails(self):
        def no_encoder(args, **kwargs):
            result = Mock()
            result.returncode = 0
            result.stdout = "only aac encoder"
            result.stderr = ""
            return result
        report = run_preflight(self.env, which=self.which, run=no_encoder,
                               python_version=(3, 12))
        self.assertFalse(next(x for x in report["checks"] if x["name"] == "ffmpeg_mp3_encoder")["ok"])


    def test_low_free_inodes_fails_each_persistent_destination(self):
        usage = Mock()
        usage.f_favail = 100
        report = run_preflight(
            self.env, which=self.which, run=self.fake_run, python_version=(3, 12),
            is_dir=lambda path: True, access=lambda path, mode: True,
            disk_usage=lambda path: type("Usage", (), {"free": 2 * 1024 ** 3})(),
            inode_usage=lambda path: usage,
        )
        failed = {item["name"] for item in report["checks"] if not item["ok"]}
        self.assertTrue({
            "data_free_inodes", "media_free_inodes",
            "backup_free_inodes", "media_backup_free_inodes",
        }.issubset(failed))

    def test_free_inode_threshold_can_be_configured(self):
        self.env["RF983_MIN_FREE_INODES"] = "1000"
        self.assertTrue(self.preflight()["ready"])

    def test_invalid_free_inode_threshold_fails_closed(self):
        self.env["RF983_MIN_FREE_INODES"] = "0"
        report = self.preflight()
        check = next(item for item in report["checks"]
                     if item["name"] == "minimum_free_inodes_config")
        self.assertFalse(check["ok"])
        self.assertFalse(report["ready"])

    def test_unavailable_inode_capacity_fails_closed(self):
        def unavailable(path):
            raise OSError("unavailable")
        report = run_preflight(
            self.env, which=self.which, run=self.fake_run, python_version=(3, 12),
            is_dir=lambda path: True, access=lambda path, mode: True,
            disk_usage=lambda path: type("Usage", (), {"free": 2 * 1024 ** 3})(),
            inode_usage=unavailable,
        )
        self.assertFalse(report["ready"])
        self.assertIn("data_free_inodes", {item["name"] for item in report["checks"]})

    def test_total_free_inodes_are_not_used_as_service_available_capacity(self):
        # f_ffree may include filesystem-reserved inodes that the RF983
        # service account cannot allocate. Missing f_favail must fail closed.
        stats = type("InodeStats", (), {"f_ffree": 50000})()
        report = run_preflight(
            self.env, which=self.which, run=self.fake_run, python_version=(3, 12),
            is_dir=lambda path: True, access=lambda path, mode: True,
            disk_usage=lambda path: type("Usage", (), {"free": 2 * 1024 ** 3})(),
            inode_usage=lambda path: stats,
        )
        failed = {item["name"] for item in report["checks"] if not item["ok"]}
        self.assertTrue({
            "data_free_inodes", "media_free_inodes",
            "backup_free_inodes", "media_backup_free_inodes",
        }.issubset(failed))
        self.assertFalse(report["ready"])

    def test_url_validator_rejects_query_and_fragment(self):
        self.assertFalse(_private_icecast_url("icecast://source:secret@127.0.0.1:8000/live?x=1"))
        self.assertFalse(_private_icecast_url("icecast://source:secret@127.0.0.1:8000/live#x"))


if __name__ == "__main__":
    unittest.main()
