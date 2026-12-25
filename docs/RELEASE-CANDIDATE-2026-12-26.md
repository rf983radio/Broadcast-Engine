# RF983 Radio — 26 December 2026 release candidate

## Candidate scope

This review candidate combines:

- Part 7 newsroom rehearsal and cross-component acceptance using synthetic SQLite fixtures.
- Part 7 fail-closed release gate and Part 8 operational evidence gate.
- HMAC-sealed evidence bundles with descriptor-pinned, no-follow reads.
- FIFO and special-file rejection for evidence paths.
- Bounded streaming backup restore and archive-member validation.
- Listener preflight checks for public DNS answers and same-origin HTTPS redirects.

The integration is represented by commit `3761ef45bc1199cfe6d526fa137b7964b50aff0d`, whose parents are the PR #444 candidate and the PR #440 newsroom consolidation. This PR is a new combined review candidate; it does not merge either source PR.

## Test commands

Run the full repository CI matrix first. For local focused checks, from the repository root:

```bash
python -m unittest engine.tests.test_newsroom_launch_acceptance -v
python -m unittest ops.tests.test_newsroom_launch_rehearsal -v
python -m unittest ops.tests.test_part7_launch_gate -v
python -m unittest ops.tests.test_unified_launch_release_gate -v
python -m unittest ops.tests.test_backup_bundle -v
python -m unittest ops.tests.test_listener_load_test -v
```

The exact-head GitHub Actions matrix is the authoritative combined candidate check. Passing source-PR workflows do not substitute for the combined run.

## Operational boundaries

- Newsroom stories, sources, timestamps and media in acceptance tests are synthetic fixtures only.
- The report and gates are fail-closed evidence checks; they do not approve editorial content or authorize a broadcast.
- DNS preflight does not pin the actual socket destination and is not a substitute for independent listener-side decoding or capacity testing.
- Restore tests do not prove that a production backup can be restored to an independent off-host target.
- No production endpoint, credentials, real news source, TTS service, licensed media catalogue, or live stream is configured by this candidate.

## Release decision

**NO-GO for live public broadcasting until the production host, DNS/TLS and public stream, rights/editorial approvals, external listener decode, 24-hour soak, independent backup restore, monitoring and explicit human owner authorization are evidenced.**

This candidate does not merge to `main`, deploy, activate a schedule or start a broadcast. Those actions require separate explicit authorization.
