# Part 2 — Automation Core

## Scope and boundary

The automation core is a dependency-free Python domain layer. It stores the media catalogue and scheduling records in SQLite, validates media paths, selects tracks, and returns a single next-play decision. It is intentionally separate from the audio output implementation.

**It does not play audio, encode audio, create a stream, control a mixer, or prove uninterrupted broadcasting.** The Part 1 audio pipeline must consume exactly one `PlayDecision` at a time. No second public stream or player should be introduced.

## Components

### Media catalogue

`engine/automation.py` — `AutomationStore`

- Tracks have a stable ID, title, artist, language, category, relative media path and duration.
- Supported extensions: MP3, OGG, OPUS, FLAC, WAV, M4A and AAC.
- Files must exist, be non-empty, and resolve beneath the configured media root.
- Relative paths that escape the media root are rejected.
- Playlist entries reference known track IDs and have explicit positions.

The extension and non-empty checks are only preliminary validation. They do not decode media or certify that a file is playable.

### Multilingual rotation

- Tracks are tagged with language and category; the catalogue is not restricted to Malayalam.
- Rotation chooses an eligible track from the active playlist.
- A configurable recent-track cooldown avoids immediate repeats where possible.
- If every track is inside the cooldown window, the selector relaxes the cooldown rather than stalling.
- Empty playlists return no music decision. If a validated fallback path is configured, the planner returns one fallback decision.

### News

- News records require language `ml`.
- Each bulletin has a timezone-aware start timestamp and positive duration.
- A due Malayalam news bulletin takes precedence over a programme playlist.
- When the bulletin's scheduled window ends, the planner returns to the active programme/music playlist on the next decision.
- The current layer checks the language field supplied by the operator; it does not perform speech recognition or independently verify the language of the audio.

### Programmes

- Programmes have a title, description, start/end timestamps, IANA timezone and optional playlist assignment.
- Timestamps must include timezone offsets.
- End must be after start.
- A due programme with a playlist changes the playlist used for the next music decision.
- This milestone stores one-off absolute programme windows. Recurring weekly schedules and an operator-facing conflict-resolution UI remain future work.

## Scheduling priority

For a timezone-aware instant, the planner applies:

1. A due Malayalam news bulletin.
2. A due programme's assigned playlist.
3. The caller's default playlist.
4. A validated fallback file if the selected playlist has no eligible tracks.
5. No decision if no content or fallback is available.

The planner returns a single decision object. It does not schedule overlapping players or output processes.

## Local integration example

```python
from datetime import datetime
from pathlib import Path
from automation import AutomationStore

store = AutomationStore("data/rf983.sqlite3", "media")
playlist_id = "existing-playlist-id"

decision = store.next_decision(
    playlist_id,
    datetime.now().astimezone(),
    fallback_path="fallback/continuity.mp3",
    cooldown_tracks=5,
)
if decision is None:
    print("No eligible content; operator action required")
else:
    print(decision.kind, decision.media_path, decision.reason)
    # Hand this decision to the one verified Part 1 audio pipeline.
```

Do not call a new player/process for each decision. The audio integration must transition the current single output pipeline to the selected media.

## Persistence and operations

- SQLite is used to avoid adding a paid or hosted database.
- The current store is intended for a single engine process on local storage.
- Back up the SQLite database while the engine is stopped or using SQLite's online backup API.
- Keep the media directory and database on persistent storage.
- Do not expose the database file through the public website.
- A media scan can be requested with `validate_library()`; it reports missing/empty and invalid files by track ID.

## API and next integration tasks

The existing `engine/server.py` exposes the versioned `/api/v2` automation routes behind the operator bearer token. The API supports track, playlist, programme and Malayalam-news creation/listing, editing and deletion; media-library validation; schedule reporting; an operator audit feed; and a dry-run next-decision preview. A lightweight, dependency-free Operator Studio is served at `/operator` by the same local control server. The schedule report identifies overlapping enabled programmes; Malayalam news is treated as an intentional interruption, not a programme conflict.

Before enabling actual playback, implement:
- Atomic handoff/acknowledgement between planner and audio pipeline.
- Exactly-one-output ownership and process locking.
- Crossfade/transition policy supported by the actual media engine.
- Crash/restart reconciliation and bounded retries.
- Audio decode validation and fallback-file checks.
- Playback history written only after the audio pipeline confirms start/completion.
- Operator-visible schedule conflicts and manual override rules.

## Operational API additions

Open `http://127.0.0.1:8783/operator` after starting the local server to use the Operator Studio. The page keeps the entered bearer token in page memory only; it does not write it to local storage. The static page is served without cache and with restrictive browser security headers. All `/api/v2` routes still require the operator bearer token.

- `GET /api/v2/playlists` — playlist summaries, ordered track metadata, total track count and duration.
- `GET /api/v2/programmes` and `GET /api/v2/news` — schedule records for operator review.
- `GET /api/v2/schedule?from=<ISO timestamp>&to=<ISO timestamp>` — time-window report with programme/news entries and overlapping-programme warnings.
- `GET /api/v2/automation/next?playlist_id=<id>&at=<ISO timestamp>` — dry-run decision preview; it does not start playback or write play history.
- `GET /api/v2/audit?limit=50` — recent operator mutations (maximum 200 entries).
- `PATCH /api/v2/tracks/<id>`, `/playlists/<id>`, `/programmes/<id>`, `/news/<id>` — validated partial updates (`PUT` is also accepted for compatibility). Playlist `track_ids` replaces the ordered playlist; omitting it leaves the order unchanged.
- `DELETE /api/v2/tracks/<id>`, `/playlists/<id>`, `/programmes/<id>`, `/news/<id>` — remove a record. Deleting a playlist referenced by any programme is rejected.

Mutations are authenticated, validated and recorded in the local SQLite operator audit table. Database uniqueness/foreign-key conflicts are returned as HTTP 409. Audit details record changed field names, not submitted values or credentials.

Schedule conflict reporting is advisory. The current decision planner still resolves simultaneous programmes by its existing ordering rule; an operator must resolve warnings before a real playback integration is enabled. Recurring schedules and actual audio execution remain future work. The current Operator Studio is a local operator console, not a public-facing website or a full user/session authentication system.

## Tests

```sh
python -m unittest discover -s engine/tests -v
```

Tests use temporary local media fixtures and do not require real copyrighted music or external services. Passing tests prove the covered domain logic only, not stream playback, audio quality, uptime or production security.
