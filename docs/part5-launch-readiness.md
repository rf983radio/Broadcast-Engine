# Part 5 — Launch Readiness Gate

`ops/part5_launch_readiness.py` combines the Part 5 checks into one
read-only operator report. It is intended for the final launch rehearsal and
again immediately before the 26 December 2026 release assessment.

## Runtime configuration required

The process environment used by the actual Part 4 playout service must include:

- `RF983_REQUIRE_MEDIA_RIGHTS=1`
- `RF983_REQUIRE_CONTENT_GOVERNANCE=1`
- `RF983_REQUIRE_MEDIA_PROBE=1`
- `RF983_MEDIA_RIGHTS_REGISTRY=/absolute/path/to/media-rights.json`
- `RF983_MEDIA_ROOT=/absolute/path/to/media`
- `RF983_MEDIA_RIGHTS_TERRITORY=IN` (or the approved target territory)

The report verifies that all three runtime gates are enabled and that the
registry, media-root and territory arguments match the environment expected
by the playout process. It also runs the station-wide media-rights audit,
Part 5 content-governance catalogue preflight, rights/news expiry watch, and
local evidence provenance preflight. The evidence preflight verifies every
recorded rights/news evidence file against its SHA-256 digest and requires a
human-reviewed, hash-bound permission document for every enabled news source.
See [Part 5 evidence provenance](part5-evidence-provenance.md). A missing or failing check blocks the Part 5 result.

## Run on the RF983-controlled host

```sh
python3 ops/part5_launch_readiness.py \
  --database /var/lib/rf983/automation.sqlite3 \
  --media-root /var/lib/rf983/media \
  --rights-registry /etc/rf983/media-rights.json \
  --evidence-root /var/lib/rf983/content-evidence \\
  --source-permissions-manifest source-permissions.json \\
  --territory IN \
  --within-days 14
```

Exit code 0 means the Part 5 checks passed at the instant of the audit.
Exit code 1 means a required runtime switch, path/territory match, rights
audit, content preflight, evidence provenance, or expiry check failed. Upcoming expiry warnings
are shown in the report; already-expired approvals block it. Save the JSON
output in the private RF983 operations evidence directory.

## Safety boundaries

- This command does not start, stop, or restart the playout service.
- It does not connect to Icecast or publish any stream.
- It does not modify rights, editorial approvals, schedules, or media.
- It does not certify that a rights agreement or source permission is legally
  valid; an authorised human must inspect the underlying evidence.
- It does not replace Malayalam editorial/audio review.
- `part5_ready=true` is not permission to broadcast. The report always sets
  `broadcast_authorized=false`. Whole-project Parts 1–6 approval, target-host
  validation, stream publication checks and independent listener decoding
  remain separate mandatory launch gates.

Run it after the content library is finalised, after any schedule/media change,
and immediately before the launch decision. A passing report is a timestamped
snapshot, not a permanent approval.
