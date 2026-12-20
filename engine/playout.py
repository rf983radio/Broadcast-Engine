"""Single-output RF983 RADIO playout runtime.

One persistent FFmpeg encoder publishes one Icecast source. Individual media
files are decoded to a common PCM format and fed sequentially to that encoder;
the public source connection is not recreated for each track.
"""
from __future__ import annotations

import fcntl
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from automation import AutomationStore
from playout_status import RuntimeStatus
from runtime_status import RuntimeStatus as RuntimeHeartbeat

SAMPLE_RATE = 44100
CHANNELS = 2
CHUNK_BYTES = 64 * 1024
RUNNING = True


def _stop(_signum, _frame):
    global RUNNING
    RUNNING = False


def validate_source_url(value: str) -> str:
    """Validate an Icecast source URL without exposing its credentials."""
    parsed = urlsplit(value)
    if (parsed.scheme != "icecast" or not parsed.hostname or not parsed.port
            or not parsed.username or not parsed.password or not parsed.path.startswith("/")):
        raise ValueError("RF983_ICECAST_SOURCE_URL must be icecast://source:password@host:port/mount")
    if parsed.query or parsed.fragment:
        raise ValueError("Icecast source URL must not contain query or fragment data")
    return value


def encoder_command(source_url: str, bitrate: str = "128k") -> list[str]:
    validate_source_url(source_url)
    return [
        "ffmpeg", "-hide_banner", "-loglevel", "warning", "-nostdin",
        "-f", "s16le", "-ar", str(SAMPLE_RATE), "-ac", str(CHANNELS),
        "-i", "pipe:0", "-vn", "-codec:a", "libmp3lame", "-b:a", bitrate,
        "-content_type", "audio/mpeg", "-ice_name", "RF983 RADIO",
        "-ice_genre", "Multilingual Radio", "-f", "mp3", source_url,
    ]


def decoder_command(media_path: Path) -> list[str]:
    return [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-re",
        "-i", str(media_path), "-map", "0:a:0", "-vn", "-f", "s16le",
        "-acodec", "pcm_s16le", "-ar", str(SAMPLE_RATE), "-ac", str(CHANNELS),
        "pipe:1",
    ]


class ProcessLock:
    """Linux advisory lock: refuse a second publisher on the same host."""
    def __init__(self, path: Path):
        self.path = path
        self.handle = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+")
        try:
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.handle.close()
            raise RuntimeError("another RF983 playout process already holds the lock")
        self.handle.seek(0)
        self.handle.truncate()
        self.handle.write(str(os.getpid()))
        self.handle.flush()
        return self

    def __exit__(self, *_exc):
        if self.handle:
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            self.handle.close()


