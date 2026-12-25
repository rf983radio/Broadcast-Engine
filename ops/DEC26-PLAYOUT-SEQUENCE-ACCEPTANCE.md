# RF983 RADIO — 26 December launch-night playout sequence acceptance

## Purpose and scope

This document defines the software scheduling contract for the 26 December 2026
launch-night rehearsal. It is a scheduler acceptance specification, not evidence
that a host, public stream, media library, rights registry, or broadcast is ready.

All clock slots use `Asia/Kolkata` (IST). The approved programme has Malayalam
news bulletins every 30 minutes, a station intro at fixed quarter-hour clock slots,
and multilingual music between those items.

## Required sequence

1. At every `:00` and `:30`, Malayalam news has absolute priority.
2. The planned bulletin duration is 10 minutes. No intro or music may interrupt
   an active bulletin.
3. The intro has fixed clock slots at `:00`, `:15`, `:30`, and `:45`.
4. When a `:00` or `:30` intro slot coincides with news, that intro is deferred
   until the active bulletin finishes.
5. If news overlaps a later quarter-hour intro slot, pending intro slots coalesce
   to the most recent quarter-hour boundary. The scheduler must not replay a
   backlog of missed intros.
6. After an intro completes, ordinary multilingual music rotation resumes until
   the next higher-priority scheduled item.
7. A completed intro slot is persisted so a process restart cannot replay it.
   An interrupted or failed intro is not marked complete.
8. Intro playback is opt-in through `RF983_INTRO_MEDIA_PATH`; an unset value
   leaves intro playback disabled.

## Launch-night rehearsal window

For the six-hour rehearsal window from 18:00 IST on 26 December to 00:00 IST
on 27 December:

- 12 Malayalam news slots are expected: every half hour, each planned for
  600 seconds.
- 24 intro slots are expected: two per half-hour interval, with the first
  quarter-hour slot following the news bulletin when the slot coincides.
- Music must remain the default rotation outside news and intro playback.
- The scheduler must not create extra news, intro backlog, or duplicate
  completed intro slots.

The automated acceptance test
`engine/tests/test_launch_sequence_acceptance.py` exercises this six-hour
schedule with fixture media and a temporary SQLite database. It verifies
scheduler decisions and persistence only; it does not decode audio or start
the playout process.

## Required checks before public launch

- Run the complete Python test matrix, including this sequence acceptance test.
- Verify the actual intro and every scheduled news/music asset with the separate
  media decode, rights, and content-governance gates.
- Confirm the actual host has the intended IST timezone and synchronized clock.
- Confirm `RF983_INTRO_MEDIA_PATH` points to the reviewed, approved intro asset
  only after operator approval.
- Complete public listener, stream soak, audio quality, rollback, and operational
  acceptance on the real target infrastructure.
- Obtain explicit project-owner approval before enabling production playout or
  beginning any live broadcast.

A passing scheduler test is not a live-stream test, rights clearance, deployment,
or launch authorization.
