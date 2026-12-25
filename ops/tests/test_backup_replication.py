import hashlib
import json
import shlex
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backup_bundle import create_bundle
from backup_replication import replicate_backups
from media_backup import create_media_backup


class BackupReplicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state_dir = self.root / "state-backups"
        self.media_backup_dir = self.root / "media-backups"
        self.data = self.root / "data"
        self.media = self.root / "media"
        for path in (self.state_dir, self.media_backup_dir, self.data, self.media):
            path.mkdir()
        state = self.data / "state.json"
        state.write_text(json.dumps({"now_playing": {}}), encoding="utf-8")
        database = self.data / "automation.sqlite3"
        with sqlite3.connect(database) as db:
            db.execute("CREATE TABLE tracks (id TEXT PRIMARY KEY, title TEXT)")
            db.execute("INSERT INTO tracks VALUES ('one', 'Fixture')")
        (self.media / "track.mp3").write_bytes(b"RF983 replication fixture")
        self.state_archive = create_bundle(state, database, self.state_dir)
        self.media_archive = create_media_backup(self.media, self.media_backup_dir)

    def run_replication(self, **kwargs):
        options = {
            "state_directory": self.state_dir,
            "media_directory": self.media_backup_dir,
            "host": "backup@rf983-dr",
            "remote_directory": "/srv/rf983-backups",
        }
        options.update(kwargs)
        return replicate_backups(**options)

    def test_default_is_dry_run_and_never_connects(self):
        runner = Mock()
        report = self.run_replication(runner=runner)
        self.assertEqual(report["decision"], "GO")
        self.assertEqual(report["mode"], "dry-run")
        self.assertEqual(report["summary"]["archives_selected"], 2)
        self.assertEqual(report["transferred"], [])
        runner.assert_not_called()

    def test_invalid_local_archive_set_fails_before_remote_connection(self):
        self.state_archive.unlink()
        runner = Mock()
        report = self.run_replication(runner=runner)
        self.assertEqual(report["decision"], "NO_GO")
        self.assertEqual(report["mode"], "dry-run")
        runner.assert_not_called()

    def test_successful_apply_transfers_and_checks_remote_hashes(self):
        def fake_runner(command, **kwargs):
            if command[0] == "ssh" and command[-1].startswith("sha256sum -- "):
                remote_path = shlex.split(command[-1])[-1]
                name = Path(remote_path).name.split(".upload-", 1)[0].lstrip(".")
                source = self.state_archive if name == self.state_archive.name else self.media_archive
                digest = hashlib.sha256(source.read_bytes()).hexdigest()
                return SimpleNamespace(returncode=0, stdout=f"{digest}  {remote_path}\n", stderr="")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        report = self.run_replication(apply=True, runner=fake_runner)
        self.assertEqual(report["decision"], "GO")
        self.assertEqual(report["summary"]["archives_transferred"], 2)
        self.assertEqual(len(report["transferred"]), 2)
        self.assertTrue(all(item["remote_verified"] for item in report["transferred"]))

    def test_final_archive_is_published_with_no_overwrite_link(self):
        commands = []
        def fake_runner(command, **kwargs):
            commands.append(command)
            if command[0] == "ssh" and command[-1].startswith("sha256sum -- "):
                remote_path = shlex.split(command[-1])[-1]
                name = Path(remote_path).name.split(".upload-", 1)[0].lstrip(".")
                source = self.state_archive if name == self.state_archive.name else self.media_archive
                digest = hashlib.sha256(source.read_bytes()).hexdigest()
                return SimpleNamespace(returncode=0, stdout=f"{digest}  {remote_path}\\n", stderr="")
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        report = self.run_replication(apply=True, runner=fake_runner)
        publish = [c[-1] for c in commands if c[0] == "ssh" and c[-1].startswith("chmod 0600 -- ")]
        self.assertEqual(len(publish), 2)
        self.assertTrue(all(" && ln -- " in command for command in publish))
        self.assertTrue(all(item["published_without_overwrite"] for item in report["transferred"]))

    def test_existing_remote_archive_is_never_overwritten(self):
        commands = []
        def fake_runner(command, **kwargs):
            commands.append(command)
            if command[0] == "ssh" and command[-1].startswith("sha256sum -- "):
                remote_path = shlex.split(command[-1])[-1]
                name = Path(remote_path).name.split(".upload-", 1)[0].lstrip(".")
                source = self.state_archive if name == self.state_archive.name else self.media_archive
                digest = hashlib.sha256(source.read_bytes()).hexdigest()
                return SimpleNamespace(returncode=0, stdout=f"{digest}  {remote_path}\\n", stderr="")
            if command[0] == "ssh" and command[-1].startswith("chmod 0600 -- "):
                return SimpleNamespace(returncode=1, stdout="", stderr="destination already exists")
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        with self.assertRaisesRegex(RuntimeError, "existing recovery points are never overwritten"):
            self.run_replication(apply=True, runner=fake_runner)
        publish = next(c[-1] for c in commands if c[0] == "ssh" and c[-1].startswith("chmod 0600 -- "))
        final_path = shlex.split(publish.split(" && ln -- ", 1)[1])[1]
        self.assertFalse(any("rm -- " + shlex.quote(final_path) in c[-1] for c in commands if c[0] == "ssh"))
    def test_source_mutation_during_transfer_is_rejected(self):
        changed = False
        commands = []
        def fake_runner(command, **kwargs):
            nonlocal changed
            commands.append(command)
            if command[0] == "rsync" and not changed:
                changed = True
                source = Path(command[-2])
                source.write_bytes(source.read_bytes() + b"changed during transfer")
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        with self.assertRaisesRegex(RuntimeError, "changed during transfer"):
            self.run_replication(apply=True, runner=fake_runner)
        self.assertTrue(any(command[0] == "ssh" and command[-1].startswith("rm -f -- ") for command in commands))
        self.assertFalse(any(command[0] == "ssh" and command[-1].startswith("sha256sum -- ") for command in commands))

    def test_ssh_failure_stops_before_transfer(self):
        calls = []
        def fake_runner(command, **kwargs):
            calls.append(command)
            return SimpleNamespace(returncode=255, stdout="", stderr="host key rejected")
        with self.assertRaisesRegex(RuntimeError, "destination preparation"):
            self.run_replication(apply=True, runner=fake_runner)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "ssh")
        self.assertIn("-oStrictHostKeyChecking=yes", calls[0])

    def test_rsync_failure_is_not_reported_as_success(self):
        calls = 0
        def fake_runner(command, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            return SimpleNamespace(returncode=23, stdout="", stderr="partial transfer")
        with self.assertRaisesRegex(RuntimeError, "transfer failed"):
            self.run_replication(apply=True, runner=fake_runner)

    def test_remote_checksum_mismatch_is_rejected(self):
        calls = 0
        def fake_runner(command, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1 or command[0] == "rsync":
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            return SimpleNamespace(returncode=0, stdout=("0" * 64) + "  remote-file\n", stderr="")
        with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
            self.run_replication(apply=True, runner=fake_runner)

    def test_host_and_remote_path_injection_are_rejected(self):
        with self.assertRaises(ValueError):
            self.run_replication(host="-oProxyCommand=evil")
        with self.assertRaises(ValueError):
            self.run_replication(host="user@@rf983-dr")
        with self.assertRaises(ValueError):
            self.run_replication(remote_directory="/srv/backup/../../etc")

    def test_remote_root_is_rejected(self):
        with self.assertRaises(ValueError):
            self.run_replication(remote_directory="/")


if __name__ == "__main__":
    unittest.main()
