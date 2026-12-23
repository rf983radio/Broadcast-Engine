# Malayalam news slot audit

## Purpose

`ops/news_slot_audit.py` checks stored RF983 news schedule records against
the station's approved half-hour cadence: Malayalam news at :00 and :30 in
`Asia/Kolkata`.

It reports missing slots, duplicate slots, off-cadence bulletins, disabled
records, invalid records, and bulletins whose duration exceeds the 30-minute
slot window.

## Run (Windows PowerShell)

```powershell
python ops/news_slot_audit.py --database "C:\RF983\state\automation.sqlite3" --from "2026-12-26T00:00:00+05:30" --to "2026-12-27T00:00:00+05:30"
```

The start is inclusive and the end is exclusive. Both must be timezone-aware
ISO timestamps aligned to :00 or :30 IST. Exit code 0 means the stored
schedule metadata passed; exit code 2 means the audit found a schedule issue.

## Safety and limits

- SQLite is opened in read-only mode. No schedule records are changed.
- The tool does not access audio files, decode media, publish streams, or
  start/stop the broadcaster.
- A passing result proves only that the stored records align with the
  half-hour timetable and pass the metadata checks.
- It does not prove editorial approval, source provenance, rights clearance,
  audio integrity, actual scheduler selection, or successful on-air playback.
- A passing audit is not launch approval. Human operational acceptance and
  independent live-path tests remain mandatory.
