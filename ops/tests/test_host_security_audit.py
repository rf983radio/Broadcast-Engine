import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from host_security_audit import audit_host_permissions


class HostSecurityAuditTests(unittest.TestCase):
    def _fixture(self, root: Path):
        env = root / "rf983.env"
        env.write_text(
            "RF983_OPERATOR_TOKEN=" + "x" * 48 + "\n"
            "RF983_ICECAST_SOURCE_URL=icecast://source:local-secret@127.0.0.1:8000/rf983.mp3\n",
            encoding="utf-8",
        )
        env.chmod(0o640)
        dirs = {}
        for name, mode in (
            ("data_directory", 0o750), ("media_directory", 0o750),
            ("backup_directory", 0o700), ("media_backup_directory", 0o700),
            ("log_directory", 0o750),
        ):
            path = root / name
            path.mkdir()
            path.chmod(mode)
            dirs[name] = (path, mode)
        return env, dirs

    def test_accepts_correct_private_layout_without_exposing_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            env, dirs = self._fixture(Path(tmp))
            report = audit_host_permissions(
                env_file=env, directories=dirs,
                expected_env_uid=os.getuid(), expected_env_gid=os.getgid(),
                expected_dir_uid=os.getuid(), expected_dir_gid=os.getgid(),
            )
            self.assertTrue(report["ok"], report["checks"])
            rendered = str(report)
            self.assertNotIn("local-secret", rendered)
            self.assertNotIn("x" * 48, rendered)

    def test_rejects_world_readable_environment_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            env, dirs = self._fixture(Path(tmp))
            env.chmod(0o644)
            report = audit_host_permissions(
                env_file=env, directories=dirs,
                expected_env_uid=os.getuid(), expected_env_gid=os.getgid(),
                expected_dir_uid=os.getuid(), expected_dir_gid=os.getgid(),
            )
            check = next(x for x in report["checks"] if x["name"] == "environment_file_mode")
            self.assertFalse(check["ok"])

    def test_rejects_group_or_world_writable_data_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            env, dirs = self._fixture(Path(tmp))
            path, mode = dirs["data_directory"]
            path.chmod(0o770)
            report = audit_host_permissions(
                env_file=env, directories=dirs,
                expected_env_uid=os.getuid(), expected_env_gid=os.getgid(),
                expected_dir_uid=os.getuid(), expected_dir_gid=os.getgid(),
            )
            check = next(x for x in report["checks"] if x["name"] == "data_directory_mode")
            self.assertFalse(check["ok"])

    def test_rejects_weak_or_placeholder_operator_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            env, dirs = self._fixture(Path(tmp))
            env.write_text(
                "RF983_OPERATOR_TOKEN=REPLACE_WITH_TOKEN\n"
                "RF983_ICECAST_SOURCE_URL=icecast://source:local-secret@127.0.0.1:8000/rf983.mp3\n",
                encoding="utf-8",
",
            )
            report = audit_host_permissions(
                env_file=env, directories=dirs,
                expected_env_uid=os.getuid(), expected_env_gid=os.getgid(),
                expected_dir_uid=os.getuid(), expected_dir_gid=os.getgid(),
            )
            check = next(x for x in report["checks"] if x["name"] == "operator_token_configured")
            self.assertFalse(check["ok"])

    def test_rejects_public_icecast_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            env, dirs = self._fixture(Path(tmp))
            env.write_text(
                "RF983_OPERATOR_TOKEN=" + "x" * 48 + "\n"
                "RF983_ICECAST_SOURCE_URL=icecast://source:secret@public.example:8000/rf983.mp3\n",
                encoding="utf-8",
            )
            report = audit_host_permissions(
                env_file=env, directories=dirs,
                expected_env_uid=os.getuid(), expected_env_gid=os.getgid(),
                expected_dir_uid=os.getuid(), expected_dir_gid=os.getgid(),
            )
            check = next(x for x in report["checks"] if x["name"] == "icecast_source_private")
            self.assertFalse(check["ok"])

    def test_rejects_symlinked_environment_file_and_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env, dirs = self._fixture(root)
            link = root / "env-link"
            link.symlink_to(env)
            report = audit_host_permissions(
                env_file=link, directories=dirs,
                expected_env_uid=os.getuid(), expected_env_gid=os.getgid(),
                expected_dir_uid=os.getuid(), expected_dir_gid=os.getgid(),
            )
            self.assertFalse(next(x for x in report["checks"] if x["name"] == "environment_file_mode")["ok"])
            path, mode = dirs["backup_directory"]
            linkdir = root / "backup-link"
            linkdir.symlink_to(path, target_is_directory=True)
            dirs["backup_directory"] = (linkdir, mode)
            report = audit_host_permissions(
                env_file=env, directories=dirs,
                expected_env_uid=os.getuid(), expected_env_gid=os.getgid(),
                expected_dir_uid=os.getuid(), expected_dir_gid=os.getgid(),
            )
            self.assertFalse(next(x for x in report["checks"] if x["name"] == "backup_directory_type")["ok"])

    def test_missing_environment_file_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, dirs = self._fixture(Path(tmp))
            report = audit_host_permissions(
                env_file=Path(tmp) / "missing.env", directories=dirs,
                expected_env_uid=os.getuid(), expected_env_gid=os.getgid(),
                expected_dir_uid=os.getuid(), expected_dir_gid=os.getgid(),
            )
            self.assertFalse(report["ok"])
            self.assertTrue(any(not x["ok"] for x in report["checks"]))


if __name__ == "__main__":
    unittest.main()
