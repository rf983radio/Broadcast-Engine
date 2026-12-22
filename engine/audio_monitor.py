"""PCM level and sustained-silence monitoring for decoded playout audio."""
from __future__ import annotations

import math
import struct
import time


def rms_dbfs(pcm: bytes) -> float | None:
    """Return RMS level for signed 16-bit little-endian PCM, or None for no samples.

    An incomplete trailing byte is ignored. The sample count is derived from
    the trimmed buffer exactly once so odd-sized chunks cannot produce a
    negative count or an unpacking-size mismatch.
    """
    usable = pcm[:len(pcm) - (len(pcm) % 2)]
    sample_count = len(usable) // 2
    if sample_count == 0:
        return None
    samples = struct.unpack("<" + "h" * sample_count, usable)
    mean_square = sum(sample * sample for sample in samples) / sample_count
    if mean_square <= 0:
        return -120.0
    return max(-120.0, 20.0 * math.log10(math.sqrt(mean_square) / 32768.0))


class SilenceMonitor:
    """Track continuous low-level audio without treating a single quiet chunk as failure."""
    def __init__(self, threshold_dbfs: float = -55.0, hold_seconds: float = 15.0):
        if not -120.0 <= threshold_dbfs <= 0:
            raise ValueError("threshold_dbfs must be between -120 and 0")
        if hold_seconds <= 0:
            raise ValueError("hold_seconds must be positive")
        self.threshold_dbfs = threshold_dbfs
        self.hold_seconds = hold_seconds
        self._silent_since: float | None = None

    def observe(self, pcm: bytes, *, now: float | None = None) -> dict:
        moment = time.monotonic() if now is None else now
        level = rms_dbfs(pcm)
        if level is None or level <= self.threshold_dbfs:
            if self._silent_since is None:
                self._silent_since = moment
            duration = max(0.0, moment - self._silent_since)
        else:
            self._silent_since = None
            duration = 0.0
        return {
            "audio_level_dbfs": round(level, 1) if level is not None else None,
            "silence_seconds": round(duration, 1),
            "audio_warning": bool(duration >= self.hold_seconds),
        }


class AudioQualityMonitor:
    """Measure decoded PCM peaks and sustained digital clipping."""
    def __init__(self, *, clip_threshold: int = 32760,
                 max_clip_ratio: float = 0.001, hold_seconds: float = 2.0):
        if isinstance(clip_threshold, bool) or not 1 <= clip_threshold <= 32767:
            raise ValueError("clip_threshold must be between 1 and 32767")
        if not 0.0 <= max_clip_ratio < 1.0:
            raise ValueError("max_clip_ratio must be between 0 and 1")
        if hold_seconds <= 0:
            raise ValueError("hold_seconds must be positive")
        self.clip_threshold = clip_threshold
        self.max_clip_ratio = max_clip_ratio
        self.hold_seconds = hold_seconds
        self._clipping_since: float | None = None

    def observe(self, pcm: bytes, *, now: float | None = None) -> dict:
        moment = time.monotonic() if now is None else now
        usable = pcm[:len(pcm) - (len(pcm) % 2)]
        count = len(usable) // 2
        if count == 0:
            return {"peak_dbfs": None, "clipped_samples": 0,
                    "clipping_ratio": 0.0, "clipping_seconds": 0.0,
                    "clipping_warning": False}
        samples = struct.unpack("<" + "h" * count, usable)
        peak = max(abs(sample) for sample in samples)
        clipped = sum(1 for sample in samples if abs(sample) >= self.clip_threshold)
        ratio = clipped / count
        if ratio > self.max_clip_ratio:
            if self._clipping_since is None:
                self._clipping_since = moment
            duration = max(0.0, moment - self._clipping_since)
        else:
            self._clipping_since = None
            duration = 0.0
        peak_dbfs = -120.0 if peak == 0 else 20.0 * math.log10(peak / 32768.0)
        return {
            "peak_dbfs": round(max(-120.0, peak_dbfs), 1),
            "clipped_samples": clipped,
            "clipping_ratio": round(ratio, 6),
            "clipping_seconds": round(duration, 1),
            "clipping_warning": bool(duration >= self.hold_seconds),
        }
