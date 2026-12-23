import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from verify_release_evidence import EvidenceError, verify_bundle


GO_CHECKS = (
    "host_acceptance", "independent_monitor", "continuous_stream_soak",
    "concurrent_listener_smoke", "media_decode_audit",
    "broadcast_rights_clearance", "public_audio_decode",
    "content_governance_clearance", "part5_content_evidence_clearance",
)
PRODUCER_STEPS = (
    "host_acceptance", "broadcast_rights_clearance",
    "content_governance_clearance", "part5_content_evidence_clearance", "monitor", "soak", "listeners", "media", "audio",
)
ARTIFACTS = (
    "host", "monitor", "soak", "listeners", "media", "rights",
    "audio", "content_governance", "part5", "decision",
)


class VerifyReleaseEvidenceTests(unittest.TestCase):
    def _bundle(self, root: Path) -> Path:
        directory = root / "run"
        directory.mkdir()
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

    def test_verifies_exact_runner_bundle_including_content_governance(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = verify_bundle(self._bundle(Path(tmp)))
            self.assertTrue(result["ok"])
            self.assertEqual(len(result["verified_files"]), 10)
            self.assertIn("content_governance", result["verified_files"])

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
            with self.assertRaisesRegex(EvidenceError, "symbolic link"):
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
            with self.assertRaisesRegex(EvidenceError, "exactly nine"):
                verify_bundle(directory)

    def test_rejects_go_decision_with_missing_required_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            decision = json.loads((directory / "decision.json").read_text())
            decision["checks"] = decision["checks"][:-1]
            self._rewrite_decision(directory, decision)
            with self.assertRaisesRegex(EvidenceError, "exactly nine"):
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
            with self.assertRaisesRegex(EvidenceError, "exactly nine"):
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

    def test_rejects_non_go_decision_with_zero_gate_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            decision = {"schema_version": 3, "decision": "NO_GO", "ok": False, "checks": []}
            self._rewrite_decision(directory, decision, gate_code=0)
            with self.assertRaisesRegex(EvidenceError, "non-GO decision"):
                verify_bundle(directory)


if __name__ == "__main__":
    unittest.main()
