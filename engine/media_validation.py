"""Optional FFprobe-backed media integrity checks for RF983 RADIO.

These checks verify that a catalogued file contains a decodable audio stream.
They do not certify editorial content, loudness, licensing, or live playout.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path
from typing import Any

AUDIO_EXTENSIONS = {".mp3", ".ogg", ".opus", ".flac", ".wav", ".m4a", ".aac"}


def inspect_media(path: str | Path, *, ffprobe: str = "ffprobe",
                  timeout: float = 8.0) -> dict[str, Any]:
    """Inspect one audio file without a shell and return a sanitized result."""
    media = Path(path)
    if not math.isfinite(timeout) or timeout <= 0 or timeout > 60:
        raise ValueError("timeout must be greater than zero and at most 60 seconds")
    if media.suffix.lower() not in AUDIO_EXTENSIONS:
        return {"ok": False, "state": "unsupported", "reason": "unsupported_extension"}
    try:
        resolved = media.resolve(strict=True)
        if not resolved.is_file() or resolved.stat().st_size <= 0:
            return {"ok": False, "state": "invalid", "reason": "missing_or_empty"}
    except OSError:
        return {"ok": False, "state": "invalid", "reason": "missing_or_unreadable"}

    executable = shutil.which(ffprobe)
    if executable is None:
        return {"ok": False, "state": "unavailable", "reason": "ffprobe_not_installed"}
    command = [
        executable, "-v", "error", "-show_entries",
        "stream=codec_type,codec_name,sample_rate,channels:format=duration",
        "-of", "json", str(resolved),
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True,
                                timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return {"ok": False, "state": "invalid", "reason": "probe_timeout"}
    except OSError:
        return {"ok": False, "state": "unavailable", "reason": "probe_execution_failed"}
    if result.returncode != 0:
        return {"ok": False, "state": "invalid", "reason": "decode_probe_failed"}
    try:
        payload = json.loads(result.stdout)
        streams = payload.get("streams")
        if not isinstance(streams, list):
            raise ValueError("missing streams")
        audio = [item for item in streams
                 if isinstance(item, dict) and item.get("codec_type") == "audio"]
        if not audio:
            return {"ok": False, "state": "invalid", "reason": "no_audio_stream"}
        stream = audio[0]
        codec = stream.get("codec_name")
        sample_rate = int(stream.get("sample_rate", 0))
        channels = int(stream.get("channels", 0))
        duration = float(payload.get("format", {}).get("duration", 0))
        if (not isinstance(codec, str) or not codec or sample_rate < 8000
                or sample_rate > 384000 or channels < 1 or channels > 8
                or not math.isfinite(duration) or duration <= 0):
            return {"ok": False, "state": "invalid", "reason": "invalid_audio_properties"}
    except (ValueError, TypeError, AttributeError, json.JSONDecodeError):
        return {"ok": False, "state": "invalid", "reason": "invalid_probe_output"}
    return {"ok": True, "state": "valid", "codec": codec,
            "sample_rate": sample_rate, "channels": channels,
            "duration_seconds": round(duration, 3)}
