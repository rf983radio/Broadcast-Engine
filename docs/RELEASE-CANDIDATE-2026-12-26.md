# RF983 Radio — 26 December 2026 release candidate

## Candidate scope

This all-parts review candidate integrates the current-main source changes for:

- Broadcast automation and a synthetic multilingual 24-hour scheduler rehearsal.
- Malayalam newsroom release validation and cross-component acceptance using
  synthetic SQLite fixtures.
- Media catalogue intelligence, path validation, rights evidence and runtime
  rights acceptance gates.
- Part 7 fail-closed newsroom/release evidence and Part 8 operational launch
  gates, including explicit multi-role human authorization.
- HMAC-sealed evidence bundles, descriptor-pinned reads, no-follow handling,
  and rejection of FIFO/special-file evidence paths.
- Bounded backup archive restore, media backup safeguards and recovery tests.
- Listener public-DNS and same-origin HTTPS redirect preflight, bounded audio
  decode probes, stream identity evidence and extended reliability checks.

The source changes are collected in this pull request as a single review
candidate. It does not merge any of the overlapping source PRs and does not
authorize merging this candidate.

## Test commands

Run the full repository CI matrix on the exact candidate head first. Focused
checks include:

```bash
python -m unittest engine.tests.test_broadcast_24h_rehearsal -v
python -m unittest engine.tests.test_newsroom_launch_acceptance -v
python -m unittest ops.tests.test_newsroom_launch_rehearsal -v
python -m unittest ops.tests.test_part7_launch_gate -v
python -m unittest ops.tests.test_unified_launch_release_gate -v
python -m unittest ops.tests.test_backup_bundle -v
python -m unittest ops.tests.test_listener_load_test -v
python -m unittest ops.tests.test_audio_stream_probe -v
python -m unittest ops.tests.test_stream_audio_decode -v
```

The exact-head GitHub Actions matrix is the authoritative combined candidate
check. Passing source-PR workflows do not substitute for the combined run.

## Operational boundaries

- Newsroom stories, sources, timestamps, and media in acceptance tests are
  synthetic fixtures only.
- A synthetic 24-hour scheduler rehearsal is not a 24-hour live stream soak.
- Release gates validate supplied evidence; they do not create rights,
  authenticate editorial approval, or authorize a broadcast.
- DNS preflight does not pin the actual socket destination and is not a
  substitute for independent listener-side decoding or capacity testing.
- Restore tests do not prove that a production backup can be restored to an
  independent off-host target.
- No production endpoint, credentials, real news source, TTS service,
  licensed media catalogue, or live stream is configured by this candidate.

## Release decision

**NO-GO for live public broadcasting until the production host, DNS/TLS and
public stream, rights/editorial approvals, external listener decode, 24-hour
soak, independent backup restore, monitoring, and explicit human owner
authorization are evidenced.**

This candidate does not merge to `main`, deploy, activate a schedule, or start
a broadcast. Those actions require separate explicit authorization.
