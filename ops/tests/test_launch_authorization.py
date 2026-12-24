import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from launch_authorization import ROLES, validate_authorization
from test_launch_day_gate import launch_report

NOW = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)
ENGINE = "a" * 40
WEBSITE = "b" * 40


def approval_record():
    stamp = (NOW - timedelta(minutes=2)).isoformat()
    generated = (NOW - timedelta(minutes=1)).isoformat()
    return {
        "schema_version": 1,
        "decision": "GO",
        "generated_at": generated,
        "expires_at": (NOW + timedelta(minutes=20)).isoformat(),
        "acceptance_generated_at": (NOW - timedelta(minutes=5)).isoformat(),
        "candidate": {"engine_commit": ENGINE, "website_commit": WEBSITE},
        "approvals": [
            {"role": role, "approver": "Approver " + str(index),
             "decision": "GO", "approved_at": stamp}
            for index, role in enumerate(sorted(ROLES))
        ],
    }


class LaunchAuthorizationTests(unittest.TestCase):
    def test_complete_machine_and_five_role_approval_pass(self):
        result = validate_authorization(
            launch_report(), approval_record(),
            expected_engine_commit=ENGINE, expected_website_commit=WEBSITE, now=NOW,
        )
        self.assertEqual(result["decision"], "GO")
        self.assertEqual(result["distinct_approver_count"], 5)

    def test_machine_no_go_blocks_human_approval(self):
        with self.assertRaisesRegex(ValueError, "machine acceptance is NO_GO"):
            validate_authorization(
                launch_report(operational=False), approval_record(),
                expected_engine_commit=ENGINE, expected_website_commit=WEBSITE, now=NOW,
            )

    def test_every_role_is_mandatory(self):
        record = approval_record()
        record["approvals"].pop()
        with self.assertRaisesRegex(ValueError, "five required"):
            validate_authorization(
                launch_report(), record, expected_engine_commit=ENGINE,
                expected_website_commit=WEBSITE, now=NOW,
            )

    def test_duplicate_role_fails(self):
        record = approval_record()
        record["approvals"][-1]["role"] = record["approvals"][0]["role"]
        with self.assertRaisesRegex(ValueError, "duplicated"):
            validate_authorization(
                launch_report(), record, expected_engine_commit=ENGINE,
                expected_website_commit=WEBSITE, now=NOW,
            )

    def test_non_string_role_is_rejected_without_type_error(self):
        record = approval_record()
        record["approvals"][0]["role"] = []
        with self.assertRaisesRegex(ValueError, "roles are missing"):
            validate_authorization(
                launch_report(), record, expected_engine_commit=ENGINE,
                expected_website_commit=WEBSITE, now=NOW,
            )

    def test_same_person_cannot_fill_multiple_roles(self):
        record = approval_record()
        record["approvals"][1]["approver"] = record["approvals"][0]["approver"]
        with self.assertRaisesRegex(ValueError, "distinct approver"):
            validate_authorization(
                launch_report(), record, expected_engine_commit=ENGINE,
                expected_website_commit=WEBSITE, now=NOW,
            )

    def test_non_go_role_blocks_release(self):
        record = approval_record()
        record["approvals"][0]["decision"] = "NO_GO"
        with self.assertRaisesRegex(ValueError, "explicitly approve"):
            validate_authorization(
                launch_report(), record, expected_engine_commit=ENGINE,
                expected_website_commit=WEBSITE, now=NOW,
            )

    def test_wrong_commit_is_rejected(self):
        record = approval_record()
        record["candidate"]["engine_commit"] = "c" * 40
        with self.assertRaisesRegex(ValueError, "exact expected"):
            validate_authorization(
                launch_report(), record, expected_engine_commit=ENGINE,
                expected_website_commit=WEBSITE, now=NOW,
            )

    def test_approval_must_reference_exact_acceptance_timestamp(self):
        record = approval_record()
        record["acceptance_generated_at"] = (NOW - timedelta(minutes=4)).isoformat()
        with self.assertRaisesRegex(ValueError, "different acceptance"):
            validate_authorization(
                launch_report(), record, expected_engine_commit=ENGINE,
                expected_website_commit=WEBSITE, now=NOW,
            )

    def test_expired_or_excessively_long_approval_fails(self):
        for expiry in ((NOW - timedelta(seconds=1)).isoformat(),
                       (NOW + timedelta(hours=3)).isoformat()):
            record = approval_record()
            record["expires_at"] = expiry
            with self.subTest(expiry=expiry), self.assertRaisesRegex(ValueError, "expired or has an excessive"):
                validate_authorization(
                    launch_report(), record, expected_engine_commit=ENGINE,
                    expected_website_commit=WEBSITE, now=NOW,
                )

    def test_stale_approval_fails(self):
        acceptance_time = NOW - timedelta(minutes=40)
        report = launch_report(generated=acceptance_time)
        for section_name in (
            "website_deployment", "public_website_live", "public_live_api",
            "public_content_feeds", "operational_acceptance",
        ):
            report[section_name]["checked_at"] = acceptance_time.isoformat()
        record = approval_record()
        record["generated_at"] = (NOW - timedelta(minutes=31)).isoformat()
        record["expires_at"] = (NOW + timedelta(minutes=10)).isoformat()
        record["acceptance_generated_at"] = acceptance_time.isoformat()
        for item in record["approvals"]:
            item["approved_at"] = (NOW - timedelta(minutes=31)).isoformat()
        with self.assertRaisesRegex(ValueError, "stale"):
            validate_authorization(
                report, record, expected_engine_commit=ENGINE,
                expected_website_commit=WEBSITE, now=NOW,
            )

    def test_approval_must_be_after_machine_evidence(self):
        record = approval_record()
        record["approvals"][0]["approved_at"] = (NOW - timedelta(minutes=6)).isoformat()
        with self.assertRaisesRegex(ValueError, "predates the machine acceptance"):
            validate_authorization(
                launch_report(), record, expected_engine_commit=ENGINE,
                expected_website_commit=WEBSITE, now=NOW,
            )

    def test_naive_timestamps_fail(self):
        record = approval_record()
        record["approvals"][0]["approved_at"] = "2026-12-26T17:58:00"
        with self.assertRaisesRegex(ValueError, "timezone"):
            validate_authorization(
                launch_report(), record, expected_engine_commit=ENGINE,
                expected_website_commit=WEBSITE, now=NOW,
            )

    def test_unknown_fields_are_rejected(self):
        record = approval_record()
        record["unexpected"] = "ignored?"
        with self.assertRaisesRegex(ValueError, "unexpected"):
            validate_authorization(
                launch_report(), record, expected_engine_commit=ENGINE,
                expected_website_commit=WEBSITE, now=NOW,
            )

    def test_malformed_expected_commit_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "full lowercase"):
            validate_authorization(
                launch_report(), approval_record(), expected_engine_commit="main",
                expected_website_commit=WEBSITE, now=NOW,
            )


if __name__ == "__main__":
    unittest.main()
