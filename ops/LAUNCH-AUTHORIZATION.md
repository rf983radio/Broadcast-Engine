# RF983 RADIO — final human launch authorization hold point

## Purpose

Run this only after `launch_acceptance.py` has produced a fresh GO report and
`launch_day_gate.py` has validated its detailed evidence timestamps and
consistency. This final hold point requires five distinct human roles to approve
the exact website and Broadcast Engine commit SHAs. A missing, stale, expired,
mismatched or NO_GO approval is a hard NO-GO.

The verifier is read-only. It does not deploy, configure, start, stop, restart,
or broadcast. A successful result is not a substitute for the release owner's
actual operational decision.

## Required roles

The private approval record must contain exactly one GO approval from each:

- `release_owner`
- `host_operator`
- `broadcast_operator`
- `editorial_rights_approver`
- `independent_verifier`

Each role must name a distinct human approver. All approvals must be timezone-aware
and no older than 30 minutes. The approval record itself expires within 30 minutes.
It must reference the exact generated timestamp of the machine acceptance report
and the exact full lowercase 40-character release commits.

## Private approval record

Create this JSON only in the owner-controlled, access-restricted evidence
directory. Do not commit it, upload it to GitHub, or place names, personal
details, internal paths, endpoints or credentials in public artifacts.

```json
{
  "schema_version": 1,
  "decision": "GO",
  "generated_at": "2026-12-26T23:00:00+05:30",
  "expires_at": "2026-12-26T23:30:00+05:30",
  "acceptance_generated_at": "2026-12-26T22:58:00+05:30",
  "candidate": {
    "engine_commit": "<exact-40-character-engine-commit>",
    "website_commit": "<exact-40-character-website-commit>"
  },
  "approvals": [
    {"role":"release_owner","approver":"<distinct human>","decision":"GO","approved_at":"2026-12-26T22:59:00+05:30"},
    {"role":"host_operator","approver":"<distinct human>","decision":"GO","approved_at":"2026-12-26T22:59:00+05:30"},
    {"role":"broadcast_operator","approver":"<distinct human>","decision":"GO","approved_at":"2026-12-26T22:59:00+05:30"},
    {"role":"editorial_rights_approver","approver":"<distinct human>","decision":"GO","approved_at":"2026-12-26T22:59:00+05:30"},
    {"role":"independent_verifier","approver":"<distinct human>","decision":"GO","approved_at":"2026-12-26T22:59:00+05:30"}
  ]
}
```

The timestamps and commit placeholders above are examples only. Never copy them
as real approvals. Use the actual timestamp and commits from the final verified
candidate. The verifier checks the approval record against the machine report;
it does not create or infer approvals.

## Run the final gate

First create the machine report from the actual acceptance report:

```sh
python3 ops/launch_day_gate.py /ABSOLUTE/PATH/TO/launch-acceptance.json \
  > /ABSOLUTE/PATH/TO/launch-day-gate.json
```

Then run the final authorization gate:

```sh
python3 ops/launch_authorization.py \
  --acceptance-report /ABSOLUTE/PATH/TO/launch-acceptance.json \
  --approval-record /ABSOLUTE/PATH/TO/private-owner-approval.json \
  --engine-commit <EXACT_ENGINE_COMMIT_SHA> \
  --website-commit <EXACT_WEBSITE_COMMIT_SHA>
```

The verifier independently revalidates the machine acceptance report and the
approval record. It rejects a stale or NO_GO machine report, missing/duplicate
roles, repeated approvers, non-GO decisions, naive timestamps, expired approval,
wrong report timestamp, and any commit mismatch. It emits a redacted result.

## Security and limits

- Keep the approval record and source evidence private on RF983-controlled
  storage. Protect it with restrictive filesystem permissions and retain it
  according to the station's audit policy.
- The verifier checks the names and role declarations supplied in the file.
  **It does not cryptographically authenticate identity or prove that an
  approver personally entered the approval.** The release owner must verify
  approvals through the station's real-world process.
- Do not store credentials or secrets in the approval record.
- Re-run machine acceptance and collect fresh approvals after any change to
  website/engine revisions, endpoints, host, stream, schedule, media, rights,
  runtime configuration or evidence.
- A GO from this verifier is a final software hold-point result only. An
  authorized human operator must still execute the separately approved start
  procedure. This command never starts broadcasting.
