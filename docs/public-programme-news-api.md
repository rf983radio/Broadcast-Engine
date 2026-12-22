# Public programme and Malayalam news API

The public website may read two unauthenticated, read-only endpoints:

- `GET /api/public/schedule?from=<ISO-8601>&to=<ISO-8601>`
- `GET /api/public/news?from=<ISO-8601>&to=<ISO-8601>`

Both timestamps must include timezone offsets. The requested window must be
positive and no longer than 14 days. Use `Asia/Kolkata` for station-local
calendar windows. Programme start/end timestamps are projected into each
programme's declared IANA timezone. Malayalam news start/end timestamps are
projected into the station's `Asia/Kolkata` timezone. In both cases the
returned numeric UTC offsets agree with the returned IANA timezone identifier,
regardless of the offset originally stored with the timestamp.

The schedule endpoint returns enabled one-off programmes and expanded enabled
recurring programme occurrences. Authenticated operators can use the separate
unified schedule-intelligence endpoint to analyse programme, recurring-show and
Malayalam news overlaps together; see [Unified schedule intelligence](schedule-intelligence.md). The news endpoint returns enabled scheduled
news whose stored language is Malayalam (`ml`) only. News timestamps are
projected into the station's `Asia/Kolkata` timezone and carry that explicit
IANA timezone identifier, regardless of the input offset stored with the
original news start time. The end timestamp is calculated from the exact
duration before conversion, avoiding floating-point timestamp arithmetic.

Responses are projections, not raw database rows. They include only IDs,
display titles, kinds, start/end timestamps and timezone; news additionally
includes its fixed `ml` language marker. They never expose media paths,
playlist IDs, operator audit records, filesystem locations or credentials.
No endpoint supports writes. Existing `/api/v2/*` operator routes remain
authenticated and unchanged.

These endpoints expose scheduled metadata only. They do not create news,
verify editorial accuracy, host audio, or prove that a scheduled item is
currently being broadcast. The website must show an honest empty state when
there are no approved/scheduled items. Configure `RF983_CORS_ORIGIN` to the
exact public website origin when the API is deployed cross-origin.
