# RF983 RADIO — 24-hour broadcast scheduler rehearsal

## Purpose

This deterministic, synthetic-only rehearsal exercises the existing `AutomationStore` scheduler across a complete 24-hour Asia/Kolkata day. It verifies 48 Malayalam news decisions at :00/:30, 96 quarter-hour station-intro decisions, and music resumption after each scheduled item. It also verifies that the music selector actually chooses tracks across all five configured language fixtures.

## Run on Windows PowerShell

```powershell
python ops/broadcast_24h_rehearsal.py --start "2026-12-26T00:00:00+05:30"
```

The command creates a temporary SQLite database and synthetic placeholder files, runs the scheduler, prints a JSON report, and removes the temporary directory when finished. It does not read or modify the operator's real catalogue or production database.

## Acceptance checks

- Start timestamp must be timezone-aware and exactly midnight Asia/Kolkata.
- Exactly 48 unique Malayalam news schedule decisions must be selected.
- Exactly 96 unique quarter-hour station-intro slots must be selected and recorded.
- Music must resume after each news/intro sequence.
- The synthetic fixture language set covers ml, ta, hi, en and te as test metadata only.
- All 96 music decisions are attributed to their fixture language; every language must be selected at least once.
- A fixed random seed (98326) makes the language-count result reproducible across runs without changing production randomness.
- The JSON report includes music_language_counts and the seed so reviewers can inspect the simulated distribution.

## Strict limitations

The placeholder files are not real audio. The seeded random generator is used only by this rehearsal; normal engine calls retain their existing system-random selection unless a caller explicitly supplies an RNG. This test does not decode or listen to media, establish music availability, verify rights, validate news sourcing/editorial approval, run the encoder or publisher, probe a public stream, test internet reconnect, or perform a 24-hour wall-clock/production soak. It is scheduler simulation, not an operational endurance test or launch approval. A pass cannot change RF983's NO-GO launch status.
