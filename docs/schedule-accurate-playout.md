# Part 9 — Schedule-Accurate Playout

## Behaviour

- The engine continues to publish through one persistent FFmpeg encoder and one Icecast source connection.
- While a media item is decoding, the playout loop checks due schedule entries once per second.
- When Malayalam news becomes due during music or fallback audio, the current decoder is stopped and the news item is selected on the next scheduling iteration.
- The encoder is not intentionally restarted for this transition, preserving the existing listener connection.
- The currently playing news item is not restarted merely because its own schedule entry remains due.
- A different newly due news item may preempt the current item according to the existing news-first scheduler priority.
- Programme playlist changes continue to apply at media-item boundaries; programme start does not cut a song in half.

## Timing and limitations

This is a bounded, near-real-time transition, not a hard real-time guarantee. The schedule is polled at one-second intervals and detection also depends on the current PCM read/write chunk completing. Actual transition latency, decoder shutdown, Icecast continuity, and audible behaviour must be measured on the target host.

This change does not provision Icecast, configure public URLs, verify editorial news audio, or prove 24/7 operation. Existing schedule overlap reports remain advisory.

## Validation

Run:

```sh
python -m unittest engine.tests.test_playout engine.tests.test_automation -v
python -m unittest discover -s engine/tests -v
python -m unittest discover -s ops/tests -v
```
