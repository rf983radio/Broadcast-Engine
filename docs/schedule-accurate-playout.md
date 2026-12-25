# Station Scheduling and Song-Safe Playout Contract

**Status:** owner-approved station policy; production acceptance remains separate.  
**Station timezone:** `Asia/Kolkata`.  
**Architecture:** one station, one continuous public stream, one persistent FFmpeg encoder and one publisher.

## Approved station clock and priority

- Malayalam news is due at station-local :00 and :30, with a target duration of 600 seconds.
- The station intro is due at :00, :15, :30 and :45.
- Eligible due Malayalam news has priority over a due intro.
- If news and an intro are due together, the bulletin plays first and the intro follows it.
- Missed intro slots coalesce; the engine does not build a backlog of repeated intros.
- Normal music/programme rotation follows eligible news and due intro decisions.
- News and intro assets remain subject to the applicable rights, integrity, editorial and operator-approval gates. This schedule does not approve any particular asset.

## Runtime pre-emption rules on current main

The current `engine/playout.py` implementation checks for newly due, non-suppressed news while an intro is playing. If eligible news becomes due, the intro decoder is stopped at a safe PCM boundary before the next chunk is handed to the persistent encoder. The interrupted intro is not recorded as a completed slot and can be reconsidered after the bulletin.

The pre-emption rule is deliberately narrow:

- A due bulletin may pre-empt an active station intro.
- A due bulletin must never truncate an active song, programme item, fallback item or another active bulletin.
- If news becomes due during one of those media items, that item finishes naturally; the next scheduling decision selects eligible due news.
- An operator skip is a separate operator action and is not a news-priority transition.

The scheduler records a successfully completed intro slot once. A deliberately pre-empted intro is not recorded as completed. Rejected or suppressed news must not block an otherwise eligible intro or music decision.

## Timing and operational limitations

This is a station-clock scheduler, not a guarantee of exact audible start time. News that becomes due during a song/programme/fallback item waits for that item to finish. During an intro, the runtime checks for newly due news at a bounded one-second cadence and acts before forwarding the next PCM chunk.

Actual transition latency, decoder shutdown, Icecast continuity, audible gaps, reconnect behaviour and target-host reliability require independent rehearsal and measurement. CI tests with synthetic media do not establish those production properties.

## Validation

Run from the repository root:

```sh
python -m unittest engine.tests.test_playout engine.tests.test_automation -v
python -m unittest discover -s engine/tests -v
python -m unittest discover -s ops/tests -v
```

This document describes the approved schedule and current code behaviour. It does not provision a host, configure public endpoints, validate the production media store, grant media rights, approve newsroom content or authorize a broadcast.
