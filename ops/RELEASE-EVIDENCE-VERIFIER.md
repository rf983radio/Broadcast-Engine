# RF983 acceptance evidence bundle verifier

The ops/release_evidence_verify.py utility verifies a completed full operational acceptance evidence directory offline.

## Run

After full_operational_acceptance.py has produced a GO report:

```sh
python3 /opt/rf983/Broadcast-Engine/ops/release_evidence_verify.py \
  /var/lib/rf983/acceptance/acceptance-YYYYMMDDTHHMMSSffffffZ/acceptance-report.json
```

The verifier requires a fresh report (24-hour default; maximum configurable age is seven days), exactly the eight expected passing gate names, a consistent 8/0/8 summary, all eight expected evidence files, and matching byte counts and SHA-256 digests. It rejects duplicate JSON keys, duplicate or unknown manifest entries, missing files, symlinks, path binding mismatches, naive/future timestamps and group/world-readable evidence on POSIX hosts.

## Scope and safety

- Offline and read-only: no stream connections, network calls, database writes or service controls.
- Does not edit, repair, or re-sign acceptance evidence.
- Does not authorise a broadcast or replace whole-project approval.
- Confirms integrity relative to the local manifest; a privileged host administrator could still rewrite both files and manifest. Preserve independent RF983-controlled copies for stronger provenance.
- Run only against an acceptance directory created by full_operational_acceptance.py; retain the original report and its verified artifact set together.
