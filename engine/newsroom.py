"""Part 7 newsroom validation helpers.

This module does not fetch feeds, generate facts, grant reuse rights, approve
stories, or start playback. It validates operator-collected evidence and
prepared bulletin assets before they are handed to the existing Part 5/4
governance and scheduling path.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

STATION_TIMEZONE = "Asia/Kolkata"
BULLETIN_INTERVAL_MINUTES = 30
BULLETIN_DURATION_SECONDS = 600
MALAYALAM_START = 0x0D00
MALAYALAM_END = 0x0D7F


class NewsroomError(ValueError):
    """Invalid source evidence, script, cadence or audio asset."""


@dataclass(frozen=True)
class AudioReport:
    duration_seconds: float
    codec_name: str
    sample_rate: int
    channels: int


@dataclass(frozen=True)
class SimilarityMatch:
    story_id: str
    score: float
    reason: str


def _aware(value: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError) as exc:
        raise NewsroomError(f"{field} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise NewsroomError(f"{field} must include a timezone offset")
    return parsed


def _normalise_url(value: str) -> str:
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise NewsroomError("source URL has an invalid port") from exc
    if parsed.scheme.lower() != "https" or not host or parsed.username or parsed.password:
        raise NewsroomError("source URL must be HTTPS without embedded credentials")
    authority = host.encode("idna").decode("ascii").lower()
    if port not in (None, 443):
        authority += f":{port}"
    path = parsed.path or "/"
    if path != "/":
        path = path.rstrip("/") or "/"
    return f"https://{authority}{path}?{parsed.query}"


def validate_source_evidence(
    source_url: str,
    registered_domain: str,
    source_published_at: str,
    retrieved_at: str,
    evidence_sha256: str,
) -> dict:
    """Validate operator-collected provenance; this function never fetches URLs."""
    canonical_url = _normalise_url(source_url)
    expected_host = registered_domain.strip().lower().encode("idna").decode("ascii")
    actual_host = urlsplit(canonical_url).hostname
    if not expected_host or actual_host != expected_host:
        raise NewsroomError("source URL host does not exactly match the reviewed source domain")
    published = _aware(source_published_at, "source_published_at")
    retrieved = _aware(retrieved_at, "retrieved_at")
    if published > retrieved:
        raise NewsroomError("source publication timestamp cannot be later than retrieval time")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", evidence_sha256 or ""):
        raise NewsroomError("evidence_sha256 must be a 64-character SHA-256 hex digest")
    return {
        "source_url": canonical_url,
        "source_published_at": published.isoformat(),
        "retrieved_at": retrieved.isoformat(),
        "evidence_sha256": evidence_sha256.lower(),
    }


def validate_malayalam_script(text: str) -> None:
    """Reject empty scripts and Latin/non-Malayalam alphabetic text.

    This is a Unicode-script gate only. It does not establish meaning,
    factual accuracy, pronunciation, or the language actually spoken in audio.
    """
    if not isinstance(text, str) or not text.strip():
        raise NewsroomError("Malayalam script must be non-empty text")
    letters = [char for char in text if char.isalpha()]
    if not letters:
        raise NewsroomError("Malayalam script must contain letters")
    if any(not (MALAYALAM_START <= ord(char) <= MALAYALAM_END) for char in letters):
        raise NewsroomError("script contains non-Malayalam alphabetic characters")


def estimate_script_duration_seconds(script_ml: str, words_per_minute: int = 120) -> int:
    """Return a rough whitespace-token estimate, never an audio approval."""
    validate_malayalam_script(script_ml)
    if isinstance(words_per_minute, bool) or not isinstance(words_per_minute, int) or not 60 <= words_per_minute <= 220:
        raise NewsroomError("words_per_minute must be an integer between 60 and 220")
    tokens = [token for token in re.split(r"\s+", script_ml.strip()) if token]
    return round(len(tokens) * 60 / words_per_minute)


def find_similar_stories(
    headline: str,
    existing: Iterable[dict],
    threshold: float = 0.72,
) -> list[SimilarityMatch]:
    """Flag likely headline duplicates for human review; never auto-merge stories."""
    if not isinstance(headline, str) or not headline.strip():
        raise NewsroomError("headline must be non-empty text")
    if not 0.0 < threshold <= 1.0:
        raise NewsroomError("threshold must be greater than zero and at most one")
    tokens = set(re.findall(r"[^\W_]+", headline.casefold(), flags=re.UNICODE))
    matches: list[SimilarityMatch] = []
    for item in existing:
        story_id = item.get("story_id")
        other = item.get("headline", "")
        if not isinstance(story_id, str) or not story_id or not isinstance(other, str):
            continue
        other_tokens = set(re.findall(r"[^\W_]+", other.casefold(), flags=re.UNICODE))
        if not tokens or not other_tokens:
            continue
        score = len(tokens & other_tokens) / len(tokens | other_tokens)
        if score >= threshold:
            matches.append(SimilarityMatch(story_id, round(score, 4), "headline_token_jaccard"))
    return sorted(matches, key=lambda match: (-match.score, match.story_id))


def validate_bulletin_slot(start_at: str, end_at: str) -> tuple[datetime, datetime]:
    """Require a 30-minute IST slot boundary and a 10-minute bulletin window."""
    start = _aware(start_at, "start_at")
    end = _aware(end_at, "end_at")
    zone = ZoneInfo(STATION_TIMEZONE)
    local = start.astimezone(zone)
    if local.minute not in (0, 30) or local.second or local.microsecond:
        raise NewsroomError("bulletin must start on an Asia/Kolkata :00 or :30 boundary")
    if end.astimezone(zone) - local != timedelta(seconds=BULLETIN_DURATION_SECONDS):
        raise NewsroomError("bulletin schedule window must be exactly 10 minutes")
    if end <= start:
        raise NewsroomError("bulletin end must be after start")
    return start, end


def parse_ffprobe_report(payload: str, expected_seconds: int = BULLETIN_DURATION_SECONDS,
                         tolerance_seconds: float = 2.0) -> AudioReport:
    """Validate a captured ffprobe JSON report; no network or third-party API."""
    try:
        data = json.loads(payload)
        duration = float(data["format"]["duration"])
        streams = [stream for stream in data["streams"] if stream.get("codec_type") == "audio"]
        stream = streams[0]
        codec = stream["codec_name"]
        sample_rate = int(stream["sample_rate"])
        channels = int(stream["channels"])
    except (TypeError, ValueError, KeyError, IndexError, json.JSONDecodeError) as exc:
        raise NewsroomError("ffprobe report is missing valid audio stream metadata") from exc
    if duration <= 0 or abs(duration - expected_seconds) > tolerance_seconds:
        raise NewsroomError(f"audio duration must be {expected_seconds} seconds ±{tolerance_seconds:g}s")
    if not isinstance(codec, str) or not codec.strip() or sample_rate <= 0 or channels <= 0:
        raise NewsroomError("audio codec, sample rate and channel count must be valid")
    return AudioReport(duration, codec, sample_rate, channels)


def probe_audio(path: str | Path, ffprobe: str = "ffprobe",
                timeout_seconds: int = 20) -> AudioReport:
    """Run local ffprobe against a prepared asset; requires ffprobe on the host."""
    media = Path(path)
    if not media.is_file() or media.stat().st_size <= 0:
        raise NewsroomError("audio asset is missing or empty")
    executable = shutil.which(ffprobe)
    if not executable:
        raise NewsroomError("ffprobe is not installed; audio duration cannot be verified")
    try:
        result = subprocess.run(
            [executable, "-v", "error", "-show_entries",
             "format=duration:stream=codec_type,codec_name,sample_rate,channels",
             "-of", "json", str(media)],
            capture_output=True, text=True, timeout=timeout_seconds, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise NewsroomError("ffprobe timed out") from exc
    if result.returncode != 0:
        raise NewsroomError("ffprobe could not read the audio asset")
    return parse_ffprobe_report(result.stdout)


def choose_news_boundary_action(news_due: bool, news_approved: bool,
                                current_kind: str | None,
                                song_finished: bool = False) -> str:
    """Return a scheduler hint without controlling or interrupting the encoder.

    Approved news outranks an intro. An active song is allowed to finish;
    missed/unapproved news never causes fabricated fallback content.
    """
    if not news_due:
        return "continue_current" if current_kind else "music"
    if not news_approved:
        return "continue_current" if current_kind else "music"
    if current_kind == "music" and not song_finished:
        return "finish_current_song"
    return "play_news"


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
