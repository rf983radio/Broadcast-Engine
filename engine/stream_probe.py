"""Bounded public-stream probe that validates HTTP delivery and MP3 framing."""
from __future__ import annotations

import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def _valid_mp3_frame(data: bytes) -> bool:
    if len(data) < 4:
        return False
    header = int.from_bytes(data[:4], "big")
    if (header >> 21) & 0x7FF != 0x7FF:
        return False
    version = (header >> 19) & 0x3
    layer = (header >> 17) & 0x3
    bitrate = (header >> 12) & 0xF
    sample_rate = (header >> 10) & 0x3
    return version != 1 and layer == 1 and 1 <= bitrate <= 14 and sample_rate != 3


def probe_stream(url: str, *, timeout: float = 8.0, max_bytes: int = 32768) -> dict:
    """Read a bounded sample; never return or persist audio bytes or credentials."""
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("public stream URL must be an HTTP(S) URL without embedded credentials")
    if parsed.fragment:
        raise ValueError("public stream URL must not contain a fragment")
    if not 1 <= max_bytes <= 262144:
        raise ValueError("max_bytes must be between 1 and 262144")
    request = Request(url, headers={"User-Agent": "RF983-Stream-Probe/1.0", "Icy-MetaData": "0"})
    started = time.monotonic()
    try:
        with urlopen(request, timeout=timeout) as response:
            status = int(response.status)
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            sample = response.read(max_bytes)
            elapsed = time.monotonic() - started
            frame_offset = next((i for i in range(max(0, len(sample) - 3))
                                 if _valid_mp3_frame(sample[i:i + 4])), None)
            is_audio_type = content_type in {"audio/mpeg", "audio/mp3", "application/ogg", "audio/ogg"}
            ok = 200 <= status < 300 and bool(sample) and (is_audio_type or frame_offset is not None)
            return {
                "ok": ok,
                "status": status,
                "content_type": content_type or None,
                "bytes_received": len(sample),
                "time_to_sample_ms": round(elapsed * 1000, 1),
                "mp3_frame_detected": frame_offset is not None,
                "mp3_frame_offset": frame_offset,
                "checked_at": time.time(),
                "message": "Stream returned audio bytes." if ok else "Response did not contain a recognised audio sample.",
            }
    except HTTPError as exc:
        return {"ok": False, "status": exc.code, "content_type": exc.headers.get("Content-Type"),
                "bytes_received": 0, "time_to_sample_ms": round((time.monotonic() - started) * 1000, 1),
                "mp3_frame_detected": False, "mp3_frame_offset": None,
                "checked_at": time.time(), "message": "Stream endpoint returned an HTTP error."}
    except (URLError, TimeoutError, OSError) as exc:
        return {"ok": False, "status": None, "content_type": None, "bytes_received": 0,
                "time_to_sample_ms": round((time.monotonic() - started) * 1000, 1),
                "mp3_frame_detected": False, "mp3_frame_offset": None,
                "checked_at": time.time(), "message": f"Stream probe failed: {type(exc).__name__}."}
