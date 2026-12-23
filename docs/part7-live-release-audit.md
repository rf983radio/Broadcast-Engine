# Part 7 — live database release audit

The read-only `ops/newsroom_release_report.py` adapter uses the actual Part 2
SQLite contract (`news` joined to `news_play_state`) and calls the existing
Part 5 `audit_news_schedule_approval_binding` check. It does not invent DB
columns or mutate schedule, governance or playback records.

Run on the RF983-controlled host:
```sh
python3 ops/newsroom_release_report.py --database /var/lib/rf983/automation.sqlite3
```
For a deterministic rehearsal:
```sh
python3 ops/newsroom_release_report.py --database /var/lib/rf983/automation.sqlite3 --at 2026-12-26T18:00:00+05:30
```
Exit 0 means no blockers in this snapshot; exit 2 means blocked/unavailable.
The optional output file is chmod 0600. Treat reports as private operations data.

States: scheduled, due_or_pending, playout_completed, missed_or_unconfirmed,
playout_failed, invalid_schedule. Completion means Part 2 recorded local
playout completion; it does not prove public listener decoding. Keep the
independent stream watchdog and target-listener checks as separate launch gates.

No source scraping, TTS, editorial approval, schedule edits, retries, publication
or broadcast authorization are performed.
