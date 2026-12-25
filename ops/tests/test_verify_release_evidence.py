import hashlib
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import verify_release_evidence
from verify_release_evidence import EvidenceError, verify_bundle


GO_CHECKS = (
    "host_acceptance", "independent_monitor", "continuous_stream_soak",
    "concurrent_listener_smoke", "media_decode_audit",
    "broadcast_rights_clearance", "public_audio_decode",
    "content_governance_clearance", "part5_content_evidence_clearance",
)
PRODUCER_STEPS = (
    "host_acceptance", "broadcast_rights_clearance",
    "rights_evidence_file_integrity", "content_governance_clearance",
    "part5_content_evidence_clearance", "monitor", "soak", "listeners", "media", "audio",
)
ARTIFACTS = (
    "host", "monitor", "soak", "listeners", "media", "rights",
    "audio", "content_governance", "part5", "decision",
)


class VerifyReleaseEvidenceTests(unittest.TestCase):
    def _bundle(self, root: Path) -> Path:
        directory = root / "run"
        directory.mkdir(mode=0o700)
        if os.name == "posix":
            directory.chmod(0o700)
        payloads = {
            name: {"ok": True} for name in ARTIFACTS if name != "decision"
        }
        payloads["decision"] = {
            "schema_version": 3, "decision": "GO", "ok": True,
            "checks": [{"name": name, "ok": True} for name in GO_CHECKS],
        }
        artifacts = []
        for name, payload in payloads.items():
            raw = (json.dumps(payload, sort_keys=True) + "\n").encode()
            (directory / f"{name}.json").write_bytes(raw)
            if os.name == "posix":
                (directory / f"{name}.json").chmod(0o600)
            artifacts.append({
                "name": name, "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            })
        manifest = {
            "schema_version": 1, "decision": "GO", "gate_exit_code": 0,
            "steps": [{"name": name, "exit_code": 0} for name in PRODUCER_STEPS],
            "artifacts": artifacts,
        }
        (directory / "integrity-manifest.json").write_text(json.dumps(manifest))
        if os.name == "posix":
            (directory / "integrity-manifest.json").chmod(0o600)
        return directory

    def _rewrite_decision(self, directory: Path, decision: dict, *, gate_code=0,
                          step_overrides=None):
        decision_path = directory / "decision.json"
        raw = (json.dumps(decision, sort_keys=True) + "\n").encode()
        decision_path.write_bytes(raw)
        manifest_path = directory / "integrity-manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["decision"] = decision.get("decision", "INVALID")
        manifest["gate_exit_code"] = gate_code
        if step_overrides:
            for step in manifest["steps"]:
                if step["name"] in step_overrides:
                    step["exit_code"] = step_overrides[step["name"]]
        for item in manifest["artifacts"]:
            if item["name"] == "decision":
                item["bytes"] = len(raw)
                item["sha256"] = hashlib.sha256(raw).hexdigest()
        manifest_path.write_text(json.dumps(manifest))

    def test_schema_versions_must_be_exact_integers(self):
        for value in (1.0, "1", True, None):
            with self.subTest(manifest_schema=value), tempfile.TemporaryDirectory() as tmp:
                directory = self._bundle(Path(tmp))
                manifest_path = directory / "integrity-manifest.json"
                manifest = json.loads(manifest_path.read_text())
                manifest["schema_version"] = value
                manifest_path.write_text(json.dumps(manifest))
                with self.assertRaisesRegex(EvidenceError, "manifest schema"):
                    verify_bundle(directory)

        for value in (3.0, "3", True, None):
            with self.subTest(decision_schema=value), tempfile.TemporaryDirectory() as tmp:
                directory = self._bundle(Path(tmp))
                decision = json.loads((directory / "decision.json").read_text())
                decision["schema_version"] = value
                self._rewrite_decision(directory, decision)
                with self.assertRaisesRegex(EvidenceError, "schema 3"):
                    verify_bundle(directory)

    def test_exit_codes_must_be_shell_range_integers(self):
        for value in (-1, 256, True, 1.0, "1"):
            with self.subTest(gate_exit_code=value), tempfile.TemporaryDirectory() as tmp:
                directory = self._bundle(Path(tmp))
                decision = json.loads((directory / "decision.json").read_text())
                self._rewrite_decision(directory, decision, gate_code=value)
                with self.assertRaisesRegex(EvidenceError, "gate exit code"):
                    verify_bundle(directory)

            with self.subTest(producer_exit_code=value), tempfile.TemporaryDirectory() as tmp:
                directory = self._bundle(Path(tmp))
                decision = json.loads((directory / "decision.json").read_text())
                self._rewrite_decision(
                    directory, decision, step_overrides={"audio": value}
                )
                with self.assertRaisesRegex(EvidenceError, "producer exit code"):
                    verify_bundle(directory)

    def test_verifies_exact_runner_bundle_including_part5_content_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = verify_bundle(self._bundle(Path(tmp)))
            self.assertTrue(result["ok"])
            self.assertEqual(len(result["verified_files"]), 10)
            self.assertIn("content_governance", result["verified_files"])
            self.assertIn("part5", result["verified_files"])

    def test_detects_modified_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            with (directory / "audio.json").open("a") as handle:
                handle.write("tampered")
            with self.assertRaisesRegex(EvidenceError, "integrity mismatch"):
                verify_bundle(directory)

    def test_rejects_missing_content_governance_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            (directory / "content_governance.json").unlink()
            with self.assertRaisesRegex(EvidenceError, "cannot safely open"):
                verify_bundle(directory)

    def test_rejects_missing_part5_evidence_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            (directory / "part5.json").unlink()
            with self.assertRaisesRegex(EvidenceError, "cannot safely open"):
                verify_bundle(directory)

    def test_rejects_missing_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            (directory / "media.json").unlink()
            with self.assertRaisesRegex(EvidenceError, "cannot safely open"):
                verify_bundle(directory)

    def test_rejects_duplicate_or_traversal_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            path = directory / "integrity-manifest.json"
            manifest = json.loads(path.read_text())
            manifest["artifacts"][0]["name"] = "../outside"
            path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(EvidenceError, "unexpected artifact"):
                verify_bundle(directory)

    def test_rejects_symlinked_evidence_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            target = directory / "host.json"
            target.unlink()
            target.symlink_to(directory / "monitor.json")
            with self.assertRaisesRegex(EvidenceError, "cannot safely open"):
                verify_bundle(directory)

    def test_rejects_symlinked_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            manifest = directory / "integrity-manifest.json"
            target = directory / "manifest-real.json"
            manifest.rename(target)
            manifest.symlink_to(target)
            with self.assertRaisesRegex(EvidenceError, "cannot safely open"):
                verify_bundle(directory)

    def test_rejects_symlinked_parent_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = self._bundle(root)
            alias = root / "alias"
            alias.symlink_to(directory, target_is_directory=True)
            with self.assertRaisesRegex(EvidenceError, "safely open evidence directory"):
                verify_bundle(alias)

    def test_rejects_oversized_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            (directory / "integrity-manifest.json").write_bytes(b" " * 1_000_001)
            with self.assertRaisesRegex(EvidenceError, "safe size limit"):
                verify_bundle(directory)

    def test_rejects_go_decision_with_nonzero_gate_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            decision = json.loads((directory / "decision.json").read_text())
            self._rewrite_decision(directory, decision, gate_code=2)
            with self.assertRaisesRegex(EvidenceError, "GO decision"):
                verify_bundle(directory)

    def test_rejects_go_decision_with_missing_required_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            decision = json.loads((directory / "decision.json").read_text())
            decision["checks"] = decision["checks"][:-1]
            self._rewrite_decision(directory, decision)
            with self.assertRaisesRegex(EvidenceError, "exactly nine uniquely named boolean release checks"):
                verify_bundle(directory)

    def test_rejects_go_decision_with_unknown_or_duplicate_checks(self):
        for replacement in ("unexpected_check", GO_CHECKS[0]):
            with self.subTest(replacement=replacement), tempfile.TemporaryDirectory() as tmp:
                directory = self._bundle(Path(tmp))
                decision = json.loads((directory / "decision.json").read_text())
                decision["checks"][-1]["name"] = replacement
                self._rewrite_decision(directory, decision)
                with self.assertRaisesRegex(EvidenceError, "exactly nine"):
                    verify_bundle(directory)

    def test_rejects_go_when_content_governance_producer_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            decision = json.loads((directory / "decision.json").read_text())
            self._rewrite_decision(
                directory, decision,
                step_overrides={"content_governance_clearance": 1},
            )
            with self.assertRaisesRegex(EvidenceError, "producer exit statuses"):
                verify_bundle(directory)

    def test_rejects_go_when_part5_evidence_producer_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            decision = json.loads((directory / "decision.json").read_text())
            self._rewrite_decision(
                directory, decision,
                step_overrides={"part5_content_evidence_clearance": 1},
            )
            with self.assertRaisesRegex(EvidenceError, "producer exit statuses"):
                verify_bundle(directory)

    def test_rejects_go_when_part5_required_check_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            decision = json.loads((directory / "decision.json").read_text())
            decision["checks"] = [
                check for check in decision["checks"]
                if check["name"] != "part5_content_evidence_clearance"
            ]
            self._rewrite_decision(directory, decision)
            with self.assertRaisesRegex(EvidenceError, "exactly nine"):
                verify_bundle(directory)

    def test_rejects_go_when_part5_required_check_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            decision = json.loads((directory / "decision.json").read_text())
            for check in decision["checks"]:
                if check["name"] == "part5_content_evidence_clearance":
                    check["ok"] = False
            self._rewrite_decision(directory, decision)
            with self.assertRaisesRegex(EvidenceError, "nine passing release checks"):
                verify_bundle(directory)

    def test_rejects_go_when_part5_producer_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            decision = json.loads((directory / "decision.json").read_text())
            self._rewrite_decision(
                directory, decision,
                step_overrides={"part5_content_evidence_clearance": 1},
            )
            with self.assertRaisesRegex(EvidenceError, "producer exit statuses"):
                verify_bundle(directory)

    def test_rejects_go_when_any_producer_exit_status_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            decision = json.loads((directory / "decision.json").read_text())
            self._rewrite_decision(directory, decision, step_overrides={"audio": 1})
            with self.assertRaisesRegex(EvidenceError, "producer exit statuses"):
                verify_bundle(directory)

    def test_verifies_well_formed_no_go_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            decision = {
                "schema_version": 3, "decision": "NO_GO", "ok": False,
                "checks": [
                    {"name": name, "ok": name != GO_CHECKS[0]}
                    for name in GO_CHECKS
                ],
            }
            self._rewrite_decision(directory, decision, gate_code=2)
            result = verify_bundle(directory)
            self.assertTrue(result["ok"])
            self.assertEqual(result["decision"], "NO_GO")
            self.assertEqual(result["gate_exit_code"], 2)

    def test_rejects_malformed_no_go_decision_contracts(self):
        invalid_decisions = (
            {"schema_version": 3, "decision": "MAYBE", "ok": False,
             "checks": [{"name": name, "ok": False} for name in GO_CHECKS]},
            {"schema_version": 3, "decision": ["NO_GO"], "ok": False,
             "checks": [{"name": name, "ok": False} for name in GO_CHECKS]},
            {"schema_version": 3, "decision": "NO_GO", "ok": True,
             "checks": [{"name": name, "ok": False} for name in GO_CHECKS]},
            {"schema_version": 3, "decision": "NO_GO", "ok": False,
             "checks": [{"name": name, "ok": True} for name in GO_CHECKS[:-1]]},
            {"schema_version": 3, "decision": "NO_GO", "ok": False,
             "checks": [{"name": name, "ok": True} for name in GO_CHECKS]},
        )
        for decision in invalid_decisions:
            with self.subTest(decision=decision), tempfile.TemporaryDirectory() as tmp:
                directory = self._bundle(Path(tmp))
                self._rewrite_decision(directory, decision, gate_code=2)
                with self.assertRaises(EvidenceError):
                    verify_bundle(directory)

    def test_rejects_non_go_decision_with_zero_gate_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            decision = {
                "schema_version": 3, "decision": "NO_GO", "ok": False,
                "checks": [
                    {"name": name, "ok": name != GO_CHECKS[0]}
                    for name in GO_CHECKS
                ],
            }
            self._rewrite_decision(directory, decision, gate_code=0)
            with self.assertRaisesRegex(EvidenceError, "NO_GO decision"):
                verify_bundle(directory)

    def test_rejects_group_or_world_accessible_evidence_directory(self):
        if os.name != "posix":
            self.skipTest("POSIX permissions")
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            directory.chmod(0o755)
            with self.assertRaisesRegex(EvidenceError, "owner-only"):
                verify_bundle(directory)

    def test_rejects_group_or_world_accessible_evidence_file(self):
        if os.name != "posix":
            self.skipTest("POSIX permissions")
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            (directory / "part5.json").chmod(0o644)
            with self.assertRaisesRegex(EvidenceError, "owner-only"):
                verify_bundle(directory)

    def test_rejects_hard_linked_evidence_artifact(self):
        if os.name != "posix":
            self.skipTest("POSIX hard-link semantics")
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            os.link(directory / "part5.json", directory / "part5-copy.json")
            with self.assertRaisesRegex(EvidenceError, "hard-linked"):
                verify_bundle(directory)

    def test_detects_evidence_directory_replacement_after_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = self._bundle(root)
            replacement = root / "replacement"
            replacement.mkdir(mode=0o700)
            original_open = verify_release_evidence._open_evidence_directory

            def open_then_swap(path):
                descriptor = original_open(path)
                moved = root / "original"
                path.rename(moved)
                path.symlink_to(replacement, target_is_directory=True)
                return descriptor

            with patch.object(
                verify_release_evidence, "_open_evidence_directory", side_effect=open_then_swap
            ):
                with self.assertRaisesRegex(EvidenceError, "changed during verification"):
                    verify_bundle(directory)


if __name__ == "__main__":
    unittest.main()
