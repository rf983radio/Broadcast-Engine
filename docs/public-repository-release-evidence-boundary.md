# Public repository and launch-evidence boundary

**Applies to:** RF983's public source repositories and the 26 December 2026 release process.

## Non-negotiable separation

The source repositories are public. They may contain reviewed source code, non-sensitive documentation, synthetic fixtures and redacted test reports. They must not contain production secrets, private operational evidence, licensed media, unpublished editorial material or personal data.

Keep the following on RF983-controlled private storage, outside the public Git repositories:

- Stream and API credentials, signing keys, TLS private keys, recovery codes and environment files.
- Full production acceptance reports when they contain host details, internal addresses, filesystem paths, listener identifiers or operational topology.
- Music licences, contracts, invoices, rights-holder correspondence and territory-specific clearance records.
- Unpublished Malayalam news scripts, source material, recordings and editorial approval records.
- Backups, media masters, private catalogue exports and internal incident reports.

Do not place these materials in public GitHub issues, pull-request comments, Actions logs, workflow artifacts, commit messages or screenshots.

## Safe public evidence

A public release note may state only the minimum non-sensitive result needed for review:

- repository and reviewed commit SHA;
- workflow name, run URL and pass/fail result;
- test counts and synthetic fixture results;
- redacted GO/NO_GO summary, without private paths, hostnames, URLs, credentials, media metadata or personal data.

A SHA-256 digest is not a substitute for permission to publish the underlying material. Do not publish hashes of confidential documents unless an explicit disclosure review approves it.

## Required handling before a release

1. Review every staged file and generated artifact before commit or upload.
2. Confirm that fixtures use synthetic values and do not embed copied production data.
3. Inspect workflow output for accidental environment dumps, command tracing and verbose exception messages.
4. Keep secrets out of command-line arguments where process listings or logs could expose them; use protected environment injection or root-readable secret files on the controlled host.
5. Store production acceptance evidence in a private, access-controlled RF983 location. Restrict access to named operators and retain an audit trail.
6. Export only a redacted summary to public release records.
7. If a secret or confidential record is exposed, stop the release, revoke/rotate the affected credential, preserve incident evidence privately and review repository history and artifacts. Deleting the latest file alone does not remove historical exposure.

## Branch and CI governance

The default branches of both connected repositories were observed unprotected during the 23 December 2026 release review:

- `rf983radio/Broadcast-Engine`
- `rf983radio/RF983-Radio`

The repository owner must enable branch protection or an equivalent ruleset before production cutover. Require pull requests, at least one human review where available, and successful required CI checks. Disable force pushes and branch deletion on the protected default branch. Restrict bypass permissions to explicitly authorized maintainers.

CI passing is necessary but is not deployment approval. A green workflow does not establish host availability, DNS/TLS correctness, rights clearance, editorial approval, live listener playback or sustained 24/7 operation.

## Launch decision rule

Treat missing, stale, contradictory, skipped or unverified production evidence as **NO_GO**. Never replace missing evidence with a statement that a check is expected to pass. Do not activate the broadcast service or publish a live stream until the complete launch acceptance process has passed and the authorized operator has approved the cutover.

This document is process guidance. It does not change repository visibility, branch settings, access permissions, host configuration or production services.
