# Part 7 launch rehearsal and acceptance

## Purpose

This acceptance layer joins the existing Part 2 SQLite scheduler, Part 5
approval-binding audit, Part 7 release report, and fail-closed release monitor
in repeatable synthetic tests. It is designed for the 26 December 2026
launch-night rehearsal.

All test stories and audio files are synthetic fixtures. They are not news,
are not editorially approved, and must never be copied into an operational
bulletin directory.

## Run the acceptance suite

From the repository root:

```bash
python -m unittest engine.tests.test_newsroom_launch_acceptance -v
```

The repository CI also discovers the test through:

```bash
python -m unittest discover -s engine/tests -v
```

## Scenarios covered

The suite contains ten synthetic acceptance scenarios:

1. A due, validly scheduled Malayalam bulletin wins over ordinary music.
2. A bulletin explicitly suppressed by the governance caller does not loop;
   the scheduler resumes music.
3. A terminal playout failure is quarantined and music resumes.
4. A completed bulletin remains completed after a scheduler restart and is
   not selected again.
5. A due scheduler item is not misreported as broadcast confirmation.
6. The read-only release audit blocks when the Part 5 governance schema or
   approval evidence is unavailable.
7. Approval plus validation does not become a broadcast claim without an
   explicit trusted broadcast observation.
8. An expired slot without trusted confirmation is blocked as missed or
   unconfirmed.
9. An off-grid start or non-600-second duration is blocked.
10. A broadcast claim with rejected governance is blocked, and duplicate
    schedule identifiers are rejected.

## Launch-night rehearsal procedure

- Use a staging database and synthetic media only.
- Confirm the Part 5 approval-binding tables and the real approved record are
  available before attempting any operational schedule.
- Run the Part 7 preflight and read-only release report; preserve the JSON
  output in a private operator evidence directory.
- Exercise the due-news priority path with a synthetic slot.
- Exercise the suppression path and verify ordinary music resumes.
- Exercise one terminal failure and verify the item is quarantined rather
  than retried indefinitely.
- Restart the scheduler and verify a completed item is not replayed.
- Confirm the public stream independently with a listener-side decoder or
  equivalent external monitor. Local playout completion is not proof that
  listeners received decodable audio.
- Record operator, reviewer, timestamps, results, blockers, and corrective
  actions in the launch evidence log.

## GO / NO-GO

**NO-GO** if any required CI job fails; Part 5 approval binding is missing or
fails; the bulletin is not Malayalam, not exactly 600 seconds, not on the
IST :00/:30 grid, or not independently reviewed; the stream cannot be
verified externally; or music continuity/failure recovery is not demonstrated.

A passing synthetic suite is necessary engineering evidence, not production
approval. This code does not fetch sources, create news, synthesize speech,
approve editorial content, schedule a real bulletin, publish audio, or grant
broadcast authorization. Human editorial/audio approval and the independent
public-stream checks remain mandatory.
