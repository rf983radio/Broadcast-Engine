# RF983 RADIO — Malayalam news cadence acceptance

## Station policy

The RF983 RADIO programme format is multilingual music (Malayalam primary, with Tamil, Hindi, English and Telugu) plus Malayalam news bulletins. The approved news rhythm is one **10-minute Malayalam bulletin every 30 minutes**. Each scheduled bulletin must therefore have a duration of exactly 600 seconds. This audit checks scheduled metadata for an explicitly selected launch window; it does not create or alter schedule entries.

## Read-only command

Run from the deployed Broadcast Engine checkout against the existing automation database:

```sh
python3 ops/news_cadence_audit.py \
  --database /ABSOLUTE/PATH/TO/automation.sqlite3 \
  --from 2026-12-26T18:00:00+05:30 \
  --to 2026-12-27T00:00:00+05:30
```

The interval is half-open: the `--from` instant is included and `--to` is excluded. Both boundaries must align to :00 or :30 in `Asia/Kolkata`. The audit requires exactly one enabled Malayalam bulletin at every expected slot, with `duration_seconds=600`. Missing slots, duplicate slots, duplicate or invalid bulletin IDs, invalid enabled flags, off-grid bulletins, non-Malayalam records, invalid timestamps/durations, any duration other than 600 seconds, or bulletins longer than the 30-minute cadence interval produce NO-GO.

The database is opened in SQLite read-only mode. Its file identity, size and change timestamps are checked before and after the read; if the database is replaced or changes during the audit, the result is NO-GO. A missing, symlinked or non-regular database is rejected. The tool does not initialise tables, write evidence, edit schedules, or touch playout. Its JSON output contains schedule IDs and timing metadata, not media paths.

## Mandatory Part 5 integration

The Part 5 readiness command runs this read-only cadence audit as a mandatory check. Configure the exact launch window in the operator environment before running `ops/part5_launch_readiness.py`:

```sh
export RF983_NEWS_CADENCE_FROM='2026-12-26T18:00:00+05:30'
export RF983_NEWS_CADENCE_TO='2026-12-27T00:00:00+05:30'
export RF983_NEWS_CADENCE_TIMEZONE='Asia/Kolkata'
```

If either boundary or the timezone is missing, the Part 5 report is NO-GO. The audit reads the existing automation database in read-only mode. It does not create or repair schedule rows. A Part 5 pass still does not authorise broadcast.

## Example for launch night

For a 6 PM to midnight rehearsal, expected bulletin starts are 18:00, 18:30, 19:00, 19:30, 20:00, 20:30, 21:00, 21:30, 22:00, 22:30, 23:00 and 23:30 IST. Each has a planned 10-minute duration. The exclusive midnight boundary is not an additional slot. Change the window only to the exact operating period being reviewed.

A GO result proves only that the stored schedule has the required cadence and duration metadata. It does not prove that audio is approved, decodes correctly, is in Malayalam when spoken, or reaches listeners. Continue to require content-governance and rights clearance, audio-decode verification, public listener checks and the full launch acceptance runbook. Missing or stale evidence remains NO-GO.

## Public API cadence acceptance

The launch acceptance probe also validates the listener-facing `/api/public/news`
feed over its complete rolling seven-day window. In addition to the Malayalam
language marker, every bulletin must declare `Asia/Kolkata`, begin exactly on
a local :00 or :30 boundary, and last exactly 600 seconds. The probe calculates
every expected half-hour slot from the requested window and fails closed if
even one published bulletin is missing. It also rejects multiple bulletin IDs
occupying the same half-hour slot. This independently checks the public feed
rather than assuming the internal SQLite schedule is what listeners see.

The public API check validates schedule metadata only. It also compares the
fresh public programme and news snapshots as UTC intervals and fails closed if
any programme overlaps a Malayalam bulletin. If either endpoint fails its own
contract, cross-feed acceptance is NO-GO rather than silently skipped.

This does not establish that the bulletin audio is intelligible Malayalam,
editorially approved, rights-cleared, or successfully decoded; those
independent controls remain mandatory. The check compares the two public
listener-facing feeds; it does not claim that either feed is identical to the
internal SQLite database or prove actual playout.

## Public feed JSON integrity

The read-only public schedule/news acceptance probe rejects duplicate JSON object keys at every nesting level. Contradictory top-level, range, or item fields are treated as an invalid feed; the probe does not silently apply a last-key-wins interpretation. The redacted result reports the schema failure without echoing feed contents.
