# RF983 Station Scheduling and Song-Safe Playout

**Status:** owner-approved station policy; scheduler implementation is integrated in `main` via PR #461. Production acceptance remains separate.
**Station timezone:** `Asia/Kolkata`.
**Architecture:** one continuous public stream, one persistent encoder, one publisher.

## Approved station clock and priority

- Malayalam news is due at station-local :00 and :30, with a target duration of 600 seconds.
- The RF983 station intro is due at :00, :15, :30 and :45.
- When news and intro are due together, news plays first and the intro follows the bulletin.
- Missed intro slots coalesce into the latest due slot; they do not build a backlog of repeated jingles.
- Priority is eligible due news, then due intro, then normal music rotation.
- News never cuts an active song short. It waits for the song to reach its media boundary.
- A newly due bulletin may pre-empt an active intro at a safe decoder/PCM boundary. The interrupted intro is not marked complete and is reconsidered after the bulletin.
- A bulletin does not interrupt another active bulletin.
- All schedule calculations use `Asia/Kolkata`, regardless of the host display timezone.

## Ownership

- Part 5 owns news source evidence, editorial approval, rights eligibility and bulletin release state.
- Part 6 owns fixed-clock schedule decisions, due-slot coalescing and priority rules.
- Part 4 owns the single continuous playout process, decoder handoff, persistent encoder and stream publisher.
- Part 1 owns cloud/infrastructure; it does not choose editorial content or change schedule policy.
- The website remains one listener-facing player and does not run a second scheduler or programme player.

## Implementation and validation status

PR #461 is merged into `main` and its exact-head GitHub Actions workflow (run 51836590622) completed successfully. That CI result validates the repository test suite, not audible target-host behaviour.

The scheduler checks due work during playout and applies transitions at safe media/PCM boundaries. This is bounded near-real-time behaviour, not a hard real-time guarantee. Actual transition latency, decoder shutdown, encoder continuity and audible behaviour still require a target-host rehearsal.

Run from the repository root:

```sh
python -m compileall -q engine
python -m unittest engine.tests.test_playout engine.tests.test_automation -v
python -m unittest discover -s engine/tests -v
python -m unittest discover -s ops/tests -v
```

## Production boundary

This contract does not provision a host, configure a public stream URL, approve media, create news audio, or authorize broadcasting. Production acceptance still requires an RF983-controlled always-on host, approved music/news/intro assets, real endpoint configuration, independent listener decoding, sustained-operation and recovery evidence, and explicit owner authorization.
