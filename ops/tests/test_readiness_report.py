import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from readiness_report import audit_cloud_egress, collect_readiness, load_environment_file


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
            path.write_text("RF983_HOST=127.0.0.1\n", encoding="utf-8")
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
            self.assertEqual(report["schema_version"], 6)

    def test_runtime_section_is_omitted_before_activation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_HOST=127.0.0.1\n", encoding="utf-8")
            path.chmod(0o640)
            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={},
                host_check=lambda env: {"ready": True, "checks": []},
                deployment_check=lambda env, check_filesystem: [],
                units_check=lambda directory: {"ready": True, "checks": []},
            )
            self.assertNotIn("runtime_services", report["sections"])


    def test_optional_storage_audit_is_integrated_and_blocks_when_failed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_HOST=127.0.0.1\n", encoding="utf-8")
            path.chmod(0o640)
            seen = {}
            def storage(paths, min_free_bytes):
                seen["min_free_bytes"] = min_free_bytes
                return {"ready": False, "checks": [
                    {"name": "media", "ok": False, "detail": "missing media path"}]}
            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={},
                host_check=lambda env: {"ready": True, "checks": []},
                deployment_check=lambda env, check_filesystem: [],
                units_check=lambda directory: {"ready": True, "checks": []},
                icecast_check=lambda path, source_url: {"ready": True, "checks": []},
                audit_storage=True, storage_check=storage,
                storage_min_free_bytes=12345,
            )
            self.assertIn("persistent_storage", report["sections"])
            self.assertFalse(report["ready"])
            self.assertEqual(seen["min_free_bytes"], 12345)
            self.assertEqual(report["schema_version"], 6)

    def test_optional_backup_audit_is_integrated_and_retention_warning_is_not_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_HOST=127.0.0.1\n", encoding="utf-8")
            path.chmod(0o640)
            seen = {}
            def backup(folder, **policy):
                seen["folder"] = folder
                seen.update(policy)
                return {"ready": True, "checks": [
                    {"name": "retention_target", "ok": False, "warning": True,
                     "detail": "retention below target"}]}
            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={},
                host_check=lambda env: {"ready": True, "checks": []},
                deployment_check=lambda env, check_filesystem: [],
                units_check=lambda directory: {"ready": True, "checks": []},
                icecast_check=lambda path, source_url: {"ready": True, "checks": []},
                audit_backups=True, backup_check=backup,
                backup_directory=Path(directory) / "archives",
                backup_minimum_archives=2, backup_maximum_age_days=5,
                backup_target_retention=6,
            )
            self.assertIn("media_backup_policy", report["sections"])
            self.assertTrue(report["ready"])
            self.assertEqual(report["warnings"], 1)
            self.assertEqual(seen["minimum_archives"], 2)
            self.assertEqual(seen["maximum_age_days"], 5)
            self.assertEqual(seen["target_retention"], 6)

    def test_storage_and_backup_audits_are_opt_in(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_HOST=127.0.0.1\n", encoding="utf-8")
            path.chmod(0o640)
            def unexpected(*args, **kwargs):
                raise AssertionError("optional audit should not run")
            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={},
                host_check=lambda env: {"ready": True, "checks": []},
                deployment_check=lambda env, check_filesystem: [],
                units_check=lambda directory: {"ready": True, "checks": []},
                icecast_check=lambda path, source_url: {"ready": True, "checks": []},
                storage_check=unexpected, backup_check=unexpected,
            )
            self.assertNotIn("persistent_storage", report["sections"])
            self.assertNotIn("media_backup_policy", report["sections"])


    def test_optional_stream_capacity_audit_is_integrated_and_blocks_when_insufficient(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_HOST=127.0.0.1\n", encoding="utf-8")
            path.chmod(0o640)
            seen = {}
            def capacity(**values):
                seen.update(values)
                return {"ready": False, "checks": [
                    {"name": "target_listener_capacity", "ok": False, "detail": "capacity shortfall"}]}
            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={},
                host_check=lambda env: {"ready": True, "checks": []},
                deployment_check=lambda env, check_filesystem: [],
                units_check=lambda directory: {"ready": True, "checks": []},
                icecast_check=lambda path, source_url: {"ready": True, "checks": []},
                audit_stream_capacity_enabled=True, stream_capacity_check=capacity,
                stream_bitrate_kbps=192, stream_target_listeners=40,
                stream_usable_uplink_kbps=4000,
                stream_protocol_overhead_percent=6, stream_reserve_percent=25,
            )
            self.assertIn("stream_capacity", report["sections"])
            self.assertFalse(report["ready"])
            self.assertEqual(report["schema_version"], 6)
            self.assertEqual(seen["stream_bitrate_kbps"], 192)
            self.assertEqual(seen["target_listeners"], 40)
            self.assertEqual(seen["usable_uplink_kbps"], 4000)
            self.assertEqual(seen["protocol_overhead_percent"], 6)
            self.assertEqual(seen["reserve_percent"], 25)

    def test_stream_capacity_audit_is_opt_in(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_HOST=127.0.0.1\n", encoding="utf-8")
            path.chmod(0o640)
            def unexpected(**kwargs):
                raise AssertionError("capacity audit should not run")
            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={},
                host_check=lambda env: {"ready": True, "checks": []},
                deployment_check=lambda env, check_filesystem: [],
                units_check=lambda directory: {"ready": True, "checks": []},
                icecast_check=lambda path, source_url: {"ready": True, "checks": []},
                stream_capacity_check=unexpected,
            )
            self.assertNotIn("stream_capacity", report["sections"])


    def test_optional_cloud_runtime_audit_is_integrated_and_blocks_when_unhealthy(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_NETWORK_INTERFACE=eth0\n", encoding="utf-8")
            path.chmod(0o640)
            seen = {}
            def cloud(**values):
                seen.update(values)
                return {"ready": False, "checks": [
                    {"name": "host_snapshot_freshness", "ok": False, "detail": "stale"}]}
            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={},
                host_check=lambda env: {"ready": True, "checks": []},
                deployment_check=lambda env, check_filesystem: [],
                units_check=lambda directory: {"ready": True, "checks": []},
                icecast_check=lambda path, source_url: {"ready": True, "checks": []},
                audit_cloud_runtime_enabled=True, cloud_runtime_check=cloud,
                cloud_snapshot_file=Path(directory) / "snapshot.json",
                cloud_egress_state_file=Path(directory) / "egress.json",
                cloud_snapshot_max_age_seconds=900, cloud_egress_max_age_seconds=600,
                cloud_max_memory_percent=88, cloud_max_disk_percent=80,
            )
            self.assertIn("cloud_runtime", report["sections"])
            self.assertFalse(report["ready"])
            self.assertEqual(report["schema_version"], 6)
            self.assertEqual(seen["interface"], "eth0")
            self.assertEqual(seen["max_snapshot_age_seconds"], 900)
            self.assertEqual(seen["max_egress_age_seconds"], 600)
            self.assertEqual(seen["max_memory_percent"], 88)
            self.assertEqual(seen["max_disk_percent"], 80)

    def test_cloud_runtime_audit_is_opt_in(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_HOST=127.0.0.1\n", encoding="utf-8")
            path.chmod(0o640)
            def unexpected(**kwargs):
                raise AssertionError("cloud runtime audit should not run")
            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={},
                host_check=lambda env: {"ready": True, "checks": []},
                deployment_check=lambda env, check_filesystem: [],
                units_check=lambda directory: {"ready": True, "checks": []},
                icecast_check=lambda path, source_url: {"ready": True, "checks": []},
                cloud_runtime_check=unexpected,
            )
            self.assertNotIn("cloud_runtime", report["sections"])

    def test_cloud_runtime_gate_requires_verified_interface(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_HOST=127.0.0.1\n", encoding="utf-8")
            path.chmod(0o640)
            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={},
                host_check=lambda env: {"ready": True, "checks": []},
                deployment_check=lambda env, check_filesystem: [],
                units_check=lambda directory: {"ready": True, "checks": []},
                icecast_check=lambda path, source_url: {"ready": True, "checks": []},
                audit_cloud_runtime_enabled=True,
            )
            self.assertFalse(report["ready"])
            self.assertIn("cloud_runtime", report["sections"])
            self.assertFalse(report["sections"]["cloud_runtime"]["ready"])



    def test_optional_catalogue_audit_is_integrated_and_blocks_on_corrupt_media(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_HOST=127.0.0.1\n", encoding="utf-8")
            path.chmod(0o640)
            seen = {}
            def catalogue(database, media_root, **limits):
                seen["database"] = database
                seen["media_root"] = media_root
                seen.update(limits)
                return {
                    "ok": False,
                    "summary": {"decoded": 2, "media_files": 3, "errors": 1, "warnings": 2},
                    "findings": [{"severity": "error", "code": "media_decode_failed", "detail": "decode failed"}],
                    "limitations": ["language tags are not speech recognition"],
                }
            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={
                    "RF983_AUTOMATION_DB": str(Path(directory) / "catalogue.sqlite3"),
                    "RF983_MEDIA_ROOT": str(Path(directory) / "media"),
                },
                host_check=lambda env: {"ready": True, "checks": []},
                deployment_check=lambda env, check_filesystem: [],
                units_check=lambda directory: {"ready": True, "checks": []},
                icecast_check=lambda path, source_url: {"ready": True, "checks": []},
                audit_catalogue_enabled=True, catalogue_check=catalogue,
                catalogue_timeout=17, catalogue_max_files=4321,
            )
            self.assertIn("media_catalogue", report["sections"])
            self.assertFalse(report["ready"])
            self.assertFalse(report["sections"]["media_catalogue"]["ready"])
            self.assertEqual(seen["database"], Path(directory) / "catalogue.sqlite3")
            self.assertEqual(seen["media_root"], Path(directory) / "media")
            self.assertEqual(seen["timeout"], 17)
            self.assertEqual(seen["max_files"], 4321)
            self.assertIn("catalogue_media_decode_failed",
                          [item["name"] for item in report["sections"]["media_catalogue"]["checks"]])

    def test_catalogue_audit_is_opt_in(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_HOST=127.0.0.1\n", encoding="utf-8")
            path.chmod(0o640)
            def unexpected(*args, **kwargs):
                raise AssertionError("catalogue audit should not run")
            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={},
                host_check=lambda env: {"ready": True, "checks": []},
                deployment_check=lambda env, check_filesystem: [],
                units_check=lambda directory: {"ready": True, "checks": []},
                icecast_check=lambda path, source_url: {"ready": True, "checks": []},
                catalogue_check=unexpected,
            )
            self.assertNotIn("media_catalogue", report["sections"])

    def test_catalogue_audit_exception_fails_closed_without_leaking_exception_text(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_HOST=127.0.0.1\n", encoding="utf-8")
            path.chmod(0o640)
            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={},
                host_check=lambda env: {"ready": True, "checks": []},
                deployment_check=lambda env, check_filesystem: [],
                units_check=lambda directory: {"ready": True, "checks": []},
                icecast_check=lambda path, source_url: {"ready": True, "checks": []},
                audit_catalogue_enabled=True,
                catalogue_check=lambda *args, **kwargs: (_ for _ in ()).throw(OSError("private host path")),
            )
            section = report["sections"]["media_catalogue"]
            self.assertFalse(report["ready"])
            self.assertFalse(section["ready"])
            self.assertNotIn("private host path", str(report))
            self.assertIn("OSError", section["checks"][0]["detail"])


    def test_cloud_egress_gate_is_optional_and_blocks_on_stale_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_HOST=127.0.0.1\n", encoding="utf-8")
            path.chmod(0o640)
            seen = {}

            def cloud(**values):
                seen.update(values)
                return {"ready": False, "checks": [
                    {"name": "recent_egress_measurement", "ok": False,
                     "detail": "fresh sample required"}]}

            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={},
                host_check=lambda env: {"ready": True, "checks": []},
                deployment_check=lambda env, check_filesystem: [],
                units_check=lambda directory: {"ready": True, "checks": []},
                icecast_check=lambda path, source_url: {"ready": True, "checks": []},
                audit_cloud_egress_enabled=True, cloud_egress_interface="eth0",
                cloud_egress_state_file=Path(directory) / "state.json",
                cloud_egress_usable_uplink_kbps=5000,
                cloud_egress_sys_class_net=Path(directory) / "sys",
                cloud_egress_max_sample_interval_seconds=600,
                cloud_egress_check=cloud,
            )
            self.assertIn("cloud_egress", report["sections"])
            self.assertFalse(report["ready"])
            self.assertEqual(seen["interface"], "eth0")
            self.assertEqual(seen["usable_uplink_kbps"], 5000)
            self.assertEqual(seen["max_sample_interval_seconds"], 600)
            self.assertEqual(report["schema_version"], 6)

    def test_cloud_egress_gate_requires_interface_and_measured_uplink(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_HOST=127.0.0.1\n", encoding="utf-8")
            path.chmod(0o640)
            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={},
                host_check=lambda env: {"ready": True, "checks": []},
                deployment_check=lambda env, check_filesystem: [],
                units_check=lambda directory: {"ready": True, "checks": []},
                icecast_check=lambda path, source_url: {"ready": True, "checks": []},
                audit_cloud_egress_enabled=True,
            )
            self.assertFalse(report["ready"])
            self.assertFalse(report["sections"]["cloud_egress"]["checks"][0]["ok"])

    def test_cloud_egress_gate_is_opt_in(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_HOST=127.0.0.1\n", encoding="utf-8")
            path.chmod(0o640)

            def unexpected(**kwargs):
                raise AssertionError("cloud egress audit should not run")

            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={},
                host_check=lambda env: {"ready": True, "checks": []},
                deployment_check=lambda env, check_filesystem: [],
                units_check=lambda directory: {"ready": True, "checks": []},
                icecast_check=lambda path, source_url: {"ready": True, "checks": []},
                cloud_egress_check=unexpected,
            )
            self.assertNotIn("cloud_egress", report["sections"])

    def test_real_cloud_egress_audit_uses_local_state_and_tx_counter(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            counter = root / "sys" / "eth0" / "statistics" / "tx_bytes"
            counter.parent.mkdir(parents=True)
            counter.write_text("2000000", encoding="ascii")
            state = root / "state.json"
            state.write_text(
                '{"schema_version":1,"interface":"eth0","tx_bytes":1000000,"sampled_at":'
                + str(time.time() - 60) + "}",
                encoding="utf-8",
            )
            report = audit_cloud_egress(
                interface="eth0", state_file=state, usable_uplink_kbps=5000,
                sys_class_net=root / "sys",
            )
            self.assertTrue(report["ready"], report["checks"])
            self.assertEqual(report["interface_egress"]["status"], "measured")
            self.assertEqual(report["interface_egress"]["interval"]["transmitted_bytes"], 1000000)

    def test_real_cloud_egress_audit_fails_closed_on_first_sample(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            counter = root / "sys" / "eth0" / "statistics" / "tx_bytes"
            counter.parent.mkdir(parents=True)
            counter.write_text("2000000", encoding="ascii")
            report = audit_cloud_egress(
                interface="eth0", state_file=root / "missing.json",
                usable_uplink_kbps=5000, sys_class_net=root / "sys",
            )
            self.assertFalse(report["ready"])
            self.assertEqual(report["interface_egress"]["status"], "baseline")

    def test_real_cloud_egress_audit_redacts_local_io_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            report = audit_cloud_egress(
                interface="eth0", state_file=Path(directory) / "missing.json",
                usable_uplink_kbps=5000,
                sys_class_net=Path(directory) / "missing-sys",
            )
            self.assertFalse(report["ready"])
            self.assertEqual(report["checks"][0]["name"], "cloud_egress_evidence")
            self.assertNotIn(directory, str(report))


    def test_disaster_recovery_audit_is_opt_in(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_DATA_DIR=/data\\nRF983_MEDIA_ROOT=/media\\n", encoding="utf-8")
            path.chmod(0o640)
            def unexpected(*args, **kwargs):
                raise AssertionError("disaster recovery audit must remain opt-in")
            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={},
                host_check=lambda env: {"ready": True, "checks": []},
                deployment_check=lambda env, check_filesystem: [],
                units_check=lambda directory: {"ready": True, "checks": []},
                icecast_check=lambda path, source_url: {"ready": True, "checks": []},
                disaster_recovery_check=unexpected,
            )
            self.assertNotIn("disaster_recovery", report["sections"])

    def test_disaster_recovery_audit_integrates_state_and_media_results(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_DATA_DIR=/srv/rf983\\nRF983_MEDIA_ROOT=/srv/rf983/media\\n", encoding="utf-8")
            path.chmod(0o640)
            seen = {}
            def recovery(state_dir, media_dir, **policy):
                seen.update({"state_dir": state_dir, "media_dir": media_dir, **policy})
                return {
                    "ready": True, "decision": "GO",
                    "summary": {"state_archives": {"valid": 2}, "media_archives": {"valid": 1}},
                    "state": {"checks": [{"name": "state_archive_integrity", "ok": True, "detail": "verified"}]},
                    "media": {"checks": [{"name": "media_archive_integrity", "ok": True, "detail": "verified"}]},
                    "filesystem_separation": [{"name": "backup_filesystem_separation", "ok": True, "detail": "separate"}],
                    "scope": "local verification only",
                }
            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={},
                host_check=lambda env: {"ready": True, "checks": []},
                deployment_check=lambda env, check_filesystem: [],
                units_check=lambda directory: {"ready": True, "checks": []},
                icecast_check=lambda path, source_url: {"ready": True, "checks": []},
                audit_disaster_recovery_enabled=True,
                state_backup_directory=Path(directory) / "state-backups",
                backup_directory=Path(directory) / "media-backups",
                recovery_state_max_age_hours=24,
                require_separate_backup_filesystems=True,
                disaster_recovery_check=recovery,
            )
            self.assertTrue(report["ready"])
            section = report["sections"]["disaster_recovery"]
            self.assertTrue(section["ready"])
            self.assertEqual(section["decision"], "GO")
            self.assertEqual(len(section["checks"]), 3)
            self.assertEqual(seen["state_max_age_hours"], 24)
            self.assertTrue(seen["require_separate_filesystems"])
            self.assertEqual(seen["data_directory"], Path("/srv/rf983"))

    def test_disaster_recovery_audit_failure_blocks_readiness(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rf983.env"
            path.write_text("RF983_HOST=127.0.0.1\\n", encoding="utf-8")
            path.chmod(0o640)
            report = collect_readiness(
                env_file=path, unit_dir=directory, process_env={},
                host_check=lambda env: {"ready": True, "checks": []},
                deployment_check=lambda env, check_filesystem: [],
                units_check=lambda directory: {"ready": True, "checks": []},
                icecast_check=lambda path, source_url: {"ready": True, "checks": []},
                audit_disaster_recovery_enabled=True,
                disaster_recovery_check=lambda *args, **kwargs: {
                    "ready": False, "decision": "NO_GO", "summary": {},
                    "state": {"checks": [{"name": "state_fresh", "ok": False, "detail": "stale"}]},
                    "media": {"checks": []}, "filesystem_separation": [], "scope": "local",
                },
            )
            self.assertFalse(report["ready"])
            self.assertFalse(report["sections"]["disaster_recovery"]["ready"])
            self.assertEqual(report["failed"], 1)


if __name__ == "__main__":
    unittest.main()
