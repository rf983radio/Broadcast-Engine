"""Deterministic 24-hour RF983 scheduler rehearsal using synthetic fixtures only.

This exercises AutomationStore decisions and completion state. It does not decode
audio, validate rights/editorial approval, contact a stream, or start broadcasting.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ENGINE_DIR = Path(__file__).resolve().parents[1] / "engine"
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from automation import AutomationError, AutomationStore  # noqa: E402

IST = ZoneInfo("Asia/Kolkata")
LANGUAGES = ("ml", "ta", "hi", "en", "te")


def run_rehearsal(start: datetime) -> dict:
    """Run a synthetic 24-hour schedule from an IST midnight boundary."""
    if start.tzinfo is None or start.utcoffset() is None:
        raise AutomationError("start must include a timezone offset")
    local_start = start.astimezone(IST)
    if (local_start.hour, local_start.minute, local_start.second, local_start.microsecond) != (0, 0, 0, 0):
        raise AutomationError("start must be midnight Asia/Kolkata")
    if local_start != start:
        start = local_start
    end = start + timedelta(days=1)

    with tempfile.TemporaryDirectory(prefix="rf983-24h-rehearsal-") as temporary:
        root = Path(temporary)
        media = root / "media"
        media.mkdir()
        for name in ("news.mp3", "intro.mp3", *(f"track-{language}.mp3" for language in LANGUAGES)):
            (media / name).write_bytes(b"RF983-SYNTHETIC-FIXTURE-NOT-REAL-AUDIO")
        store = AutomationStore(root / "rehearsal.sqlite3", media)
        tracks = [
            store.add_track(
                f"Synthetic {language.upper()} track", f"Fixture artist {language}",
                language, "rehearsal", f"track-{language}.mp3", 180,
            )
            for language in LANGUAGES
        ]
        playlist = store.create_playlist("Synthetic five-language rotation", [track.id for track in tracks])
        track_languages = {track.id: track.language for track in tracks}
        music_language_counts = {language: 0 for language in LANGUAGES}
        rng = random.Random(98326)

        news_ids = []
        cursor = start
        while cursor < end:
            if cursor.minute in (0, 30):
                news_ids.append(store.add_news(
                    f"Synthetic Malayalam bulletin {len(news_ids) + 1}",
                    "news.mp3", cursor.isoformat(), 600, news_id=f"synthetic-news-{len(news_ids) + 1:02d}",
                ))
            cursor += timedelta(minutes=15)

        news_decisions = []
        intro_decisions = []
        music_decisions = []
        for quarter in range(96):
            boundary = start + timedelta(minutes=15 * quarter)
            if boundary.minute in (0, 30):
                news_at = boundary + timedelta(seconds=1)
                decision = store.next_decision(playlist, news_at, cooldown_tracks=0)
                if decision is None or decision.kind != "news":
                    raise AutomationError(f"news priority failed at {boundary.isoformat()}")
                news_decisions.append(decision.item_id)
                store.record_news_completion(decision.item_id, completed_at=boundary + timedelta(seconds=600))

                # Bulletin completion releases the same-boundary intro slot.
                intro_at = boundary + timedelta(seconds=601)
            else:
                intro_at = boundary + timedelta(seconds=1)

            intro = store.intro_decision(intro_at, "intro.mp3")
            if intro is None or intro.kind != "intro":
                raise AutomationError(f"station intro slot missing at {boundary.isoformat()}")
            intro_decisions.append(intro.item_id)
            store.record_intro_slot(intro.item_id, completed_at=intro_at + timedelta(seconds=1))

            music_at = intro_at + timedelta(seconds=2)
            music = store.next_decision(playlist, music_at, cooldown_tracks=0, rng=rng)
            if music is None or music.kind != "music":
                raise AutomationError(f"music did not resume after scheduled items at {boundary.isoformat()}")
            music_decisions.append(music.item_id)
            language = track_languages.get(music.item_id)
            if language not in music_language_counts:
                raise AutomationError("music decision has an unexpected fixture language")
            music_language_counts[language] += 1
            store.record_play(music.item_id, played_at=music_at)

        if len(news_decisions) != 48 or len(intro_decisions) != 96 or len(music_decisions) != 96:
            raise AutomationError("24-hour rehearsal did not complete all expected decisions")
        if len(set(news_decisions)) != 48 or len(set(intro_decisions)) != 96:
            raise AutomationError("duplicate news or intro decisions detected")
        if sum(music_language_counts.values()) != 96 or any(count == 0 for count in music_language_counts.values()):
            raise AutomationError("24-hour rehearsal did not exercise every multilingual music language")

        return {
            "schema_version": 1,
            "rehearsal": "synthetic-only",
            "timezone": "Asia/Kolkata",
            "window_start_ist": start.isoformat(),
            "window_end_exclusive_ist": end.isoformat(),
            "expected_news_slots": 48,
            "news_decisions": len(news_decisions),
            "intro_slots": len(intro_decisions),
            "music_resumptions": len(music_decisions),
            "music_language_counts": music_language_counts,
            "music_selection_seed": 98326,
            "synthetic_languages": list(LANGUAGES),
            "scheduler_rehearsal_pass": True,
            "limitations": [
                "Synthetic placeholder files are not playable music or news and are not evidence of a real catalogue.",
                "No audio decoding, stream publishing, network reconnect, rights, editorial, or production-host test is performed.",
                "The rehearsal checks scheduler decisions and stored completion state only; it is not launch approval.",
            ],
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", required=True, help="IST midnight ISO timestamp, e.g. 2026-12-26T00:00:00+05:30")
    args = parser.parse_args()
    try:
        start = datetime.fromisoformat(args.start)
        report = run_rehearsal(start)
    except (ValueError, AutomationError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
