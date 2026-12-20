import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from verify_release_evidence import EvidenceError, verify_bundle


class VerifyReleaseEvidenceTests(unittest.TestCase):
    def _bundle(self, root: Path) -> Path:
        directory = root / "run"
        directory.mkdir()
        payloads = {
            "host": {"ok": True},
            "monitor": {"ok": True},
            "soak": {"ok": True},
            "listeners": {"ok": True},
            "media": {"ok": True},
            "audio": {"ok": True},
            "decision": {
                "schema_version": 2, "decision": "GO", "ok": True,
                "checks": [{"name": "all_acceptance_checks", "ok": True}],
            },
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
            "steps": [
                {"name": name, "exit_code": 0}
                for name in ("host_acceptance", "monitor", "soak", "listeners", "media", "audio")
            ],
            "artifacts": artifacts,
        }
        (directory / "integrity-manifest.json").write_text(json.dumps(manifest))
        return directory

    def test_verifies_complete_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = verify_bundle(self._bundle(Path(tmp)))
            self.assertTrue(result["ok"])
            self.assertEqual(len(result["verified_files"]), 7)

    def test_detects_modified_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            with (directory / "audio.json").open("a") as handle:
                handle.write("tampered")
            with self.assertRaisesRegex(EvidenceError, "integrity mismatch"):
                verify_bundle(directory)

    def test_rejects_missing_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            (directory / "media.json").unlink()
            with self.assertRaisesRegex(EvidenceError, "missing or unsafe"):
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
        if not hasattr(os, "symlink"):
            self.skipTest("symlinks unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            target = directory / "host.json"
            target.unlink()
            target.symlink_to(directory / "monitor.json")
            with self.assertRaisesRegex(EvidenceError, "missing or unsafe"):
                verify_bundle(directory)

    def test_rejects_go_decision_with_nonzero_gate_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = self._bundle(Path(tmp))
            path = directory / "integrity-manifest.json"
            manifest = json.loads(path.read_text())
            manifest["gate_exit_code"] = 2
            path.write_text(json.dumps(manifest))
            # Rebuild the decision artifact's digest so only semantic validation fails.
            raw = (directory / "decision.json").read_bytes()
            manifest["artifacts"] = [
                item for item in manifest["artifacts"] if item["name"] != "decision"
            ] + [{
                "name": "decision", "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }]
            path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(EvidenceError, "GO decision"):
                verify_bundle(directory)


if __name__ == "__main__":
    unittest.main()
