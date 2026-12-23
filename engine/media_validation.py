"""Fail-closed audio-file integrity checks for RF983 RADIO.

Metadata inspection is bounded and reads through an opened file descriptor where
/proc/self/fd is available, preventing a final-component symlink swap between
path validation and FFprobe opening. Optional full decode is a preflight check,
not a substitute for the live decoder's runtime error handling.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import stat
import subprocess
from pathlib import Path
from typing import Any

AUDIO_EXTENSIONS = {".mp3", ".ogg", ".opus", ".flac", ".wav", ".m4a", ".aac"}


def _valid_timeout(value: float, field: str, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a finite number")
    value = float(value)
    if not math.isfinite(value) or value <= 0 or value > maximum:
        raise ValueError(f"{field} must be greater than zero and at most {maximum} seconds")
    return value


def _same_file_snapshot(before: os.stat_result, after: os.stat_result) -> bool:
    return (
        before.st_dev == after.st_dev
        and before.st_ino == after.st_ino
        and before.st_size == after.st_size
        and before.st_mtime_ns == after.st_mtime_ns
        and before.st_ctime_ns == after.st_ctime_ns
    )


def inspect_media(
    path: str | Path,
    *,
    ffprobe: str = "ffprobe",
    timeout: float = 8.0,
    expected_duration_seconds: float | None = None,
    duration_tolerance_seconds: float = 2.0,
    full_decode: bool = False,
    ffmpeg: str = "ffmpeg",
    decode_timeout: float = 1200.0,
) -> dict[str, Any]:
    """Inspect one audio asset and optionally decode its complete contents.

    Exactly one audio stream is accepted to avoid silently selecting the wrong
    language/version from a multi-track container. All subprocesses avoid a
    shell, have hard timeouts, and discard raw stderr from returned diagnostics.
    """
    media = Path(path)
    timeout = _valid_timeout(timeout, "timeout", 60.0)
    if (isinstance(duration_tolerance_seconds, bool)
            or not isinstance(duration_tolerance_seconds, (int, float))
            or not math.isfinite(float(duration_tolerance_seconds))
            or float(duration_tolerance_seconds) < 0
            or float(duration_tolerance_seconds) > 300):
        raise ValueError("duration_tolerance_seconds must be between zero and 300 seconds")
    duration_tolerance_seconds = float(duration_tolerance_seconds)
    if full_decode:
        decode_timeout = _valid_timeout(decode_timeout, "decode_timeout", 7200.0)
    if media.suffix.lower() not in AUDIO_EXTENSIONS:
        return {"ok": False, "state": "unsupported", "reason": "unsupported_extension"}
    if not isinstance(full_decode, bool):
        raise ValueError("full_decode must be a boolean")
    if expected_duration_seconds is not None:
        if (isinstance(expected_duration_seconds, bool)
                or not isinstance(expected_duration_seconds, (int, float))
                or not math.isfinite(float(expected_duration_seconds))
                or float(expected_duration_seconds) <= 0):
            raise ValueError("expected_duration_seconds must be a positive finite number")

    fd = None
    try:
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(media, flags)
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size <= 0:
            os.close(fd)
            fd = None
            return {"ok": False, "state": "invalid", "reason": "missing_or_empty"}
    except OSError:
        if fd is not None:
            os.close(fd)
        return {"ok": False, "state": "invalid", "reason": "missing_or_unreadable"}

    try:
        executable = shutil.which(ffprobe)
        if executable is None:
            return {"ok": False, "state": "unavailable", "reason": "ffprobe_not_installed"}

        proc_fd_path = Path(f"/proc/self/fd/{fd}")
        descriptor_input = proc_fd_path.exists()
        input_path = str(proc_fd_path) if descriptor_input else str(media)
        inherited = (fd,) if descriptor_input else ()
        command = [
            executable, "-v", "error", "-show_entries",
            "stream=codec_type,codec_name,sample_rate,channels:format=duration",
            "-of", "json", input_path,
        ]
        try:
            result = subprocess.run(
                command, capture_output=True, text=True, timeout=timeout,
                check=False, pass_fds=inherited,
            )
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
            audio = [
                item for item in streams
                if isinstance(item, dict) and item.get("codec_type") == "audio"
            ]
            if not audio:
                return {"ok": False, "state": "invalid", "reason": "no_audio_stream"}
            if len(audio) != 1:
                return {"ok": False, "state": "invalid", "reason": "ambiguous_audio_streams"}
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

        if expected_duration_seconds is not None and abs(
            duration - float(expected_duration_seconds)
        ) > duration_tolerance_seconds:
            return {
                "ok": False, "state": "invalid",
                "reason": "duration_mismatch",
                "duration_seconds": round(duration, 3),
            }

        if full_decode:
            decoder = shutil.which(ffmpeg)
            if decoder is None:
                return {"ok": False, "state": "unavailable", "reason": "ffmpeg_not_installed"}
            decode_command = [
                decoder, "-nostdin", "-v", "error", "-xerror", "-i", input_path,
                "-map", "0:a:0", "-f", "null", "-",
            ]
            try:
                decoded = subprocess.run(
                    decode_command, capture_output=True, text=True,
                    timeout=decode_timeout, check=False, pass_fds=inherited,
                )
            except subprocess.TimeoutExpired:
                return {"ok": False, "state": "invalid", "reason": "full_decode_timeout"}
            except OSError:
                return {"ok": False, "state": "unavailable", "reason": "full_decode_execution_failed"}
            if decoded.returncode != 0:
                return {"ok": False, "state": "invalid", "reason": "full_decode_failed"}

        after = os.fstat(fd)
        if not _same_file_snapshot(before, after):
            return {"ok": False, "state": "invalid", "reason": "media_changed_during_probe"}

        return {
            "ok": True, "state": "valid", "codec": codec,
            "sample_rate": sample_rate, "channels": channels,
            "duration_seconds": round(duration, 3),
            "full_decode": bool(full_decode),
        }
    finally:
        if fd is not None:
            os.close(fd)
