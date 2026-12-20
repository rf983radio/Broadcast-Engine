# Unified schedule intelligence

Authenticated endpoint:

`GET /api/v2/schedule/analysis?from=<ISO-8601>&to=<ISO-8601>`

Both timestamps must include timezone offsets. The range must be positive and
cannot exceed 93 days. The analysis is bounded to 1,000 scheduled entries and
returns at most 500 conflict records and 500 planned-pre-emption notices.

## Included schedule layers

- Enabled one-off programmes.
- Enabled weekly recurring programme occurrences expanded with each rule's
  IANA timezone and effective dates.
- Enabled Malayalam news bulletins, with end times calculated from their
  scheduled start and duration.

All instants are normalised to UTC for overlap calculations. The response
contains safe schedule projections only: IDs, titles, kinds, times and
timezone metadata. Media paths, playlist IDs, credentials and filesystem
locations are not returned.

## Finding types

- `overlapping_programmes` — two one-off or recurring programme blocks overlap.
  Severity: warning.
- `overlapping_news_bulletins` — two Malayalam bulletins overlap.
  Severity: critical.
- `scheduled_news_preemption` — a Malayalam bulletin falls inside a programme.
  This is an informational notice, not a conflict: the playout scheduler is
  designed to pre-empt a programme at a media boundary for due news.

The Operator Studio schedule report now uses this unified endpoint and displays
conflicts separately from planned news pre-emptions.

## Safety and limitations

This is a read-only planning and diagnosis tool. It does not reject schedule
writes, modify stored schedules, change the playout queue or prove that media
files are playable. A clean report is not a public-stream health certificate.
The recurrence expansion uses the host's installed IANA timezone database.
