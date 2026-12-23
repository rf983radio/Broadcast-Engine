"""Deterministic, read-only playlist rotation rehearsal for RF983 RADIO.

This module reads catalogue metadata only. It never opens media, writes SQLite,
records play history, changes schedules, or starts an audio/publishing process.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import sqlite3
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

SUPPORTED_LANGUAGES = ("ml", "ta", "hi", "en", "te")


class RehearsalError(ValueError):
    """Invalid rehearsal input or unreadable catalogue."""


@dataclass(frozen=True)
class RehearsalTrack:
    id: str
    title: str
    artist: str
    language: str
    duration_seconds: int


def simulate_rotation(
    tracks: Iterable[RehearsalTrack],
    plays: int,
    cooldown_tracks: int = 5,
    seed: int = 983,
) -> dict:
    """Simulate the current track-only cooldown policy without mutating state."""
    catalogue = list(tracks)
    if isinstance(plays, bool) or not isinstance(plays, int) or plays < 1:
        raise RehearsalError("plays must be a positive integer")
    if isinstance(cooldown_tracks, bool) or not isinstance(cooldown_tracks, int) or cooldown_tracks < 0:
        raise RehearsalError("cooldown_tracks must be a non-negative integer")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise RehearsalError("seed must be an integer")
    if not catalogue:
        raise RehearsalError("playlist has no enabled tracks")
    ids = [track.id for track in catalogue]
    if len(ids) != len(set(ids)):
        raise RehearsalError("playlist contains duplicate track IDs")
    for track in catalogue:
        if not all(isinstance(value, str) and value.strip()
                   for value in (track.id, track.title, track.artist, track.language)):
            raise RehearsalError("track metadata contains an empty required field")
        if isinstance(track.duration_seconds, bool) or not isinstance(track.duration_seconds, int) or track.duration_seconds <= 0:
            raise RehearsalError("track duration must be a positive integer")

    rng = random.Random(seed)
    recent_ids: list[str] = []
    selected: list[RehearsalTrack] = []
    cooldown_relaxations = 0
    for _ in range(plays):
        eligible = [track for track in catalogue if track.id not in recent_ids]
        if not eligible:
            eligible = catalogue
            cooldown_relaxations += 1
        choice = rng.choice(eligible)
        selected.append(choice)
        if cooldown_tracks:
            recent_ids.append(choice.id)
            del recent_ids[:-cooldown_tracks]

    language_counts = Counter(track.language.strip().lower() for track in selected)
    artist_counts = Counter(track.artist.strip().casefold() for track in selected)
    track_counts = Counter(track.id for track in selected)
    repeated_track_plays = sum(count - 1 for count in track_counts.values() if count > 1)
    repeated_artist_plays = sum(count - 1 for count in artist_counts.values() if count > 1)
    artist_last_seen: dict[str, int] = {}
    artist_repeat_gaps: list[int] = []
    for index, track in enumerate(selected):
        key = track.artist.strip().casefold()
        if key in artist_last_seen:
            artist_repeat_gaps.append(index - artist_last_seen[key])
        artist_last_seen[key] = index

    canonical_catalogue = [
        {"id": t.id, "title": t.title, "artist": t.artist,
         "language": t.language.strip().lower(), "duration_seconds": t.duration_seconds}
        for t in sorted(catalogue, key=lambda item: item.id)
    ]
    catalogue_hash = hashlib.sha256(
        json.dumps(canonical_catalogue, ensure_ascii=False, sort_keys=True,
                   separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "seed": seed,
        "plays_requested": plays,
        "cooldown_tracks": cooldown_tracks,
        "catalogue_track_count": len(catalogue),
        "catalogue_sha256": catalogue_hash,
        "simulated_track_ids": [track.id for track in selected],
        "language_counts": dict(sorted(language_counts.items())),
        "language_shares": {
            language: round(count / plays, 6)
            for language, count in sorted(language_counts.items())
        },
        "supported_language_inventory": {
            language: sum(1 for track in catalogue
                          if track.language.strip().lower() == language)
            for language in SUPPORTED_LANGUAGES
        },
        "missing_supported_languages": [
            language for language in SUPPORTED_LANGUAGES
            if not any(track.language.strip().lower() == language for track in catalogue)
        ],
        "unique_tracks_played": len(track_counts),
        "unique_artists_played": len(artist_counts),
        "repeated_track_plays": repeated_track_plays,
        "repeated_artist_plays": repeated_artist_plays,
        "minimum_artist_repeat_gap_plays": min(artist_repeat_gaps) if artist_repeat_gaps else None,
        "track_cooldown_relaxations": cooldown_relaxations,
        "warnings": [
            *([f"No enabled tracks for language '{lang}'" for lang in SUPPORTED_LANGUAGES
               if not any(t.language.strip().lower() == lang for t in catalogue)]),
            *([f"Track cooldown relaxed {cooldown_relaxations} time(s) because the eligible pool was exhausted"]
              if cooldown_relaxations else []),
            "Language shares are observations only; no language quota has been approved.",
            "Artist repetition is measured, not blocked by this main-branch simulation.",
            "Simulation does not prove media decode, rights clearance, news availability, or live-stream continuity.",
        ],
    }


def load_playlist_read_only(database: str | Path, playlist_id: str) -> list[RehearsalTrack]:
    """Load enabled playlist metadata through SQLite read-only mode."""
    path = Path(database).expanduser().resolve()
    if not path.is_file():
        raise RehearsalError(f"database file does not exist: {path}")
    uri = path.as_uri() + "?mode=ro"
    try:
        with sqlite3.connect(uri, uri=True) as db:
            rows = db.execute(
                """SELECT t.id, t.title, t.artist, t.language, t.duration_seconds
                   FROM playlist_tracks AS p
                   JOIN tracks AS t ON t.id = p.track_id
                   WHERE p.playlist_id = ? AND t.enabled = 1
                   ORDER BY p.position""",
                (playlist_id,),
            ).fetchall()
    except sqlite3.Error as exc:
        raise RehearsalError(f"could not read playlist catalogue: {exc}") from exc
    return [RehearsalTrack(*row) for row in rows]


def render_markdown(report: dict) -> str:
    lines = [
        "# RF983 RADIO playlist rehearsal",
        "",
        f"- Generated: {report['generated_at']}",
        f"- Seed: {report['seed']}",
        f"- Simulated plays: {report['plays_requested']}",
        f"- Track cooldown: {report['cooldown_tracks']}",
        f"- Enabled catalogue tracks: {report['catalogue_track_count']}",
        f"- Catalogue SHA-256: `{report['catalogue_sha256']}`",
        "",
        "## Observed language distribution",
        "",
        "| Language | Inventory tracks | Simulated plays | Share |",
        "|---|---:|---:|---:|",
    ]
    for language in SUPPORTED_LANGUAGES:
        inventory = report["supported_language_inventory"][language]
        count = report["language_counts"].get(language, 0)
        share = report["language_shares"].get(language, 0.0)
        lines.append(f"| {language} | {inventory} | {count} | {share:.2%} |")
    lines.extend([
        "",
        "## Rotation results",
        "",
        f"- Unique tracks played: {report['unique_tracks_played']}",
        f"- Unique artists played: {report['unique_artists_played']}",
        f"- Repeated track plays: {report['repeated_track_plays']}",
        f"- Repeated artist plays: {report['repeated_artist_plays']}",
        f"- Minimum artist repeat gap (plays): {report['minimum_artist_repeat_gap_plays']}",
        f"- Track-cooldown relaxations: {report['track_cooldown_relaxations']}",
        "",
        "## Warnings and limitations",
        "",
    ])
    lines.extend(f"- {warning}" for warning in report["warnings"])
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, help="Existing RF983 automation SQLite database")
    parser.add_argument("--playlist-id", required=True)
    parser.add_argument("--plays", type=int, default=500)
    parser.add_argument("--cooldown-tracks", type=int, default=5)
    parser.add_argument("--seed", type=int, default=983)
    parser.add_argument("--format", choices=("json", "markdown"), default="markdown")
    args = parser.parse_args()
    try:
        tracks = load_playlist_read_only(args.database, args.playlist_id)
        report = simulate_rotation(tracks, args.plays, args.cooldown_tracks, args.seed)
    except RehearsalError as exc:
        parser.error(str(exc))
    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(render_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
