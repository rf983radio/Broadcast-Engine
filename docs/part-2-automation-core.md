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
- This milestone stores one-off absolute programme windows. Recurring weekly schedules, conflict resolution UI and operator editing endpoints remain future work.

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

The existing `engine/server.py` is the initial operator control API. The automation domain is not yet wired into those HTTP routes. The next integration stage must add authenticated endpoints for media, playlists, programmes, news and a dry-run next-decision preview, then connect decisions to the verified audio pipeline.

Before enabling actual playback, implement:
- Atomic handoff/acknowledgement between planner and audio pipeline.
- Exactly-one-output ownership and process locking.
- Crossfade/transition policy supported by the actual media engine.
- Crash/restart reconciliation and bounded retries.
- Audio decode validation and fallback-file checks.
- Playback history written only after the audio pipeline confirms start/completion.
- Operator-visible schedule conflicts and manual override rules.

## Tests

```sh
python -m unittest discover -s engine/tests -v
```

Tests use temporary local media fixtures and do not require real copyrighted music or external services. Passing tests prove the covered domain logic only, not stream playback, audio quality, uptime or production security.
