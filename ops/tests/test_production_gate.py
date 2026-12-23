import json
import os
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from production_gate import _load, _write_private_report, evaluate_evidence


class ProductionGateTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
        stamp = self.now.isoformat()
        self.evidence = {
            "host": {"ok": True, "generated_at": stamp, "checks": [
                {"name": "public_stream", "ok": True, "detail": "https://secret.example/live"},
            ]},
            "monitor": {"ok": True, "status": "healthy", "checked_at": stamp, "checks": [
                {"name": "runtime_heartbeat", "ok": True},
                {"name": "control_api", "ok": True},
                {"name": "public_stream", "ok": True},
            ]},
            "soak": {"generated_at": stamp, "ok": True, "duration_seconds": 360, "bytes_received": 100000,
                     "http_status": 200, "content_type": "audio/mpeg", "connections": 1,
                     "read_operations": 25, "audio_decoded": False},
            "listeners": {"generated_at": stamp, "ok": True, "attempted_listeners": 5, "successful_listeners": 5,
                          "content_types": ["audio/mpeg"]},
            "media": {"generated_at": stamp, "total": 12, "passed": 12, "failed": 0},
            "rights": {"schema_version": 1, "generated_at": stamp, "territory": "IN", "ok": True,
                       "summary": {"enabled_assets": 12, "assets_with_rights_records": 12, "errors": 0, "warnings": 0},
                       "checked_assets": [{"kind": "track", "id": str(i), "path": f"media/{i}.mp3"} for i in range(12)], "findings": []},
            "audio": {"ok": True, "checked_at": stamp, "audio_decoded": True,
                      "duration_requested_seconds": 30, "duration_decoded_seconds": 30,
                      "silence_checked": True, "silence_seconds": 0,
                      "max_silence_seconds": 0, "silence_intervals": 0,
                      "silence_limit_seconds": 3},
            "content_governance": {"ok": True, "checked_at": stamp, "territory": "IN",
                                   "checked": 12, "failures": [],
                                   "checked_assets": [{"asset_id": str(i), "kind": "music", "path": f"media/{i}.mp3", "reason_codes": []} for i in range(12)]},
            "part5": {"ok": True, "part5_ready": True, "broadcast_authorized": False,
                      "checked_at": stamp, "territory": "IN",
                      "decision": "PART5_CHECKS_PASSED_REQUIRES_WHOLE_PROJECT_APPROVAL",
                      "checks": {
                          name: {"ok": True} for name in (
                              "runtime_media_rights_gate", "runtime_content_governance_gate",
                              "runtime_media_probe_gate", "runtime_registry_path", "runtime_media_root",
                              "runtime_territory", "station_media_rights_audit",
                              "part5_catalogue_preflight", "content_evidence_provenance",
                              "rights_news_expiry_watch",
                          )
                      }},
        }

    def evaluate(self, **kwargs):
        return evaluate_evidence(self.evidence, now=self.now, **kwargs)

    def test_all_fresh_evidence_passes(self):
        result = self.evaluate()
        self.assertEqual(result["decision"], "GO")
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["checks"]), 9)
        self.assertEqual(result["checks"][6]["name"], "public_audio_decode")
        self.assertEqual(result["checks"][8]["name"], "part5_content_evidence_clearance")

    def test_part5_provenance_must_be_fresh_and_never_authorize_broadcast(self):
        self.evidence["part5"]["checked_at"] = "2026-12-18T12:00:00+00:00"
        self.assertFalse(self.evaluate()["checks"][8]["ok"])
        self.evidence["part5"]["checked_at"] = self.now.isoformat()
        self.evidence["part5"]["broadcast_authorized"] = True
        self.assertFalse(self.evaluate()["checks"][8]["ok"])
        self.evidence["part5"]["broadcast_authorized"] = False
        self.evidence["part5"]["checks"]["content_evidence_provenance"]["ok"] = False
        self.assertFalse(self.evaluate()["checks"][8]["ok"])

    def test_part5_provenance_requires_exact_complete_checks_and_territory(self):
        self.evidence["part5"]["checks"].pop("content_evidence_provenance")
        self.assertFalse(self.evaluate()["checks"][8]["ok"])
        self.evidence["part5"]["checks"]["content_evidence_provenance"] = {"ok": True}
        self.evidence["part5"]["territory"] = "US"
        self.assertFalse(self.evaluate()["checks"][8]["ok"])

    def test_part5_rejects_extra_or_malformed_nested_checks(self):
        checks = self.evidence["part5"]["checks"]
        checks["unrecognized_check"] = {"ok": True}
        self.assertFalse(self.evaluate()["checks"][8]["ok"])
        del checks["unrecognized_check"]

        checks["content_evidence_provenance"] = {"ok": "true"}
        self.assertFalse(self.evaluate()["checks"][8]["ok"])

    def test_part5_requires_explicit_ready_non_authorizing_decision(self):
        part5 = self.evidence["part5"]
        original = dict(part5)
        for field, invalid in (
            ("ok", False),
            ("part5_ready", False),
            ("broadcast_authorized", True),
            ("decision", "GO"),
        ):
            with self.subTest(field=field):
                self.evidence["part5"] = {**original, field: invalid}
                self.assertFalse(self.evaluate()["checks"][8]["ok"])
        self.evidence["part5"] = original

    def test_missing_public_listener_evidence_fails_closed(self):
        self.evidence["host"]["checks"][0]["ok"] = False
        result = self.evaluate()
        self.assertEqual(result["decision"], "NO_GO")
        self.assertFalse(result["checks"][0]["ok"])

    def test_degraded_monitor_fails(self):
        self.evidence["monitor"]["checks"][1]["ok"] = False
        result = self.evaluate()
        self.assertFalse(result["checks"][1]["ok"])

    def test_stale_or_timezone_naive_host_evidence_fails(self):
        self.evidence["host"]["generated_at"] = "2026-12-18T12:00:00+00:00"
        self.assertFalse(self.evaluate()["checks"][0]["ok"])
        self.evidence["host"]["generated_at"] = "2026-12-20T12:00:00"
        self.assertFalse(self.evaluate()["checks"][0]["ok"])

    def test_stale_soak_listener_and_media_reports_fail(self):
        for key in ("soak", "listeners", "media"):
            self.evidence[key]["generated_at"] = "2026-12-18T12:00:00+00:00"
            result = self.evaluate()
            index = {"soak": 2, "listeners": 3, "media": 4}[key]
            self.assertFalse(result["checks"][index]["ok"])
            self.evidence[key]["generated_at"] = self.now.isoformat()

    def test_short_soak_and_partial_listener_sample_fail(self):
        self.evidence["soak"]["duration_seconds"] = 30
        self.evidence["listeners"]["successful_listeners"] = 4
        result = self.evaluate()
        self.assertFalse(result["checks"][2]["ok"])
        self.assertFalse(result["checks"][3]["ok"])

    def test_soak_requires_audio_content_type_and_successful_http_status(self):
        for content_type in ("text/html", "application/json", "application/octet-stream", "audio/", "", None):
            with self.subTest(content_type=content_type):
                self.evidence["soak"]["content_type"] = content_type
                self.assertFalse(self.evaluate()["checks"][2]["ok"])
        self.evidence["soak"]["content_type"] = "audio/mpeg"
        for status in (0, 199, 300, 404, True):
            with self.subTest(status=status):
                self.evidence["soak"]["http_status"] = status
                self.assertFalse(self.evaluate()["checks"][2]["ok"])

    def test_soak_requires_exactly_one_connection_and_positive_reads(self):
        for connections in (0, 2, True):
            with self.subTest(connections=connections):
                self.evidence["soak"]["connections"] = connections
                self.assertFalse(self.evaluate()["checks"][2]["ok"])
        self.evidence["soak"]["connections"] = 1
        self.evidence["soak"]["read_operations"] = 0
        self.assertFalse(self.evaluate()["checks"][2]["ok"])

    def test_soak_media_type_must_be_normalized(self):
        for content_type in (
            "Audio/MPEG", " audio/mpeg", "audio/mpeg ",
            "audio/", "audio /mpeg", "/mpeg", "audio/mpeg junk",
        ):
            with self.subTest(content_type=content_type):
                self.evidence["soak"]["content_type"] = content_type
                self.assertFalse(self.evaluate()["checks"][2]["ok"])

    def test_soak_rejects_malformed_or_parameterized_audio_media_types(self):
        for content_type in (
            "audio/../mpeg", "audio//mpeg", "audio/mpeg/extra",
            "audio/mpeg; charset=utf-8", "audio/☃",
            "application/ogg; charset=utf-8",
        ):
            with self.subTest(content_type=content_type):
                self.evidence["soak"]["content_type"] = content_type
                self.assertFalse(self.evaluate()["checks"][2]["ok"])

    def test_empty_or_corrupt_media_library_fails(self):
        self.evidence["media"] = {"generated_at": self.now.isoformat(), "total": 0, "passed": 0, "failed": 0}
        self.assertFalse(self.evaluate()["checks"][4]["ok"])
        self.evidence["media"] = {"generated_at": self.now.isoformat(), "total": 3, "passed": 2, "failed": 1}
        self.assertFalse(self.evaluate()["checks"][4]["ok"])

    def test_media_counts_must_reconcile_exactly(self):
        # A contradictory report must never pass merely because passed == total.
        self.evidence["media"] = {
            "generated_at": self.now.isoformat(), "total": 12, "passed": 12, "failed": 1,
        }
        self.assertFalse(self.evaluate()["checks"][4]["ok"])

    def test_media_passed_count_cannot_exceed_total(self):
        self.evidence["media"] = {
            "generated_at": self.now.isoformat(), "total": 10, "passed": 11, "failed": 0,
        }
        self.assertFalse(self.evaluate()["checks"][4]["ok"])

    def test_missing_content_governance_evidence_fails_closed(self):
        missing = dict(self.evidence)
        del missing["content_governance"]
        with self.assertRaisesRegex(ValueError, "all nine evidence reports"):
            evaluate_evidence(missing, now=self.now)

    def test_content_governance_requires_fresh_complete_matching_catalogue(self):
        report = self.evidence["content_governance"]
        report["territory"] = "US"
        self.assertFalse(self.evaluate()["checks"][7]["ok"])
        report["territory"] = "IN"
        report["checked_at"] = "2026-12-18T12:00:00+00:00"
        self.assertFalse(self.evaluate()["checks"][7]["ok"])
        report["checked_at"] = self.now.isoformat()
        report["failures"] = [{"asset_id": "unapproved", "reason_codes": ["no_rights"]}]
        self.assertFalse(self.evaluate()["checks"][7]["ok"])
        report["failures"] = []
        report["checked_assets"].pop()
        self.assertFalse(self.evaluate()["checks"][7]["ok"])

    def test_duplicate_rights_asset_identity_cannot_fake_full_coverage(self):
        assets = self.evidence["rights"]["checked_assets"]
        assets[-1] = dict(assets[0])
        result = self.evaluate()
        self.assertFalse(result["checks"][5]["ok"])

    def test_duplicate_rights_media_path_cannot_fake_full_coverage(self):
        assets = self.evidence["rights"]["checked_assets"]
        assets[-1]["path"] = assets[0]["path"]
        result = self.evaluate()
        self.assertFalse(result["checks"][5]["ok"])

    def test_duplicate_governance_asset_identity_cannot_fake_full_coverage(self):
        assets = self.evidence["content_governance"]["checked_assets"]
        assets[-1] = dict(assets[0])
        result = self.evaluate()
        self.assertFalse(result["checks"][7]["ok"])

    def test_rights_and_governance_must_cover_the_same_asset_identities(self):
        self.evidence["content_governance"]["checked_assets"][-1]["asset_id"] = "different-asset"
        result = self.evaluate()
        self.assertFalse(result["checks"][7]["ok"])

    def test_rights_and_governance_must_check_the_same_media_paths(self):
        # Same IDs and kinds are insufficient if the two audits saw different files.
        self.evidence["content_governance"]["checked_assets"][-1]["path"] = "media/replaced.mp3"
        result = self.evaluate()
        self.assertFalse(result["checks"][7]["ok"])

    def test_governance_inventory_rejects_missing_or_unsafe_media_paths(self):
        assets = self.evidence["content_governance"]["checked_assets"]
        for invalid_path in (None, "", "/media/0.mp3", "../media/0.mp3",
                             "media/../secret.mp3", "media//0.mp3", "media\\0.mp3"):
            with self.subTest(path=invalid_path):
                assets[0]["path"] = invalid_path
                self.assertFalse(self.evaluate()["checks"][7]["ok"])
        assets[0]["path"] = "media/0.mp3"

    def test_rights_inventory_rejects_noncanonical_media_paths(self):
        assets = self.evidence["rights"]["checked_assets"]
        for invalid_path in ("/media/0.mp3", "../media/0.mp3",
                             "media/../secret.mp3", "media//0.mp3", "media\\0.mp3"):
            with self.subTest(path=invalid_path):
                assets[0]["path"] = invalid_path
                self.assertFalse(self.evaluate()["checks"][5]["ok"])
        assets[0]["path"] = "media/0.mp3"

    def test_rights_and_governance_normalize_track_music_and_new_news_kinds(self):
        self.evidence["rights"]["checked_assets"] = [
            {"kind": "track" if i < 6 else "new", "id": str(i), "path": f"media/{i}.mp3"}
            for i in range(12)
        ]
        self.evidence["content_governance"]["checked_assets"] = [
            {"kind": "music" if i < 6 else "news", "asset_id": str(i), "path": f"media/{i}.mp3", "reason_codes": []}
            for i in range(12)
        ]
        self.assertTrue(self.evaluate()["ok"])

    def test_missing_rights_evidence_fails_closed(self):
        missing = dict(self.evidence)
        del missing["rights"]
        with self.assertRaises(ValueError):
            evaluate_evidence(missing, now=self.now)

    def test_missing_or_expired_broadcast_rights_blocks_release(self):
        self.evidence["rights"]["ok"] = False
        self.evidence["rights"]["summary"]["errors"] = 1
        result = self.evaluate()
        self.assertEqual(result["decision"], "NO_GO")
        self.assertFalse(result["checks"][5]["ok"])

    def test_wrong_territory_blocks_release(self):
        self.evidence["rights"]["territory"] = "US"
        self.assertFalse(self.evaluate()["checks"][5]["ok"])

    def test_empty_catalogue_or_partial_rights_coverage_blocks_release(self):
        self.evidence["rights"]["summary"]["enabled_assets"] = 0
        self.evidence["rights"]["summary"]["assets_with_rights_records"] = 0
        self.evidence["rights"]["checked_assets"] = []
        self.assertFalse(self.evaluate()["checks"][5]["ok"])
        self.evidence["rights"]["summary"]["enabled_assets"] = 12
        self.evidence["rights"]["summary"]["assets_with_rights_records"] = 11
        self.evidence["rights"]["checked_assets"] = [{"kind": "track", "id": str(i), "path": f"media/{i}.mp3"} for i in range(11)]
        self.assertFalse(self.evaluate()["checks"][5]["ok"])

    def test_stale_rights_evidence_blocks_release(self):
        self.evidence["rights"]["generated_at"] = "2026-12-18T12:00:00+00:00"
        self.assertFalse(self.evaluate()["checks"][5]["ok"])

    def test_rights_schema_and_findings_must_be_valid(self):
        for invalid_schema in (2, True, 1.0, "1", None):
            with self.subTest(schema_version=invalid_schema):
                self.evidence["rights"]["schema_version"] = invalid_schema
                self.assertFalse(self.evaluate()["checks"][5]["ok"])
        self.evidence["rights"]["schema_version"] = 1
        self.evidence["rights"]["findings"] = [{"severity": "error", "code": "forged_clean_summary"}]
        self.assertFalse(self.evaluate()["checks"][5]["ok"])
        self.evidence["rights"]["findings"] = ["malformed finding"]
        self.assertFalse(self.evaluate()["checks"][5]["ok"])

    def test_invalid_required_territory_is_rejected(self):
        with self.assertRaises(ValueError):
            self.evaluate(required_territory="India")

    def test_missing_audio_evidence_fails_closed(self):
        missing = dict(self.evidence)
        del missing["audio"]
        with self.assertRaises(ValueError):
            evaluate_evidence(missing, now=self.now)

    def test_malformed_audio_evidence_fails_explicitly(self):
        malformed = dict(self.evidence)
        malformed["audio"] = []
        with self.assertRaises(ValueError):
            evaluate_evidence(malformed, now=self.now)

    def test_audio_decode_must_be_successful_and_long_enough(self):
        self.evidence["audio"]["audio_decoded"] = False
        self.assertFalse(self.evaluate()["checks"][6]["ok"])
        self.evidence["audio"]["audio_decoded"] = True
        self.evidence["audio"]["duration_decoded_seconds"] = 10
        self.assertFalse(self.evaluate()["checks"][6]["ok"])
        self.evidence["audio"]["duration_decoded_seconds"] = 30
        self.evidence["audio"]["duration_requested_seconds"] = 10
        self.assertFalse(self.evaluate()["checks"][6]["ok"])

    def test_stale_or_invalid_audio_evidence_fails(self):
        self.evidence["audio"]["checked_at"] = "2026-12-18T12:00:00+00:00"
        self.assertFalse(self.evaluate()["checks"][6]["ok"])
        self.evidence["audio"]["checked_at"] = self.now.isoformat()
        self.evidence["audio"]["duration_decoded_seconds"] = float("nan")
        self.assertFalse(self.evaluate()["checks"][6]["ok"])

    def test_decodable_but_silent_stream_fails_release_gate(self):
        self.evidence["audio"]["max_silence_seconds"] = 8
        self.evidence["audio"]["silence_seconds"] = 8
        self.evidence["audio"]["silence_intervals"] = 1
        self.assertFalse(self.evaluate()["checks"][6]["ok"])

    def test_missing_or_false_silence_detection_fails_closed(self):
        self.evidence["audio"].pop("silence_checked")
        self.assertFalse(self.evaluate()["checks"][6]["ok"])
        self.evidence["audio"]["silence_checked"] = False
        self.assertFalse(self.evaluate()["checks"][6]["ok"])

    def test_probe_cannot_claim_a_more_permissive_silence_limit(self):
        self.evidence["audio"]["silence_limit_seconds"] = 5
        self.assertFalse(self.evaluate(max_silence_seconds=3)["checks"][6]["ok"])

    def test_inconsistent_silence_metrics_fail_closed(self):
        self.evidence["audio"]["silence_seconds"] = 1
        self.evidence["audio"]["max_silence_seconds"] = 2
        self.assertFalse(self.evaluate()["checks"][6]["ok"])

    def test_audio_threshold_is_validated(self):
        for value in (0, -1, float("nan"), float("inf"), True, 86401):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.evaluate(min_audio_seconds=value)
        for value in (0, 0.1, -1, float("nan"), float("inf"), True, 121):
            with self.subTest(max_silence=value), self.assertRaises(ValueError):
                self.evaluate(max_silence_seconds=value)

    def test_accepts_24_hour_minimum_decode_threshold(self):
        # The fixture must represent the full requested 24-hour decode, not just the threshold.
        self.evidence["audio"]["duration_requested_seconds"] = 86400
        self.evidence["audio"]["duration_decoded_seconds"] = 86400
        result = self.evaluate(min_audio_seconds=86400)
        self.assertTrue(result["ok"])
        self.assertEqual(result["thresholds"]["minimum_decoded_audio_seconds"], 86400)

    def test_redacted_output_does_not_copy_urls_or_source_reports(self):
        rendered = str(self.evaluate())
        self.assertNotIn("secret.example", rendered)
        self.assertNotIn("https://", rendered)

    def test_thresholds_are_validated(self):
        for value in (0, -1, float("nan"), float("inf"), True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.evaluate(min_soak_seconds=value)
        for value in (0, -1, float("nan"), float("inf"), True):
            with self.subTest(max_age=value), self.assertRaises(ValueError):
                self.evaluate(max_age_hours=value)
        for value in (1, True, 2.5, 101):
            with self.subTest(listeners=value), self.assertRaises(ValueError):
                self.evaluate(min_listeners=value)
        with self.assertRaises(ValueError):
            self.evaluate(max_age_hours=721)
        with self.assertRaises(ValueError):
            self.evaluate(min_soak_seconds=604801)

    def test_future_timestamps_fail_closed(self):
        future = "2026-12-20T12:02:00+00:00"
        self.evidence["media"]["generated_at"] = future
        self.assertFalse(self.evaluate()["checks"][4]["ok"])

    def test_boolean_and_negative_metrics_are_not_accepted_as_counts(self):
        self.evidence["listeners"]["attempted_listeners"] = True
        self.assertFalse(self.evaluate()["checks"][3]["ok"])
        self.evidence["listeners"]["attempted_listeners"] = -2
        self.assertFalse(self.evaluate()["checks"][3]["ok"])
        self.evidence["listeners"]["attempted_listeners"] = 5
        self.evidence["media"]["total"] = True
        self.assertFalse(self.evaluate()["checks"][4]["ok"])

    def test_listener_evidence_requires_audio_media_types(self):
        for invalid in (
            None,
            [],
            ["text/html"],
            ["application/json"],
            ["audio/"],
            ["AUDIO/MPEG"],
            [" audio/mpeg"],
            ["audio/mpeg", "audio/mpeg"],
            ["audio/mpeg", None],
            ["audio/mpeg", {}],
            ["audio/mpeg", []],
            ["audio//mpeg"],
            ["audio/mpeg; charset=utf-8"],
            ["audio/☃"],
        ):
            with self.subTest(content_types=invalid):
                self.evidence["listeners"]["content_types"] = invalid
                self.assertFalse(self.evaluate()["checks"][3]["ok"])

        self.evidence["listeners"]["content_types"] = ["audio/mpeg"]
        self.assertTrue(self.evaluate()["checks"][3]["ok"])
        self.evidence["listeners"]["content_types"] = [
            "audio/mpeg", "application/ogg"
        ]
        self.assertTrue(self.evaluate()["checks"][3]["ok"])

    def test_inconsistent_listener_and_media_counts_fail(self):
        self.evidence["listeners"]["successful_listeners"] = 6
        self.assertFalse(self.evaluate()["checks"][3]["ok"])
        self.evidence["listeners"]["successful_listeners"] = 5
        self.evidence["media"]["total"] = 10
        self.evidence["media"]["passed"] = 12
        self.assertFalse(self.evaluate()["checks"][4]["ok"])

    def test_duplicate_required_host_check_fails_closed(self):
        self.evidence["host"]["checks"].append({"name": "public_stream", "ok": True})
        self.assertFalse(self.evaluate()["checks"][0]["ok"])

    def test_missing_or_malformed_evidence_fails_explicitly(self):
        with self.assertRaises(ValueError):
            evaluate_evidence({}, now=self.now)
        malformed = dict(self.evidence)
        malformed["media"] = []
        with self.assertRaises(ValueError):
            evaluate_evidence(malformed, now=self.now)

    def test_naive_now_is_rejected(self):
        with self.assertRaises(ValueError):
            evaluate_evidence(self.evidence, now=datetime(2026, 12, 20, 12, 0))



    def test_evidence_loader_accepts_bounded_regular_json_file(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "evidence.json"
            path.write_text(json.dumps({"ok": True}), encoding="utf-8")
            self.assertEqual(_load(path), {"ok": True})

    def test_evidence_loader_rejects_relative_path(self):
        with self.assertRaisesRegex(ValueError, "absolute"):
            _load("relative/evidence.json")

    def test_evidence_loader_rejects_final_symlink(self):
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "real.json"
            target.write_text('{"ok": true}', encoding="utf-8")
            link = Path(root) / "evidence.json"
            try:
                link.symlink_to(target)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks are unavailable")
            with self.assertRaisesRegex(PermissionError, "symbolic links"):
                _load(link)

    def test_evidence_loader_rejects_symlinked_parent(self):
        with tempfile.TemporaryDirectory() as root:
            real = Path(root) / "real"
            real.mkdir()
            (real / "evidence.json").write_text('{"ok": true}', encoding="utf-8")
            linked = Path(root) / "linked"
            try:
                linked.symlink_to(real, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("directory symlinks are unavailable")
            with self.assertRaisesRegex(PermissionError, "symbolic links"):
                _load(linked / "evidence.json")

    def test_evidence_loader_rejects_oversized_document(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "evidence.json"
            path.write_bytes(b" " * (2 * 1024 * 1024 + 1))
            with self.assertRaisesRegex(ValueError, "2 MiB"):
                _load(path)

    def test_evidence_loader_rejects_non_regular_file(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(ValueError, "regular file"):
                _load(Path(root))

    def test_evidence_loader_rejects_duplicate_json_keys_at_all_levels(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "evidence.json"
            for document in (
                '{"ok": false, "ok": true}',
                '{"checks": {"public_stream": false, "public_stream": true}}',
                '{"reports": [{"generated_at": "old", "generated_at": "new"}]}',
            ):
                with self.subTest(document=document):
                    path.write_text(document, encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "duplicate JSON object key"):
                        _load(path)

    def test_evidence_loader_rejects_non_object_and_malformed_json(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "evidence.json"
            path.write_text("[]", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "JSON object"):
                _load(path)
            path.write_text("{broken", encoding="utf-8")
            with self.assertRaises(json.JSONDecodeError):
                _load(path)

    def test_load_open_is_race_resistant_if_symlink_appears_after_precheck(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            real = root / "real"
            real.mkdir()
            (real / "evidence.json").write_text("{}", encoding="utf-8")
            link = root / "linked"
            try:
                link.symlink_to(real, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks are unavailable")
            with patch.object(Path, "is_symlink", return_value=False):
                with self.assertRaises(OSError):
                    _load(link / "evidence.json")


    def test_decision_report_is_atomically_written_private(self):
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "decision.json"
            _write_private_report(target, '{"decision": "NO_GO"}')
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"decision": "NO_GO"})
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            self.assertEqual(target.stat().st_nlink, 1)

    def test_decision_report_rejects_relative_and_traversal_paths(self):
        for value in ("relative/report.json", "/tmp/../tmp/report.json"):
            with self.subTest(path=value), self.assertRaises(ValueError):
                _write_private_report(value, "{}")

    def test_decision_report_rejects_symlink_destination_without_following(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            outside = folder / "outside.json"
            outside.write_text('{"untouched": true}', encoding="utf-8")
            link = folder / "decision.json"
            try:
                link.symlink_to(outside)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks are unavailable")
            with self.assertRaisesRegex(PermissionError, "private single-link"):
                _write_private_report(link, '{"decision": "GO"}')
            self.assertTrue(link.is_symlink())
            self.assertEqual(json.loads(outside.read_text(encoding="utf-8")), {"untouched": True})

    def test_decision_report_rejects_symlinked_parent(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            real = folder / "real"
            real.mkdir(mode=0o700)
            link = folder / "linked"
            try:
                link.symlink_to(real, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("directory symlinks are unavailable")
            with self.assertRaises(OSError):
                _write_private_report(link / "decision.json", "{}")

    def test_decision_report_requires_private_owned_parent(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            folder.chmod(0o755)
            try:
                with self.assertRaisesRegex(PermissionError, "directory must be owned"):
                    _write_private_report(folder / "decision.json", "{}")
            finally:
                folder.chmod(0o700)

    def test_decision_report_rejects_hardlinked_existing_target(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            target = folder / "decision.json"
            target.write_text("{}", encoding="utf-8")
            target.chmod(0o600)
            alias = folder / "alias.json"
            os.link(target, alias)
            with self.assertRaisesRegex(PermissionError, "private single-link"):
                _write_private_report(target, '{"decision": "GO"}')
            self.assertEqual(target.read_text(encoding="utf-8"), "{}")


if __name__ == "__main__":
    unittest.main()
