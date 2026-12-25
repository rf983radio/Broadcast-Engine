# Part 7 — Launch-night rehearsal and failure-recovery acceptance

**Target:** 26 December 2026 night acceptance  
**Scope:** synthetic, isolated rehearsal of the Part 7 release audit against the real Part 2 automation schema and Part 5 governance schema.

## What this rehearsal proves

The test suite builds a temporary SQLite database using the existing `AutomationStore` and `ContentGovernanceStore` schema initializers, inserts clearly synthetic records, and exercises the read-only `ops/newsroom_release_report.py` report path.

Scenarios covered:
- A future, fully bound approval is classified as scheduled.
- A due bulletin remains pending until a playout completion record exists.
- Missing Part 5 approval blocks the release.
- Operational media differing from the approved asset blocks the release.
- A non-600-second bulletin is invalid.
- Terminal playout failure blocks the release.
- A local playout completion is reported distinctly and is not treated as public-listener proof.
- An expired, unconfirmed slot is blocked.
- Editor/audio-reviewer identity collision blocks the release.
- Expired source permission blocks the release.

## Run

From the repository root:

```bash
python -m unittest ops.tests.test_newsroom_launch_rehearsal -v
```

The repository CI also discovers the test through `python -m unittest discover -s ops/tests -v`.

## Safety boundaries

- All story, source, timestamps, and approval data in this suite are synthetic fixtures.
- The rehearsal does not fetch or generate news, synthesize speech, create audio, approve content, modify a production schedule, retry playout, publish, or authorize a broadcast.
- The tests use a temporary local database and clean it up after execution.
- A clear release-audit report is not launch approval. Production source permissions, actual reviewed Malayalam script/audio, host configuration, public stream decode, monitoring, backup/restore, and operator sign-off remain separate acceptance requirements.

## Launch-night decision

A failed rehearsal is **NO-GO** for the affected news workflow. Keep the newsroom bulletin disabled and continue only with independently cleared music/continuity. Do not bypass Part 5 or manually mark a bulletin approved to make the report pass.

### Private report output

When using `ops/newsroom_release_report.py --output`, the destination's parent directory must already exist, be owned by the operator, and have private permissions (no group/other access). The report is written atomically through a no-follow file operation; a symlinked parent directory is rejected. Create and secure the evidence directory before running the report.
