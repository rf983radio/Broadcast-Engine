# Part 6 — Station Scheduling & Broadcast Automation

## Scope and ownership

Part 6 extends the existing `engine/automation.py` scheduler and the existing
single-output `engine/playout.py` loop. It does not introduce a second scheduler,
publisher, encoder, database, or independent playback process.

- Part 3 owns the music catalogue and playlist selection policy.
- Part 4 owns the continuous encoder, decoder handoff, playout process and
  operator controls.
- Part 5 owns news/editorial approval and content/rights eligibility.
- Part 6 owns the fixed-clock decision rules and their safe ordering inside the
  existing Part 4 playout loop.
- Cloudflare, DNS, hosting and deployment are outside this part.

## Fixed station clock

All recurring station identity/news boundaries use the IANA timezone
`Asia/Kolkata`, independent of the host's configured display timezone.

- Malayalam news: :00 and :30 every hour, 600 seconds target duration.
- Station intro: :00, :15, :30 and :45 every hour.
- Priority: eligible due news, then due intro, then the existing music/programme
  rotation.
- A news item remains due until successful completion or its existing bounded
  retry policy reaches terminal failure.
- A due news item is never allowed to truncate an active music track. It is
  selected at the next media boundary.
- If news becomes due while an intro is playing, the intro decoder is stopped
  before the next PCM chunk is written to the continuous encoder. The bulletin
  then owns the next decision. An interrupted intro is not marked completed,
  so the due intro slot can be retried after news.
- A news bulletin that becomes due during a song waits for that song's EOF.
- Intro slot decisions use the latest quarter-hour boundary only. Multiple
  missed intro boundaries therefore coalesce into one pending intro, not a
  queue of repeated jingles.
- Completed intro slots and news bulletins are persisted in SQLite. Restarting
  the engine does not replay completed events.
- A backward wall-clock correction cannot replay a completed intro slot;
  forward jumps select only the latest due quarter-hour slot.

## Part 5 rejection behaviour

When the Part 5 content-governance gate rejects a due bulletin, the existing
runtime suppresses that bulletin for its current due window. The scheduler now
receives that suppression set when deciding whether an intro may run. A rejected
bulletin therefore does not block continuity or hold an otherwise-due intro
until its retry/terminal-failure bookkeeping finishes. No governance decision
is bypassed and no rejected bulletin is aired.

## Runtime and test commands

Run from the repository root:

```sh
python -m compileall -q engine
python -m unittest discover -s engine/tests -v
```

The tests use synthetic fixtures. They validate scheduling logic, not actual
broadcast audio, media rights, editorial truth, production hosting, or live
listener availability.

## Production boundary

This implementation is code-level scheduling behaviour only. It does not
configure a production clock service, host, stream URL, music library, approved
news source, or deployment. Production scheduling remains disabled until the
RF983-controlled runtime, real content approvals and Part 4/5 integration are
independently verified.
