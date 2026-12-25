# Unified Part 7 + Part 8 launch release gate

## Purpose

This is the final cross-part evidence-consistency gate. It consumes the
schema-version-2 report from `ops/launch_acceptance.py`, the Part 7 evidence
manifest, the referenced Part 7 evidence files, and a private HMAC-SHA256
seal created by `ops/evidence_bundle_seal.py`.

It returns GO only when the HMAC seal verifies and both release layers pass.
It does not execute live probes or replace either upstream workflow.

## Run

```sh
python ops/unified_launch_release_gate.py \
  --launch-report /var/lib/rf983/acceptance/launch-report.json \
  --part7-manifest /var/lib/rf983/acceptance/part7-evidence.json \
  --evidence-root /var/lib/rf983/acceptance/evidence \
  --seal-root /var/lib/rf983/acceptance \
  --seal-key /etc/rf983/keys/launch-evidence.key \
  --seal-manifest evidence-seal.json
```

The key must be operator-owned, owner-only and stored outside the sealed root.
The seal must include the exact Part 8 report, Part 7 manifest and every file
referenced by the Part 7 manifest. Follow `ops/PRIVATE-LAUNCH-EVIDENCE-SEAL.md`
to include all Part 8 operational artifacts and extended stream evidence in
the same bundle before sealing.

Exit 0 means the supplied Part 7 and Part 8 evidence is complete, fresh and
covered by a valid HMAC seal. Exit 2 means NO-GO.

## Integration contract

Part 8 must contain all five top-level gates: deployed website, public website,
public live API, public schedule/Malayalam-news feeds, and full operational
acceptance. Its operational section must contain all ten required host, rights,
backup, recovery, audit, incident, watchdog and public-stream checks, plus the
ten named non-empty evidence artifacts with SHA-256 values.

Part 7 must contain exactly the nine required evidence classes: CI, Part 5
approval, Part 7 preflight, editorial sign-off, audio sign-off, scheduler
rehearsal, independent listener stream probe, backup/restore and monitoring
alert test. Every referenced evidence file must be inside the private evidence
root and included in the verified HMAC bundle.

The Part 8 report and each component section must be no older than 30 minutes
at final evaluation. Skipped, malformed, incomplete, contradictory, unsealed
or stale sections are rejected.

## Security and limitations

- Open the evidence root by walking every absolute path component with no-follow directory descriptors; symlinked ancestors, dot/dot-dot components, symlinked files and special-file/FIFO inputs fail closed. The HMAC key must also be a regular file with one link, private permissions and a path outside the evidence bundle.
- Keep the HMAC key separate from the evidence root. Never commit, print,
  upload or include the key in an evidence archive.
- The verifier checks the HMAC signature, file list, sizes and SHA-256 values;
  the Part 7 verifier also checks the referenced evidence files independently.
- HMAC proves integrity relative to possession of the secret key. It does not
  authenticate a human signer or prove the truth of a report.
- This final gate does not execute live probes, verify the underlying legal
  validity of rights documents, or establish that listener audio is audible.
- A GO is not editorial approval, broadcast authorization or deployment
  permission. The release owner must inspect original evidence and record an
  explicit human decision.
- Missing production endpoints, decoded-audio tests, backup recovery or
  monitoring proof must remain NO-GO. Synthetic fixtures are tests only.

The final gate also cross-checks the byte count and SHA-256 of the two JSON reports against the verified seal records before parsing them; a path being listed in a manifest alone is insufficient.
