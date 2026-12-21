# RF983 RADIO — Operational acceptance evidence verification

The script ops/verify_operational_acceptance.py independently verifies an evidence bundle produced by ops/full_operational_acceptance.py.

## Run the verifier

Pass the private timestamped directory that contains acceptance-report.json:

    python3 ops/verify_operational_acceptance.py \
      /var/lib/rf983/acceptance/acceptance-YYYYMMDDTHHMMSSffffffZ

The verifier is read-only. It checks the report schema, timezone-aware generation timestamp, unique check names, passed/failed/total counts, and consistency between the GO/NO_GO decision and check results. It then verifies the six expected JSON artifacts against their recorded byte lengths and SHA-256 digests.

## Security properties

- Uses a fixed allowlist of artifact names and fixed filenames; manifest content is never interpreted as a filesystem path.
- Rejects symlinked directories and files, non-regular files, group/world-readable evidence, malformed JSON, duplicate or unknown manifest entries, invalid digests, and oversized artifacts.
- Opens evidence files without following a final-component symlink where the operating system supports O_NOFOLLOW; checks file metadata before and after hashing.
- Emits a compact verification result and never copies raw artifact contents into that result.

Keep the acceptance directory private (0700) and its files owner-only (0600). Do not edit artifacts after acceptance; generate a new acceptance run instead.

## Important limitation

A successful verification proves only that the local artifacts match the manifest and that the report is internally consistent. SHA-256 hashes alone do not establish the identity of the report creator, protect against a privileged host administrator replacing both report and artifacts, prove that the evidence was collected from the intended host, or guarantee that services remain healthy afterward. Preserve evidence in RF983-controlled storage and run the acceptance sequence on the actual deployment.
