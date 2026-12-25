import json, os, stat, sys, tempfile, unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from release_evidence_runner import _load_json, _private_directory, _write_json, _valid_go_report, _validate_public_stream_url, run_release_checks
from verify_release_evidence import verify_bundle


def _release_env(root):
    registry=Path(root)/"rights.json"
    registry.write_text("{}",encoding="utf-8")
    if os.name=="posix": registry.chmod(0o600)
    rights_evidence = Path(root) / "rights-evidence"
    rights_evidence.mkdir(mode=0o700)
    if os.name=="posix": rights_evidence.chmod(0o700)
    c_evidence = Path(root) / "content-evidence"
    c_evidence.mkdir(mode=0o700)
    manifest = c_evidence / "source-permissions.json"
    manifest.write_text('{"schema_version":1,"sources":[]}', encoding="utf-8")
    if os.name=="posix": manifest.chmod(0o600)
    return {"PATH":os.environ.get("PATH",""),"RF983_REQUIRE_MEDIA_RIGHTS":"1", "RF983_REQUIRE_CONTENT_GOVERNANCE":"1",
            "RF983_REQUIRE_MEDIA_PROBE":"1",
            "RF983_MEDIA_RIGHTS_REGISTRY":str(registry),"RF983_MEDIA_RIGHTS_TERRITORY":"IN",
            "RF983_MEDIA_RIGHTS_EVIDENCE_ROOT":str(rights_evidence),
            "RF983_CONTENT_EVIDENCE_ROOT":str(c_evidence),
            "RF983_SOURCE_PERMISSIONS_MANIFEST":"source-permissions.json"}


