# Station Scheduling and Song-Safe Playout Contract

**Status:** owner-approved station policy; scheduling code is integrated on `main`, but production acceptance remains separate.  
**Station timezone:** `Asia/Kolkata`.  
**Architecture:** one continuous public stream, one persistent encoder, one publisher.

## Approved station clock and priority

- Malayalam news is due at station-local :00 and :30, with a target duration of 600 seconds.
- The RF983 station intro is due at :00, :15, :30 and :45.
- When news and intro are due together, news plays first and the intro follows the bulletin.
- Missed intro slots coalesce into the latest due slot; they do not build a backlog of repeated jingles.
- Priority is eligible due news, then due intro, then the normal music/programme rotation.
- News never cuts an active song short. It waits for the song to reach its media boundary.
- A newly due bulletin may pre-empt an active intro at a safe decoder/PCM boundary; the interrupted intro is not marked complete and is reconsidered after the bulletin.
- A bulletin does not interrupt another active bulletin. The next eligible bulletin is considered at the next safe media boundary.
- All schedule calculations use `Asia/Kolkata`, regardless of the host display timezone.

## Ownership

- Part 5 owns news source evidence, editorial approval, rights eligibility and bulletin release state.
- Part 6 owns fixed-clock schedule decisions, due-slot coalescing and priority rules.
- Part 4 owns the single continuous playout process, decoder handoff, persistent encoder and stream publisher.
- Part 1 owns the Cloudflare/infrastructure workstream; it does not choose editorial content or change schedule policy.
- The website remains one listener-facing player and does not run a second scheduler or programme player.

## Integrated runtime behaviour

The fixed-clock scheduler and intro-only pre-emption implementation are integrated on `main` through PR #461. During an active intro, the playout loop checks for newly due eligible news and may stop only the intro decoder before the next PCM chunk is sent to the persistent encoder. Active songs and programme music are never pre-empted. A pre-empted intro is not recorded as completed.

The Part 5 governance gate remains authoritative. A rejected or unavailable bulletin is not aired; it must not bypass rights/editorial checks or hold continuity indefinitely. The scheduler can proceed with the next eligible intro/music decision under the approved policy.

## Failure and continuity rules

- A news item is eligible only when Part 5 governance, rights, expiry and editorial/audio review checks pass.
- Missing intro media must not create a second player or a fabricated audio asset; continue with the normal eligible programme/music decision and report the missing asset.
- If no eligible programme material exists, use only explicitly approved, rights-cleared continuity content; otherwise report an offline/degraded state rather than inventing content.
- No scheduler decision can bypass content governance or media-rights gates.

## Validation

Run from the repository root:

```sh
python -m compileall -q engine
python -m unittest engine.tests.test_playout engine.tests.test_automation -v
python -m unittest discover -s engine/tests -v
```

CI fixtures validate code paths and scheduling logic. They do not prove editorial truth, rights, actual Malayalam speech, Icecast connectivity, public listener availability or 24/7 operation.

## Production boundary

The contract does not provision a host, configure a public stream URL, approve media, create news audio, or authorize broadcast. Production acceptance requires the RF983-controlled host, approved music/news/intro assets, real endpoint configuration, independent listener decoding, sustained-operation and recovery evidence, and explicit owner authorization.
