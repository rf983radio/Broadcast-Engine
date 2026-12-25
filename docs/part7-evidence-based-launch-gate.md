# Part 7 evidence-based launch gate

## Purpose

The launch gate produces a deterministic GO / NO-GO completeness report from
an operator-prepared evidence manifest. It prevents missing or stale evidence
from being silently treated as a pass.

Run:

```bash
python ops/part7_launch_gate.py --manifest /secure/launch/evidence-manifest.json --evidence-root /secure/launch/evidence
```

Exit code is 0 only when all required evidence passes structural, freshness,
path-containment and SHA-256 checks. Exit code 2 means NO-GO.

## Required evidence

| Check ID | Maximum age at evaluation |
|---|---:|
| ci | 24 hours |
| part5_approval | 30 minutes |
| part7_preflight | 30 minutes |
| editorial_signoff | 2 hours |
| audio_signoff | 2 hours |
| scheduler_rehearsal | 30 minutes |
| independent_stream_probe | 15 minutes |
| backup_restore | 24 hours |
| monitoring_alert_test | 15 minutes |

Every record must contain: `check_id`, `status` (exactly `PASS`),
timezone-aware `observed_at`, `evidence_file` relative to evidence root,
lowercase SHA-256 digest, `verified_by`, and `verifier_role`.

Editorial and audio reviewers must be different people. The stream probe must
identify the verifier role exactly as `independent_listener`.

## Security and interpretation

- Evidence paths are resolved and must remain inside the configured evidence
  root; missing files and digest mismatches block the gate.
- Future timestamps, stale evidence, duplicate IDs, failed checks and missing
  checks block the gate.
- Store evidence and manifests in a private operator-controlled directory.
  Do not commit real credentials, personal data or private broadcast records.
- The tool verifies supplied files and metadata; it does not authenticate
  people, execute CI, query Part 5, test the scheduler, probe Icecast, or verify
  a backup itself.
- A GO means only that the required evidence bundle is structurally complete,
  fresh and internally consistent. A human launch authority must inspect the
  original evidence and make the actual launch decision.
- This tool never approves stories, schedules bulletins, publishes audio or
  grants broadcast authorization.

A missing production integration cannot be papered over with a synthetic PASS.
Use NO-GO until actual production evidence exists.