class ReleaseEvidenceRunnerTests(unittest.TestCase):
    def test_report_loader_rejects_duplicate_keys_recursively(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/"report.json"
            for document in (
                '{"ok":false,"ok":true}',
                '{"checks":{"public_stream":false,"public_stream":true}}',
                '{"reports":[{"generated_at":"old","generated_at":"new"}]}',
            ):
                with self.subTest(document=document):
                    path.write_text(document,encoding="utf-8")
                    with self.assertRaisesRegex(ValueError,"duplicate JSON object key"):
                        _load_json(path)

    def test_report_loader_rejects_oversized_and_non_regular_reports(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/"report.json"
            path.write_bytes(b" "*(2*1024*1024+1))
            with self.assertRaisesRegex(ValueError,"2 MiB"):
                _load_json(path)
            with self.assertRaisesRegex(ValueError,"regular file"):
                _load_json(Path(root))

    def test_go_report_must_contain_all_required_successful_checks(self):
        names = ("host_acceptance", "independent_monitor", "continuous_stream_soak",
                 "concurrent_listener_smoke", "media_decode_audit", "broadcast_rights_clearance", "public_audio_decode", "content_governance_clearance", "part5_content_evidence_clearance")
        valid = {"schema_version": 3, "decision": "GO", "ok": True,
                 "checks": [{"name": name, "ok": True} for name in names]}
        self.assertTrue(_valid_go_report(valid))
        self.assertFalse(_valid_go_report({"decision": "GO"}))
        self.assertFalse(_valid_go_report({**valid, "checks": valid["checks"][:1]}))
        self.assertFalse(_valid_go_report({**valid, "checks": [
            *valid["checks"][:-1], {"name": "public_audio_decode", "ok": False}]}))
        self.assertFalse(_valid_go_report({**valid, "checks": [
            *valid["checks"][:-1], {"name": "unexpected_check", "ok": True}]}))

    def test_release_requires_private_rights_evidence_root(self):
        with tempfile.TemporaryDirectory() as root:
            media=Path(root)/"media"; media.mkdir()
            env=_release_env(root)
            env.pop("RF983_MEDIA_RIGHTS_EVIDENCE_ROOT")
            with self.assertRaisesRegex(ValueError,"RF983_MEDIA_RIGHTS_EVIDENCE_ROOT"):
                run_release_checks(stream_url="https://radio.rf983.in/stream",
                    media_root=media,output_dir=Path(root)/"out",env=env)

    def test_release_requires_owner_only_rights_evidence_root(self):
        if os.name!="posix":
            self.skipTest("POSIX permission bits")
        with tempfile.TemporaryDirectory() as root:
            media=Path(root)/"media"; media.mkdir()
            env=_release_env(root)
            Path(env["RF983_MEDIA_RIGHTS_EVIDENCE_ROOT"]).chmod(0o755)
            with self.assertRaisesRegex(PermissionError,"owner-only"):
                run_release_checks(stream_url="https://radio.rf983.in/stream",
                    media_root=media,output_dir=Path(root)/"out",env=env)

    def test_release_rejects_symlinked_rights_evidence_root(self):
        with tempfile.TemporaryDirectory() as root:
            media=Path(root)/"media"; media.mkdir()
            env=_release_env(root)
            actual=Path(env["RF983_MEDIA_RIGHTS_EVIDENCE_ROOT"])
            linked=Path(root)/"linked-rights-evidence"
            try:
                linked.symlink_to(actual,target_is_directory=True)
            except (OSError,NotImplementedError):
                self.skipTest("directory symlinks are unavailable")
            env["RF983_MEDIA_RIGHTS_EVIDENCE_ROOT"]=str(linked)
            with self.assertRaisesRegex(PermissionError,"symbolic links"):
                run_release_checks(stream_url="https://radio.rf983.in/stream",
                    media_root=media,output_dir=Path(root)/"out",env=env)

    def test_release_requires_protected_part5_content_evidence_root(self):
        with tempfile.TemporaryDirectory() as root:
            media = Path(root) / "media"; media.mkdir()
            env = _release_env(root)
            env.pop("RF983_CONTENT_EVIDENCE_ROOT")
            with self.assertRaisesRegex(ValueError, "RF983_CONTENT_EVIDENCE_ROOT"):
                run_release_checks(stream_url="https://radio.rf983.in/stream",
                    media_root=media, output_dir=Path(root) / "out", env=env)

    def test_release_requires_runtime_rights_enforcement(self):
        with tempfile.TemporaryDirectory() as root:
            media=Path(root)/"media"; media.mkdir()
            with self.assertRaisesRegex(ValueError,"RF983_REQUIRE_MEDIA_RIGHTS=1"):
                run_release_checks(stream_url="https://radio.rf983.in/stream",media_root=media,
                    output_dir=Path(root)/"out",env={"PATH":os.environ.get("PATH","")})

    def test_release_media_root_must_match_runtime_playout_root(self):
        with tempfile.TemporaryDirectory() as root:
            media = Path(root) / "media"; media.mkdir()
            other = Path(root) / "other-media"; other.mkdir()
            env = _release_env(root)
            env["RF983_MEDIA_ROOT"] = str(other)
            with self.assertRaisesRegex(ValueError, "must exactly match RF983_MEDIA_ROOT"):
                run_release_checks(stream_url="https://radio.rf983.in/stream",
                    media_root=media, output_dir=Path(root) / "out", env=env)

    def test_release_requires_existing_non_symlink_rights_registry(self):
        with tempfile.TemporaryDirectory() as root:
            media=Path(root)/"media"; media.mkdir()
            env={"PATH":os.environ.get("PATH",""),"RF983_REQUIRE_MEDIA_RIGHTS":"1",
                 "RF983_REQUIRE_CONTENT_GOVERNANCE":"1","RF983_MEDIA_RIGHTS_REGISTRY":str(Path(root)/"missing.json")}
            with self.assertRaisesRegex(ValueError,"existing regular file"):
                run_release_checks(stream_url="https://radio.rf983.in/stream",media_root=media,
                    output_dir=Path(root)/"out",env=env)

    def test_release_rejects_symlinked_rights_registry(self):
        with tempfile.TemporaryDirectory() as root:
            media=Path(root)/"media"; media.mkdir()
            env=_release_env(root)
            link=Path(root)/"rights-link.json"
            try:
                link.symlink_to(Path(env["RF983_MEDIA_RIGHTS_REGISTRY"]))
            except (OSError,NotImplementedError):
                self.skipTest("symlinks are unavailable")
            env["RF983_MEDIA_RIGHTS_REGISTRY"]=str(link)
            with self.assertRaisesRegex(ValueError,"symbolic-link components"):
                run_release_checks(stream_url="https://radio.rf983.in/stream",media_root=media,
                    output_dir=Path(root)/"out",env=env)

    def test_release_requires_absolute_rights_registry_path(self):
        with tempfile.TemporaryDirectory() as root:
            media=Path(root)/"media"; media.mkdir()
            env=_release_env(root)
            env["RF983_MEDIA_RIGHTS_REGISTRY"]="relative/rights.json"
            with self.assertRaisesRegex(ValueError,"absolute path"):
                run_release_checks(stream_url="https://radio.rf983.in/stream",media_root=media,
                    output_dir=Path(root)/"out",env=env)

    def test_release_rejects_symlinked_parent_of_rights_registry(self):
        with tempfile.TemporaryDirectory() as root:
            media=Path(root)/"media"; media.mkdir()
            env=_release_env(root)
            target=Path(root)/"real-directory"; target.mkdir()
            registry=target/"rights.json"
            registry.write_text("{}",encoding="utf-8")
            link=Path(root)/"linked-directory"
            try:
                link.symlink_to(target, target_is_directory=True)
            except (OSError,NotImplementedError):
                self.skipTest("directory symlinks are unavailable")
            env["RF983_MEDIA_RIGHTS_REGISTRY"]=str(link/"rights.json")
            with self.assertRaisesRegex(ValueError,"symbolic-link components"):
                run_release_checks(stream_url="https://radio.rf983.in/stream",media_root=media,
                    output_dir=Path(root)/"out",env=env)

    def test_release_rejects_group_or_world_writable_rights_registry(self):
        if os.name!="posix":
            self.skipTest("POSIX permission bits")
        with tempfile.TemporaryDirectory() as root:
            media=Path(root)/"media"; media.mkdir()
            env=_release_env(root)
            Path(env["RF983_MEDIA_RIGHTS_REGISTRY"]).chmod(0o666)
            with self.assertRaisesRegex(PermissionError,"group/world permissions"):
                run_release_checks(stream_url="https://radio.rf983.in/stream",media_root=media,
                    output_dir=Path(root)/"out",env=env)

    def test_release_rejects_group_readable_rights_registry(self):
        if os.name!="posix":
            self.skipTest("POSIX permission bits")
        with tempfile.TemporaryDirectory() as root:
            media=Path(root)/"media"; media.mkdir()
            env=_release_env(root)
            Path(env["RF983_MEDIA_RIGHTS_REGISTRY"]).chmod(0o640)
            with self.assertRaisesRegex(PermissionError,"group/world permissions"):
                run_release_checks(stream_url="https://radio.rf983.in/stream",media_root=media,
                    output_dir=Path(root)/"out",env=env)

    def test_release_rejects_world_readable_rights_registry(self):
        if os.name!="posix":
            self.skipTest("POSIX permission bits")
        with tempfile.TemporaryDirectory() as root:
            media=Path(root)/"media"; media.mkdir()
            env=_release_env(root)
            Path(env["RF983_MEDIA_RIGHTS_REGISTRY"]).chmod(0o644)
            with self.assertRaisesRegex(PermissionError,"group/world permissions"):
                run_release_checks(stream_url="https://radio.rf983.in/stream",media_root=media,
                    output_dir=Path(root)/"out",env=env)

    def test_release_uses_the_same_territory_variable_as_runtime(self):
        with tempfile.TemporaryDirectory() as root:
            media=Path(root)/"media"; media.mkdir()
            env=_release_env(root)
            env["RF983_MEDIA_RIGHTS_TERRITORY"]="US"
            def fake(command,env,timeout,stdout=None):
                name=Path(command[1]).name
                if name == "part5_launch_readiness.py":
                    stdout.write(json.dumps({
                        "ok": True, "part5_ready": True, "broadcast_authorized": False,
                        "checked_at": datetime.now(timezone.utc).isoformat(), "territory": "IN",
                        "decision": "PART5_CHECKS_PASSED_REQUIRES_WHOLE_PROJECT_APPROVAL",
                        "checks": {key: {"ok": True} for key in (
                            "runtime_media_rights_gate", "runtime_content_governance_gate",
                            "runtime_media_probe_gate", "runtime_registry_path", "runtime_media_root",
                            "runtime_territory", "station_media_rights_audit",
                            "part5_catalogue_preflight", "content_evidence_provenance",
                            "rights_news_expiry_watch")}}))
                    return 0
                if name=="host_acceptance.py":
                    stdout.write(json.dumps({"ok":True,"checks":[]})); return 0
                if name=="content_governance_preflight.py":
                    stdout.write(json.dumps({"ok":True,"checked":1,"failures":[]})); return 0
                if name=="media_rights.py":
                    self.assertEqual(command[command.index("--territory")+1],"US")
                    _write_json(Path(command[command.index("--json-out")+1]),{
                        "schema_version":1,"generated_at":"2026-12-20T00:00:00+00:00",
                        "territory":"US","ok":False,"summary":{"enabled_assets":0,
                        "assets_with_rights_records":0,"errors":1,"warnings":0},
                        "checked_assets":[],"findings":[]})
                    return 1
                if name=="production_gate.py":
                    self.assertEqual(command[command.index("--rights-territory")+1],"US")
                    _write_json(Path(command[command.index("--report")+1]),{
                        "schema_version":3,"decision":"NO_GO","ok":False,
                        "checks":[{"name":"broadcast_rights_clearance","ok":False}]})
                    return 1
                if name=="rights_evidence_audit.py":
                    stdout.write(json.dumps({"schema_version":1,"ok":True,
                        "summary":{"passed":0,"failed":0,"total":0},"checks":[]}))
                    return 0
                flag="--json-out" if "--json-out" in command else "--report"
                _write_json(Path(command[command.index(flag)+1]),{"ok":True}); return 0
            with patch("release_evidence_runner._run",side_effect=fake):
                result=run_release_checks(stream_url="https://radio.rf983.in/stream",
                    media_root=media,output_dir=Path(root)/"out",env=env)
            self.assertFalse(result["ok"])

    def test_public_listener_requires_exact_https_stream_contract(self):
        for value in (
            "http://radio.example/stream",
            "https://radio.rf983.in/live",
            "https://radio.rf983.in/stream?token=secret",
            "https://radio.rf983.in/stream#fragment",
            "https://radio.example:8443/stream",
            "https://user:pass@radio.example/stream",
            "https://localhost/stream",
            "https://192.168.1.20/stream",
            "https://radio.example.test/stream",
            "https://example.org/stream",
        ):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    _validate_public_stream_url(value)

    def test_public_listener_accepts_canonical_https_stream_url(self):
        _validate_public_stream_url("https://radio.rf983.in/stream")
        _validate_public_stream_url("https://radio.rf983.in:443/stream")

    def test_rejects_non_http_listener(self):
        with tempfile.TemporaryDirectory() as root:
            media = Path(root) / "media"; media.mkdir()
            with self.assertRaises(ValueError):
                run_release_checks(stream_url="icecast://localhost/live", media_root=media, output_dir=Path(root) / "out")

    def test_rejects_embedded_credentials(self):
        with tempfile.TemporaryDirectory() as root:
            media = Path(root) / "media"; media.mkdir()
            with self.assertRaises(ValueError):
                run_release_checks(stream_url="https://user:secret@example.test/live", media_root=media, output_dir=Path(root) / "out")

    def test_rejects_missing_media_root(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValueError):
                run_release_checks(stream_url="https://radio.rf983.in/stream", media_root=Path(root) / "missing", output_dir=Path(root) / "out", env=_release_env(root))

    def test_rejects_insecure_existing_evidence_directory(self):
        if os.name != "posix": self.skipTest("POSIX permissions")
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / "out"; output.mkdir(mode=0o755); output.chmod(0o755)
            with self.assertRaises(PermissionError): _private_directory(output)

    def test_json_report_is_owner_only_and_atomic(self):
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "report.json"; _write_json(target, {"ok": True})
            self.assertEqual(json.loads(target.read_text()), {"ok": True})
            self.assertFalse(target.with_name("report.json.tmp").exists())
            if os.name == "posix": self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)

    def test_allows_extended_audio_decode_window(self):
        with tempfile.TemporaryDirectory() as root:
            media = Path(root) / "media"; media.mkdir()
            with patch("release_evidence_runner._run", return_value=1):
                with self.assertRaisesRegex(ValueError, "86365"):
                    run_release_checks(stream_url="https://radio.rf983.in/stream", media_root=media,
                        output_dir=Path(root) / "out", audio_seconds=86366, env=_release_env(root))

    def test_runs_all_ten_artifacts_and_verifier_accepts_the_exact_bundle(self):
        with tempfile.TemporaryDirectory() as root:
            media = Path(root) / "media"; media.mkdir(); output = Path(root) / "evidence"
            def fake(command, env, timeout, stdout=None):
                name = Path(command[1]).name
                if name == "part5_launch_readiness.py":
                    stdout.write(json.dumps({
                        "ok": True, "part5_ready": True, "broadcast_authorized": False,
                        "checked_at": datetime.now(timezone.utc).isoformat(), "territory": "IN",
                        "decision": "PART5_CHECKS_PASSED_REQUIRES_WHOLE_PROJECT_APPROVAL",
                        "checks": {key: {"ok": True} for key in (
                            "runtime_media_rights_gate", "runtime_content_governance_gate",
                            "runtime_media_probe_gate", "runtime_registry_path", "runtime_media_root",
                            "runtime_territory", "station_media_rights_audit",
                            "part5_catalogue_preflight", "content_evidence_provenance",
                            "rights_news_expiry_watch")}}))
                    return 0
                if name == "rights_evidence_audit.py":
                    stdout.write(json.dumps({"schema_version":1,"ok":True,
                        "summary":{"passed":1,"failed":0,"total":1},
                        "checks":[{"ok":True,"code":"verified"}]})); return 0
                if name == "host_acceptance.py":
                    stdout.write(json.dumps({"ok": True, "checks": []})); return 0
                if name == "content_governance_preflight.py":
                    stdout.write(json.dumps({"ok": True, "checked": 1, "failures": []})); return 0
                if name == "media_rights.py":
                    _write_json(Path(command[command.index("--json-out") + 1]), {
                        "schema_version": 1, "generated_at": "2026-12-20T00:00:00+00:00",
                        "territory": "IN", "ok": True,
                        "summary": {"enabled_assets": 1, "assets_with_rights_records": 1, "errors": 0, "warnings": 0},
                        "checked_assets": [{"id": "track-1"}], "findings": []})
                    return 0
                if name == "continuous_monitor.py":
                    _write_json(Path(command[command.index("--report") + 1]), {"ok": True, "checked_at": "2026-12-20T00:00:00+00:00"}); return 0
                if name in {"stream_soak_test.py", "listener_load_test.py", "media_audit.py", "audio_stream_probe.py"}:
                    flag = "--json-out" if "--json-out" in command else "--report"
                    _write_json(Path(command[command.index(flag) + 1]), {"ok": True}); return 0
                if name == "production_gate.py":
                    decision = {"schema_version": 3, "decision": "GO", "ok": True,
                                "generated_at": "2026-12-20T00:00:00+00:00",
                                "checks": [{"name": name, "ok": True} for name in (
                                    "host_acceptance", "independent_monitor", "continuous_stream_soak",
                                    "concurrent_listener_smoke", "media_decode_audit", "broadcast_rights_clearance", "public_audio_decode", "content_governance_clearance", "part5_content_evidence_clearance")]}
                    _write_json(Path(command[command.index("--report") + 1]), decision); return 0
                raise AssertionError(name)
            with patch("release_evidence_runner._run", side_effect=fake) as call:
                result = run_release_checks(stream_url="https://radio.rf983.in/stream", media_root=media,
                    output_dir=output, audio_seconds=3600, env=_release_env(root))
            self.assertTrue(result["ok"]); self.assertEqual(call.call_count, 11)
            self.assertEqual(len(result["steps"]), 10)
            self.assertTrue(Path(result["decision_report"]).is_file())
            manifest = json.loads(Path(result["integrity_manifest"]).read_text())
            self.assertEqual(manifest["decision"], "GO")
            self.assertEqual(len(manifest["artifacts"]), 10)
            self.assertTrue(all(len(item["sha256"]) == 64 and item["bytes"] > 0 for item in manifest["artifacts"]))
            verified = verify_bundle(Path(result["evidence_directory"]))
            self.assertTrue(verified["ok"])
            self.assertEqual(len(verified["verified_files"]), 10)
            self.assertIn("content_governance", verified["verified_files"])
            self.assertIn("part5", verified["verified_files"])
            audio_call = next(call.args[0] for call in call.call_args_list if Path(call.args[0][1]).name == "audio_stream_probe.py")
            gate_call = next(call.args[0] for call in call.call_args_list if Path(call.args[0][1]).name == "production_gate.py")
            self.assertEqual(audio_call[audio_call.index("--max-silence-seconds") + 1], "3")
            self.assertEqual(gate_call[gate_call.index("--max-silence-seconds") + 1], "3")
            self.assertEqual(gate_call[gate_call.index("--max-age-hours") + 1], "24")
            self.assertEqual(audio_call[audio_call.index("--duration") + 1], "3600")

    def test_near_day_audio_decode_accounts_for_default_producer_timeouts(self):
        with tempfile.TemporaryDirectory() as root:
            media = Path(root) / "media"; media.mkdir(); output = Path(root) / "evidence"
            def fake(command, env, timeout, stdout=None):
                name = Path(command[1]).name
                if name == "part5_launch_readiness.py":
                    stdout.write(json.dumps({
                        "ok": True, "part5_ready": True, "broadcast_authorized": False,
                        "checked_at": datetime.now(timezone.utc).isoformat(), "territory": "IN",
                        "decision": "PART5_CHECKS_PASSED_REQUIRES_WHOLE_PROJECT_APPROVAL",
                        "checks": {key: {"ok": True} for key in (
                            "runtime_media_rights_gate", "runtime_content_governance_gate",
                            "runtime_media_probe_gate", "runtime_registry_path", "runtime_media_root",
                            "runtime_territory", "station_media_rights_audit",
                            "part5_catalogue_preflight", "content_evidence_provenance",
                            "rights_news_expiry_watch")}}))
                    return 0
                if name == "rights_evidence_audit.py":
                    stdout.write(json.dumps({"schema_version":1,"ok":True,
                        "summary":{"passed":1,"failed":0,"total":1},
                        "checks":[{"ok":True,"code":"verified"}]})); return 0
                if name == "host_acceptance.py":
                    stdout.write(json.dumps({"ok": True, "checks": []})); return 0
                if name == "content_governance_preflight.py":
                    stdout.write(json.dumps({"ok": True, "checked": 1, "failures": []})); return 0
                if name == "production_gate.py":
                    decision = {"schema_version": 3, "decision": "GO", "ok": True,
                                "checks": [{"name": name, "ok": True} for name in (
                                    "host_acceptance", "independent_monitor", "continuous_stream_soak",
                                    "concurrent_listener_smoke", "media_decode_audit", "broadcast_rights_clearance", "public_audio_decode", "content_governance_clearance", "part5_content_evidence_clearance")]}
                    _write_json(Path(command[command.index("--report") + 1]), decision); return 0
                flag = "--json-out" if "--json-out" in command else "--report"
                _write_json(Path(command[command.index(flag) + 1]), {"ok": True}); return 0
            with patch("release_evidence_runner._run", side_effect=fake) as call:
                run_release_checks(stream_url="https://radio.rf983.in/stream", media_root=media,
                    output_dir=output, audio_seconds=86365, command_timeout=86400,
                    env=_release_env(root))
            gate_call = next(call.args[0] for call in call.call_args_list
                             if Path(call.args[0][1]).name == "production_gate.py")
            # With the default 300-second soak, the configured producers can
            # take just over 48 hours; the gate allows 50 hours for the earliest report.
            self.assertEqual(gate_call[gate_call.index("--max-age-hours") + 1], "50")
            audio_call = next(call.args[0] for call in call.call_args_list
                              if Path(call.args[0][1]).name == "audio_stream_probe.py")
            self.assertEqual(audio_call[audio_call.index("--timeout") + 1], "86380")

    def test_maximum_soak_and_audio_use_their_combined_freshness_window(self):
        with tempfile.TemporaryDirectory() as root:
            media = Path(root) / "media"; media.mkdir(); output = Path(root) / "evidence"
            def fake(command, env, timeout, stdout=None):
                name = Path(command[1]).name
                if name == "part5_launch_readiness.py":
                    stdout.write(json.dumps({
                        "ok": True, "part5_ready": True, "broadcast_authorized": False,
                        "checked_at": datetime.now(timezone.utc).isoformat(), "territory": "IN",
                        "decision": "PART5_CHECKS_PASSED_REQUIRES_WHOLE_PROJECT_APPROVAL",
                        "checks": {key: {"ok": True} for key in (
                            "runtime_media_rights_gate", "runtime_content_governance_gate",
                            "runtime_media_probe_gate", "runtime_registry_path", "runtime_media_root",
                            "runtime_territory", "station_media_rights_audit",
                            "part5_catalogue_preflight", "content_evidence_provenance",
                            "rights_news_expiry_watch")}}))
                    return 0
                if name == "rights_evidence_audit.py":
                    stdout.write(json.dumps({"schema_version":1,"ok":True,
                        "summary":{"passed":1,"failed":0,"total":1},
                        "checks":[{"ok":True,"code":"verified"}]})); return 0
                if name == "host_acceptance.py":
                    stdout.write(json.dumps({"ok": True, "checks": []})); return 0
                if name == "content_governance_preflight.py":
                    stdout.write(json.dumps({"ok": True, "checked": 1, "failures": []})); return 0
                if name == "production_gate.py":
                    decision = {"schema_version": 3, "decision": "GO", "ok": True,
                                "checks": [{"name": item, "ok": True} for item in (
                                    "host_acceptance", "independent_monitor", "continuous_stream_soak",
                                    "concurrent_listener_smoke", "media_decode_audit", "broadcast_rights_clearance",
                                    "public_audio_decode", "content_governance_clearance", "part5_content_evidence_clearance")]}
                    _write_json(Path(command[command.index("--report") + 1]), decision); return 0
                flag = "--json-out" if "--json-out" in command else "--report"
                _write_json(Path(command[command.index(flag) + 1]), {"ok": True}); return 0
            with patch("release_evidence_runner._run", side_effect=fake) as call:
                run_release_checks(stream_url="https://radio.rf983.in/stream", media_root=media,
                    output_dir=output, soak_seconds=86370, audio_seconds=86365,
                    command_timeout=86400, env=_release_env(root))
            gate_call = next(call.args[0] for call in call.call_args_list
                             if Path(call.args[0][1]).name == "production_gate.py")
            # The largest soak accepted alongside the 30-second shutdown margin,
            # plus near-24-hour audio, requires a 74-hour evidence window.
            self.assertEqual(gate_call[gate_call.index("--max-age-hours") + 1], "74")

    def test_zero_exit_with_malformed_go_report_is_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            media = Path(root) / "media"; media.mkdir(); output = Path(root) / "evidence"
            def fake(command, env, timeout, stdout=None):
                name = Path(command[1]).name
                if name == "part5_launch_readiness.py":
                    stdout.write(json.dumps({
                        "ok": True, "part5_ready": True, "broadcast_authorized": False,
                        "checked_at": datetime.now(timezone.utc).isoformat(), "territory": "IN",
                        "decision": "PART5_CHECKS_PASSED_REQUIRES_WHOLE_PROJECT_APPROVAL",
                        "checks": {key: {"ok": True} for key in (
                            "runtime_media_rights_gate", "runtime_content_governance_gate",
                            "runtime_media_probe_gate", "runtime_registry_path", "runtime_media_root",
                            "runtime_territory", "station_media_rights_audit",
                            "part5_catalogue_preflight", "content_evidence_provenance",
                            "rights_news_expiry_watch")}}))
                    return 0
                if name == "rights_evidence_audit.py":
                    stdout.write(json.dumps({"schema_version":1,"ok":True,
                        "summary":{"passed":1,"failed":0,"total":1},
                        "checks":[{"ok":True,"code":"verified"}]})); return 0
                if name == "host_acceptance.py":
                    stdout.write(json.dumps({"ok": True, "checks": []})); return 0
                if name == "content_governance_preflight.py":
                    stdout.write(json.dumps({"ok": True, "checked": 1, "failures": []})); return 0
                flag = "--json-out" if "--json-out" in command else "--report"
                if name == "production_gate.py":
                    _write_json(Path(command[command.index("--report") + 1]), {"decision": "GO"}); return 0
                _write_json(Path(command[command.index(flag) + 1]), {"ok": True}); return 0
            with patch("release_evidence_runner._run", side_effect=fake):
                result = run_release_checks(stream_url="https://radio.rf983.in/stream", media_root=media,
                    output_dir=output, env=_release_env(root))
            self.assertFalse(result["ok"]); self.assertEqual(result["gate_exit_code"], 2)

    def test_nonzero_producer_forces_failed_evidence(self):
        with tempfile.TemporaryDirectory() as root:
            media = Path(root) / "media"; media.mkdir(); output = Path(root) / "evidence"
            def fake(command, env, timeout, stdout=None):
                name = Path(command[1]).name
                if name == "part5_launch_readiness.py":
                    stdout.write(json.dumps({
                        "ok": True, "part5_ready": True, "broadcast_authorized": False,
                        "checked_at": datetime.now(timezone.utc).isoformat(), "territory": "IN",
                        "decision": "PART5_CHECKS_PASSED_REQUIRES_WHOLE_PROJECT_APPROVAL",
                        "checks": {key: {"ok": True} for key in (
                            "runtime_media_rights_gate", "runtime_content_governance_gate",
                            "runtime_media_probe_gate", "runtime_registry_path", "runtime_media_root",
                            "runtime_territory", "station_media_rights_audit",
                            "part5_catalogue_preflight", "content_evidence_provenance",
                            "rights_news_expiry_watch")}}))
                    return 0
                if name == "rights_evidence_audit.py":
                    stdout.write(json.dumps({"schema_version":1,"ok":True,
                        "summary":{"passed":1,"failed":0,"total":1},
                        "checks":[{"ok":True,"code":"verified"}]})); return 0
                if name == "host_acceptance.py":
                    stdout.write(json.dumps({"ok": True, "checks": []})); return 1
                if name == "content_governance_preflight.py":
                    stdout.write(json.dumps({"ok": True, "checked": 1, "failures": []})); return 0
                if name == "production_gate.py":
                    host = Path(command[command.index("--host-report") + 1])
                    self.assertFalse(json.loads(host.read_text())["ok"])
                    decision = {"schema_version": 3, "decision": "NO_GO", "ok": False,
                                "checks": [{"name": "host", "ok": False}]}
                    _write_json(Path(command[command.index("--report") + 1]), decision); return 1
                flag = "--json-out" if "--json-out" in command else "--report"
                _write_json(Path(command[command.index(flag) + 1]), {"ok": True}); return 0
            with patch("release_evidence_runner._run", side_effect=fake):
                result = run_release_checks(stream_url="https://radio.rf983.in/stream", media_root=media,
                    output_dir=output, env=_release_env(root))
            self.assertFalse(result["ok"])


    def test_evidence_directory_rejects_symlinked_parent(self):
        with tempfile.TemporaryDirectory() as root:
            real = Path(root) / "real"; real.mkdir()
            linked = Path(root) / "linked"
            try:
                linked.symlink_to(real, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("directory symlinks are unavailable")
            with self.assertRaisesRegex(PermissionError, "symbolic links"):
                _private_directory(linked / "evidence")

    def test_evidence_directory_requires_absolute_path(self):
        with self.assertRaisesRegex(ValueError, "absolute"):
            _private_directory(Path("relative/evidence"))

    def test_json_writer_rejects_symlinked_parent(self):
        with tempfile.TemporaryDirectory() as root:
            real = Path(root) / "real"; real.mkdir()
            linked = Path(root) / "linked"
            try:
                linked.symlink_to(real, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("directory symlinks are unavailable")
            with self.assertRaisesRegex(PermissionError, "symbolic links"):
                _write_json(linked / "report.json", {"ok": True})

    def test_release_rejects_symlinked_media_root_ancestor(self):
        with tempfile.TemporaryDirectory() as root:
            media = Path(root) / "real-media"; media.mkdir()
            linked = Path(root) / "linked-media"
            try:
                linked.symlink_to(media, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("directory symlinks are unavailable")
            env = _release_env(root)
            with self.assertRaisesRegex(PermissionError, "symbolic links"):
                run_release_checks(stream_url="https://radio.rf983.in/stream",
                    media_root=linked, output_dir=Path(root) / "out", env=env)

    def test_release_rejects_relative_output_directory(self):
        with tempfile.TemporaryDirectory() as root:
            media = Path(root) / "media"; media.mkdir()
            with self.assertRaisesRegex(ValueError, "absolute"):
                run_release_checks(stream_url="https://radio.rf983.in/stream",
                    media_root=media, output_dir=Path("relative/evidence"),
                    env=_release_env(root))


if __name__ == "__main__":
    unittest.main()
