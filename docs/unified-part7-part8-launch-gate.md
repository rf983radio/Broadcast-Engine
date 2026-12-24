# Unified Part 7 + Part 8 launch release gate

## Purpose

This is the final cross-part evidence-consistency gate. It consumes:
1. The schema-version-2 JSON report produced by `ops/launch_acceptance.py`.
2. The private Part 7 evidence manifest and its referenced evidence files.

It returns GO only when both layers pass. It does not execute live probes or
replace either upstream workflow.

## Run

```sh
python ops/unified_launch_release_gate.py \
  --launch-report /var/lib/rf983/acceptance/launch-report.json \
  --part7-manifest /var/lib/rf983/acceptance/part7-evidence.json \
  --evidence-root /var/lib/rf983/acceptance/evidence
```

Exit 0 means the supplied Part 7 and Part 8 evidence is complete and consistent.
Exit 2 means NO-GO.

## Integration contract

Part 8 must contain all five top-level gates: deployed website, public website,
public live API, public schedule/Malayalam-news feeds, and full operational
acceptance. Its operational section must contain all ten required host, rights,
backup, recovery, audit, incident, watchdog and public-stream checks, plus the
ten named non-empty evidence artifacts with SHA-256 values.

Part 7 must contain exactly the nine required evidence classes: CI, Part 5
approval, Part 7 preflight, editorial sign-off, audio sign-off, scheduler
rehearsal, independent listener stream probe, backup/restore and monitoring
alert test. The Part 7 verifier checks each referenced evidence file's digest,
path containment and freshness.

The Part 8 report and its component sections must be no older than 30 minutes
at final evaluation. Skipped, malformed, incomplete, contradictory or stale
sections are rejected.

## Security and limitations

- Keep both manifests, reports and evidence files in a private operator-only
  directory with restrictive permissions.
- Do not commit tokens, private URLs, listener data, source documents or
  personal data to Git.
- This final gate does not authenticate people, execute live probes, rehash
  Part 8 artifacts from their original files, or establish that evidence claims
  are truthful.
- A GO is not editorial approval, broadcast authorization or deployment
  permission. The release owner must inspect the original evidence and record
  an explicit human decision.
- A missing production endpoint, backup drill, public decoded-audio test or
  monitoring proof must remain NO-GO; synthetic fixtures are test-only.
