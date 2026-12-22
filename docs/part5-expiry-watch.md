# Part 5 — Rights and News Expiry Watch

This utility is a read-only operator report. It does not approve, renew, extend,
delete, or modify any licence, source review, news item, or schedule.

## Run

Use the existing production automation database:

```sh
python3 ops/content_governance_expiry_report.py \
  --database /var/lib/rf983/automation.sqlite3 \
  --within-days 14
```

Exit code 0 means no already-expired approved rights, enabled news-source
reviews, or enabled queued-news expiry records were found. Exit code 1 means
the database/schema is unavailable, a timestamp is invalid, or at least one
blocking expiry exists. Future expiries within the selected window are listed
as warnings and do not by themselves make the report fail.

The report checks:
- Approved rights records whose `valid_until` has passed or is approaching.
- Enabled news-source identity/reuse reviews whose `review_expires_at` has
  passed or is approaching.
- Enabled queued news whose `expires_at` has passed or is approaching.

All timestamps must include a timezone. The optional `--at` argument exists
only for deterministic tests and controlled audits; normal operations should
omit it so UTC system time is used.

## Safety and limitations

The database is opened with SQLite read-only mode. No schema is created and no
rows are changed. The report does not establish that a licence is authentic,
that a publisher granted reuse permission, or that a Malayalam bulletin is
accurate. It is not a substitute for the full content-governance preflight,
human rights review, Malayalam editorial/audio review, or Part 4's
pre-decoder eligibility check. Operators must renew/re-review records through
the approved workflow; never auto-extend rights based on this report.

Run this report before each daily schedule publication and again during the
26 December launch assessment. Keep its JSON output with the private
operations evidence, not in the public website/API.
