import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from project_coordination import DEPENDENCIES, PARTS, _read_regular_json, validate_snapshot

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
SHA = "a" * 40


def make_snapshot():
    parts = []
    for part_id, title in PARTS.items():
        parts.append({
            "part_id": part_id,
            "title": title,
            "owner": "team",
            "status": "in_progress",
            "updated_at": (NOW - timedelta(minutes=5)).isoformat(),
            "summary": "Implementation underway; no production readiness claimed.",
            "blockers": [],
            "dependencies": list(DEPENDENCIES[part_id]),
            "pull_requests": [{
                "url": f"https://github.com/rf983radio/Broadcast-Engine/pull/{int(part_id[-1]) + 400}",
                "head_sha": SHA,
                "state": "open",
                "ci": "pending",
            }],
            "acceptance": {"status": "pending", "evidence": []},
        })
    return {
        "schema_version": 2,
        "generated_at": (NOW - timedelta(minutes=2)).isoformat(),
        "project": {
            "name": "RF983 RADIO",
            "timezone": "Asia/Kolkata",
            "launch_target": "2026-12-26-night",
        },
        "parts": parts,
    }


class ProjectCoordinationTests(unittest.TestCase):
    def test_part_ownership_matches_current_rf983_eight_part_split(self):
        self.assertEqual(PARTS, {
            "part-1": "Cloudflare & Infrastructure",
            "part-2": "Website & Listener Experience",
            "part-3": "Music Library & Playlist Engine",
            "part-4": "Broadcast Engine & Continuous Audio Playout",
            "part-5": "Malayalam Newsroom & Content Governance",
            "part-6": "Station Scheduling & Broadcast Automation",
            "part-7": "Security & State Hardening",
            "part-8": "Integration, Operational Release Gates & Launch",
        })

    def test_dependency_map_matches_current_workstream_contract(self):
        self.assertEqual(DEPENDENCIES, {
            "part-1": (),
            "part-2": ("part-1", "part-4"),
            "part-3": ("part-1", "part-5"),
            "part-4": ("part-1", "part-3", "part-5", "part-6"),
            "part-5": ("part-1",),
            "part-6": ("part-3", "part-5"),
            "part-7": ("part-1", "part-2", "part-3", "part-4", "part-5", "part-6"),
            "part-8": ("part-1", "part-2", "part-3", "part-4", "part-5", "part-6", "part-7"),
        })

    def test_current_dependency_map_is_acyclic(self):
        visiting = set()
        visited = set()

        def visit(part_id):
            if part_id in visiting:
                self.fail("approved Part 1–8 dependency map contains a cycle")
            if part_id in visited:
                return
            visiting.add(part_id)
            for dependency in DEPENDENCIES[part_id]:
                visit(dependency)
            visiting.remove(part_id)
            visited.add(part_id)

        for part_id in PARTS:
            visit(part_id)
        self.assertEqual(visited, set(PARTS))

    def test_legacy_schema_version_is_rejected(self):
        snapshot = make_snapshot()
        snapshot["schema_version"] = 1
        with self.assertRaisesRegex(ValueError, "schema_version"):
            validate_snapshot(snapshot, now=NOW)

    def test_eight_in_progress_parts_produce_work_in_progress_not_launch_go(self):
        result = validate_snapshot(make_snapshot(), now=NOW)
        self.assertEqual(result["coordination_state"], "WORK_IN_PROGRESS")
        self.assertEqual(result["launch_decision"], "NOT_AUTHORIZED")
        self.assertEqual(len(result["parts"]), 8)

    def test_all_ready_requires_evidence_and_successful_ci(self):
        snapshot = make_snapshot()
        for part in snapshot["parts"]:
            part["status"] = "ready"
            part["acceptance"] = {"status": "passed", "evidence": ["private-evidence:verified"]}
            part["pull_requests"][0]["ci"] = "success"
        result = validate_snapshot(snapshot, now=NOW)
        self.assertEqual(result["coordination_state"], "ALL_PARTS_REPORTED_READY")
        self.assertEqual(result["launch_decision"], "NOT_AUTHORIZED")


    def test_ready_claim_with_unready_dependency_is_rejected(self):
        snapshot = make_snapshot()
        for part in snapshot["parts"]:
            part["status"] = "ready"
            part["acceptance"] = {"status": "passed", "evidence": ["verified"]}
            part["pull_requests"][0]["ci"] = "success"
        snapshot["parts"][1]["status"] = "in_progress"
        snapshot["parts"][1]["acceptance"] = {"status": "pending", "evidence": []}
        with self.assertRaisesRegex(ValueError, "claims ready"):
            validate_snapshot(snapshot, now=NOW)

    def test_unapproved_dependency_map_is_rejected(self):
        snapshot = make_snapshot()
        snapshot["parts"][3]["dependencies"] = ["part-2"]
        with self.assertRaisesRegex(ValueError, "approved project dependency map"):
            validate_snapshot(snapshot, now=NOW)

    def test_unhashable_status_is_rejected_cleanly(self):
        snapshot = make_snapshot()
        snapshot["parts"][0]["status"] = []
        with self.assertRaisesRegex(ValueError, "status is invalid"):
            validate_snapshot(snapshot, now=NOW)

    def test_ready_claim_without_evidence_is_rejected(self):
        snapshot = make_snapshot()
        part = snapshot["parts"][0]
        part["status"] = "ready"
        part["acceptance"] = {"status": "passed", "evidence": []}
        part["pull_requests"][0]["ci"] = "success"
        with self.assertRaisesRegex(ValueError, "claims ready"):
            validate_snapshot(snapshot, now=NOW)

    def test_ready_claim_with_failed_ci_is_rejected(self):
        snapshot = make_snapshot()
        part = snapshot["parts"][0]
        part["status"] = "ready"
        part["acceptance"] = {"status": "passed", "evidence": ["test-report-1"]}
        part["pull_requests"][0]["ci"] = "failure"
        with self.assertRaisesRegex(ValueError, "claims ready"):
            validate_snapshot(snapshot, now=NOW)

    def test_missing_part_is_rejected(self):
        snapshot = make_snapshot()
        snapshot["parts"].pop()
        with self.assertRaisesRegex(ValueError, "exactly eight"):
            validate_snapshot(snapshot, now=NOW)

    def test_duplicate_part_is_rejected(self):
        snapshot = make_snapshot()
        snapshot["parts"][7]["part_id"] = "part-1"
        with self.assertRaisesRegex(ValueError, "exactly once"):
            validate_snapshot(snapshot, now=NOW)

    def test_wrong_part_title_is_rejected(self):
        snapshot = make_snapshot()
        snapshot["parts"][0]["title"] = "Different project"
        with self.assertRaisesRegex(ValueError, "title"):
            validate_snapshot(snapshot, now=NOW)

    def test_unknown_fields_are_rejected(self):
        snapshot = make_snapshot()
        snapshot["unexpected"] = True
        with self.assertRaisesRegex(ValueError, "fields are invalid"):
            validate_snapshot(snapshot, now=NOW)

    def test_bool_is_not_accepted_as_schema_integer(self):
        snapshot = make_snapshot()
        snapshot["schema_version"] = True
        with self.assertRaisesRegex(ValueError, "unsupported"):
            validate_snapshot(snapshot, now=NOW)

    def test_stale_snapshot_is_rejected(self):
        snapshot = make_snapshot()
        snapshot["generated_at"] = (NOW - timedelta(hours=25)).isoformat()
        with self.assertRaisesRegex(ValueError, "stale"):
            validate_snapshot(snapshot, now=NOW)

    def test_future_snapshot_is_rejected(self):
        snapshot = make_snapshot()
        snapshot["generated_at"] = (NOW + timedelta(minutes=2)).isoformat()
        with self.assertRaisesRegex(ValueError, "future"):
            validate_snapshot(snapshot, now=NOW)

    def test_naive_timestamp_is_rejected(self):
        snapshot = make_snapshot()
        snapshot["generated_at"] = "2026-12-23T11:58:00"
        with self.assertRaisesRegex(ValueError, "timezone"):
            validate_snapshot(snapshot, now=NOW)

    def test_part_update_cannot_postdate_snapshot(self):
        snapshot = make_snapshot()
        snapshot["parts"][0]["updated_at"] = (NOW + timedelta(minutes=1)).isoformat()
        with self.assertRaisesRegex(ValueError, "postdates"):
            validate_snapshot(snapshot, now=NOW)

    def test_malformed_pull_request_url_is_rejected(self):
        snapshot = make_snapshot()
        snapshot["parts"][0]["pull_requests"][0]["url"] = "https://example.com/pull/1"
        with self.assertRaisesRegex(ValueError, "URL is invalid"):
            validate_snapshot(snapshot, now=NOW)

    def test_short_git_sha_is_rejected(self):
        snapshot = make_snapshot()
        snapshot["parts"][0]["pull_requests"][0]["head_sha"] = "abc123"
        with self.assertRaisesRegex(ValueError, "full lowercase Git SHA"):
            validate_snapshot(snapshot, now=NOW)

    def test_duplicate_json_keys_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "duplicate.json"
            path.write_text('{"schema_version":1,"schema_version":1}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
                _read_regular_json(path)

    def test_relative_input_path_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "absolute"):
            _read_regular_json(Path("relative.json"))

    def test_input_symlink_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "target.json"
            target.write_text("{}", encoding="utf-8")
            link = root / "link.json"
            link.symlink_to(target)
            with self.assertRaises(OSError):
                _read_regular_json(link)

    def test_parent_directory_symlink_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            real = root / "real"
            real.mkdir()
            (real / "input.json").write_text("{}", encoding="utf-8")
            link = root / "linked"
            link.symlink_to(real, target_is_directory=True)
            with self.assertRaises(OSError):
                _read_regular_json(link / "input.json")

    def test_non_normalized_input_path_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "normalized"):
            _read_regular_json(Path("/tmp/../tmp/input.json"))

    def test_input_mutation_during_read_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "input.json"
            path.write_text('{"schema_version":1}', encoding="utf-8")
            original_read = os.read
            calls = 0

            def append_during_read(fd, size):
                nonlocal calls
                chunk = original_read(fd, size)
                calls += 1
                if calls == 1:
                    with path.open("a", encoding="utf-8") as stream:
                        stream.write(" ")
                return chunk

            with patch("project_coordination.os.read", side_effect=append_during_read):
                with self.assertRaisesRegex(ValueError, "changed while"):
                    _read_regular_json(path)
    def test_directory_input_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, "regular file"):
                _read_regular_json(Path(temp))

    def test_part_status_must_be_known(self):
        snapshot = make_snapshot()
        snapshot["parts"][0]["status"] = "almost_ready"
        with self.assertRaisesRegex(ValueError, "status is invalid"):
            validate_snapshot(snapshot, now=NOW)

    def test_blocked_parts_can_never_be_reported_ready(self):
        snapshot = make_snapshot()
        part = snapshot["parts"][0]
        part["status"] = "ready"
        part["blockers"] = ["DNS not configured"]
        part["acceptance"] = {"status": "passed", "evidence": ["report"]}
        part["pull_requests"][0]["ci"] = "success"
        with self.assertRaisesRegex(ValueError, "claims ready"):
            validate_snapshot(snapshot, now=NOW)


if __name__ == "__main__":
    unittest.main()