def _terminate(process):
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def run(store: AutomationStore, playlist_id: str, source_url: str,
        fallback_path: str | None = None, cooldown_tracks: int = 5,
        retry_seconds: float = 5.0, status_path: str | Path | None = None,
        runtime_status_path: str | Path | None = None) -> None:
    """Run one persistent encoded output and publish both status contracts."""
    global RUNNING
    RUNNING = True
    validate_source_url(source_url)
    if not playlist_id:
        raise ValueError("RF983_DEFAULT_PLAYLIST_ID is required")
    if retry_seconds < 1:
        raise ValueError("retry_seconds must be at least one second")

    # Keep the established /api/live status file and the Part 4 heartbeat
    # separate: each has a deliberately different public/API data contract.
    status = RuntimeStatus(
        Path(status_path) if status_path else store.database.parent / "playout-status.json"
    )
    heartbeat = RuntimeHeartbeat(
        Path(runtime_status_path) if runtime_status_path
        else store.database.parent / "runtime-status.json"
    )
    restart_count = 0

    def publish(state: str, *, item_id: str | None = None,
                title: str | None = None, kind: str | None = None,
                publisher_pid: int | None = None,
                last_error: str | None = None) -> None:
        """Update both snapshots without ever recording source credentials."""
        legacy_state = "recovering" if state == "degraded" else state
        status.update(
            legacy_state, item_id=item_id, title=title, kind=kind,
            error=last_error, restart_count=restart_count,
        )
        heartbeat_state = "degraded" if state == "recovering" else state
        current_item = None
        if item_id is not None or title is not None or kind is not None:
            current_item = {
                "id": str(item_id or ""),
                "kind": str(kind or ""),
                "title": str(title or ""),
            }
        heartbeat.update(
            heartbeat_state, publisher_pid=publisher_pid,
            current_item=current_item, last_error=last_error,
        )

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    encoder = None
    current: dict = {}
    publish("starting")
    try:
        while RUNNING:
            if encoder is None or encoder.poll() is not None:
                _terminate(encoder)
                publish("connecting")
                encoder = subprocess.Popen(
                    encoder_command(source_url), stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, bufsize=0,
                )
                time.sleep(1)
                if encoder.poll() is not None:
                    restart_count += 1
                    publish("degraded", last_error="publisher_start_failed")
                    raise RuntimeError("FFmpeg stream publisher exited during startup")

            decision = store.next_decision(
                playlist_id, __import__("datetime").datetime.now().astimezone(),
                fallback_path=fallback_path, cooldown_tracks=cooldown_tracks,
            )
            if decision is None:
                publish("idle", publisher_pid=encoder.pid if encoder else None)
                time.sleep(retry_seconds)
                continue

            current = {
                "item_id": str(decision.item_id),
                "title": str(decision.title),
                "kind": str(decision.kind),
            }
            publish("buffering", **current, publisher_pid=encoder.pid)

            try:
                media = store.resolve_media(decision.media_path)
            except Exception as exc:
                publish("degraded", **current, publisher_pid=encoder.pid,
                        last_error=f"media unavailable: {type(exc).__name__}")
                print(
                    f"Skipping unavailable media item {decision.item_id}: {type(exc).__name__}",
                    file=sys.stderr,
                )
                time.sleep(0.2)
                continue

            decoder = None
            started_recorded = False
            publish("playing", **current, publisher_pid=encoder.pid)
            last_heartbeat = time.monotonic()
            try:
                decoder = subprocess.Popen(
                    decoder_command(media), stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, bufsize=0,
                )
                while RUNNING:
                    if encoder.poll() is not None:
                        raise RuntimeError("persistent stream publisher stopped")
                    chunk = decoder.stdout.read(CHUNK_BYTES)
                    if not chunk:
                        break
                    encoder.stdin.write(chunk)
                    encoder.stdin.flush()
                    now_mono = time.monotonic()
                    if now_mono - last_heartbeat >= 5.0:
                        publish("playing", **current, publisher_pid=encoder.pid)
                        last_heartbeat = now_mono
                    if not started_recorded and decision.kind == "music":
                        store.record_play(decision.item_id)
                        started_recorded = True

                code = decoder.wait()
                if code != 0:
                    publish("degraded", **current, publisher_pid=encoder.pid,
                            last_error="media_decode_failed")
                    print(
                        f"Media decode failed for item {decision.item_id}; skipping",
                        file=sys.stderr,
                    )
                else:
                    if decision.kind != "music":
                        print(f"Completed {decision.kind}: {decision.title}", file=sys.stderr)
                    else:
                        print(f"Completed music: {decision.title}", file=sys.stderr)
                    publish("idle", publisher_pid=encoder.pid)
            except (BrokenPipeError, OSError, RuntimeError) as exc:
                print(f"Playout output interrupted: {type(exc).__name__}", file=sys.stderr)
                restart_count += 1
                publish("degraded", **current, last_error=f"output_{type(exc).__name__}")
                _terminate(encoder)
                encoder = None
                time.sleep(retry_seconds)
            finally:
                _terminate(decoder)
    finally:
        _terminate(encoder)
        publish("stopped")


def main() -> int:
    data_dir = Path(os.environ.get("RF983_DATA_DIR", Path(__file__).parent / "data"))
    media_root = Path(os.environ.get("RF983_MEDIA_ROOT", Path(__file__).parent / "media"))
    source = os.environ.get("RF983_ICECAST_SOURCE_URL", "")
    playlist = os.environ.get("RF983_DEFAULT_PLAYLIST_ID", "")
    fallback = os.environ.get("RF983_FALLBACK_PATH") or None
    try:
        validate_source_url(source)
        store = AutomationStore(
            os.environ.get("RF983_AUTOMATION_DB", str(data_dir / "automation.sqlite3")),
            media_root,
        )
        lock_path = Path(os.environ.get("RF983_PLAYOUT_LOCK", str(data_dir / "playout.lock")))
        status_path = Path(os.environ.get("RF983_PLAYOUT_STATUS_FILE", str(data_dir / "playout-status.json")))
        runtime_status_path = Path(os.environ.get(
            "RF983_RUNTIME_STATUS_FILE", str(data_dir / "runtime-status.json")
        ))
        with ProcessLock(lock_path):
            run(
                store, playlist, source, fallback,
                status_path=status_path, runtime_status_path=runtime_status_path,
            )
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"RF983 playout cannot start: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
