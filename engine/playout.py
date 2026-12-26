"""Single-output RF983 RADIO playout runtime.

One persistent FFmpeg encoder publishes one Icecast source. Individual media
files are decoded to a common PCM format and fed sequentially to that encoder;
the public source connection is not recreated for each track.
"""
from __future__ import annotations

import fcntl
import os
import signal
import select
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from automation import AutomationStore
from playout_status import RuntimeStatus
from recovery import RestartPolicy, classify_failure
from audio_monitor import SilenceMonitor, AudioQualityMonitor
from icecast_metadata import update_icecast_metadata
from playout_control import consume_command, command_paths
from systemd_notify import SystemdWatchdog
from media_validation import inspect_media

# Reuse the exact private Icecast destination policy enforced by host preflight.
OPS_DIRECTORY = str(Path(__file__).resolve().parents[1] / "ops")
if OPS_DIRECTORY not in sys.path:
    sys.path.insert(0, OPS_DIRECTORY)
from deployment_preflight import _valid_private_service_host

SAMPLE_RATE = 44100
CHANNELS = 2
CHUNK_BYTES = 64 * 1024
PCM_FRAME_BYTES = CHANNELS * 2  # signed 16-bit samples, interleaved stereo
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
    if not _valid_private_service_host(parsed.hostname):
        raise ValueError("Icecast source URL must target an approved private/local service host")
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


class DecoderStallError(RuntimeError):
    """Raised when a decoder stops producing PCM before the stall deadline."""


class DecoderPCMAlignmentError(RuntimeError):
    """Raised when a decoder ends with an incomplete interleaved PCM frame."""


def read_decoder_chunk(decoder, *, stall_timeout: float = 30.0,
                       poll_interval: float = 1.0, on_wait=None) -> bytes:
    """Return only complete stereo PCM frames from the decoder pipe.

    Raw pipe reads may return arbitrary byte counts. Buffer up to the next
    four-byte (two-channel, signed 16-bit) frame boundary and never forward a
    partial frame to the persistent FFmpeg encoder. An incomplete tail at EOF
    is a media-decoder failure, not a publisher failure.
    """
    import math

    if (not math.isfinite(stall_timeout) or stall_timeout <= 0
            or stall_timeout > 3600):
        raise ValueError("stall_timeout must be greater than zero and at most 3600 seconds")
    if (not math.isfinite(poll_interval) or poll_interval <= 0
            or poll_interval > 10):
        raise ValueError("poll_interval must be greater than zero and at most 10 seconds")
    output = getattr(decoder, "stdout", None)
    if output is None:
        raise RuntimeError("media decoder has no stdout pipe")
    pending = bytearray(getattr(decoder, "_rf983_pcm_pending", b""))
    deadline = time.monotonic() + stall_timeout
    while True:
        if on_wait is not None:
            on_wait()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise DecoderStallError("media decoder stopped producing audio")
        try:
            readable, _, _ = select.select([output], [], [], min(poll_interval, remaining))
        except InterruptedError:
            continue
        if not readable:
            if decoder.poll() is not None:
                if pending:
                    raise DecoderPCMAlignmentError(
                        "media decoder exited with an incomplete stereo PCM frame"
                    )
                return b""
            continue
        chunk = output.read(CHUNK_BYTES)
        if not chunk:
            if pending:
                raise DecoderPCMAlignmentError(
                    "media decoder ended with an incomplete stereo PCM frame"
                )
            return b""
        pending.extend(chunk)
        usable = len(pending) - (len(pending) % PCM_FRAME_BYTES)
        if usable:
            result = bytes(pending[:usable])
            del pending[:usable]
            decoder._rf983_pcm_pending = pending
            return result
        decoder._rf983_pcm_pending = pending


class EncoderStallError(RuntimeError):
    """Raised when the persistent encoder stops accepting PCM before the deadline."""


def write_encoder_chunk(encoder, chunk: bytes, *, stall_timeout: float = 30.0,
                        poll_interval: float = 1.0, on_wait=None) -> None:
    """Write a complete PCM chunk without blocking the playout supervisor forever.

    The encoder pipe is switched to nonblocking mode. Partial writes are handled
    explicitly, and bounded writable waits keep systemd watchdog heartbeats alive.
    """
    import math

    if (not math.isfinite(stall_timeout) or stall_timeout <= 0
            or stall_timeout > 3600):
        raise ValueError("stall_timeout must be greater than zero and at most 3600 seconds")
    if (not math.isfinite(poll_interval) or poll_interval <= 0
            or poll_interval > 10):
        raise ValueError("poll_interval must be greater than zero and at most 10 seconds")
    if len(chunk) % PCM_FRAME_BYTES:
        raise ValueError("encoder input must contain complete stereo PCM frames")
    stream = getattr(encoder, "stdin", None)
    if stream is None:
        raise BrokenPipeError("persistent encoder stdin is unavailable")
    fd = stream.fileno()
    os.set_blocking(fd, False)
    view = memoryview(chunk)
    deadline = time.monotonic() + stall_timeout
    while view:
        if encoder.poll() is not None:
            raise BrokenPipeError("persistent stream publisher exited")
        if on_wait is not None:
            on_wait()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise EncoderStallError("persistent encoder stopped accepting audio")
        try:
            _, writable, _ = select.select([], [fd], [], min(poll_interval, remaining))
        except InterruptedError:
            continue
        if not writable:
            continue
        try:
            written = os.write(fd, view)
        except BlockingIOError:
            continue
        if written <= 0:
            raise BrokenPipeError("persistent encoder pipe accepted no data")
        view = view[written:]


class ProcessLock:
    """Secure Linux advisory lock: refuse a second publisher on the same host.

    The lock must live in an RF983-owned, non-group/world-writable directory.
    Open the final component without following symlinks, then verify and
    privatize the inode before acquiring the lock.
    """
    def __init__(self, path: Path):
        self.path = path
        self.handle = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.parent.is_symlink():
            raise RuntimeError("RF983 playout lock directory must not be a symlink")
        parent = self.path.parent.stat()
        if (not self.path.parent.is_dir()
                or parent.st_uid != os.geteuid()
                or parent.st_mode & 0o022):
            raise RuntimeError(
                "RF983 playout lock directory must be operator-owned and not group/world-writable"
            )

        flags = os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW
        fd = os.open(self.path, flags, 0o600)
        try:
            info = os.fstat(fd)
            if (not __import__("stat").S_ISREG(info.st_mode)
                    or info.st_uid != os.geteuid()
                    or info.st_nlink != 1):
                raise RuntimeError(
                    "RF983 playout lock must be a singly-linked regular file owned by the operator"
                )
            os.fchmod(fd, 0o600)
            handle = os.fdopen(fd, "a+", encoding="ascii")
            fd = -1
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                handle.close()
                raise RuntimeError("another RF983 playout process already holds the lock")
            handle.seek(0)
            handle.truncate()
            handle.write(str(os.getpid()))
            handle.flush()
            self.handle = handle
            return self
        finally:
            if fd >= 0:
                os.close(fd)

    def __exit__(self, *_exc):
        if self.handle:
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            self.handle.close()
            self.handle = None


def _watchdog_sleep(seconds: float, watchdog: SystemdWatchdog) -> None:
    """Sleep in short slices so a healthy supervisor keeps systemd informed."""
    deadline = time.monotonic() + max(0.0, seconds)
    while RUNNING and time.monotonic() < deadline:
        watchdog.ping()
        time.sleep(min(1.0, max(0.0, deadline - time.monotonic())))


def _terminate(process):
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def validate_media_for_playout(media_path: Path, *, require_probe: bool = False) -> dict:
    """Reject invalid audio before decoding; optionally require FFprobe availability.

    A missing FFprobe keeps existing minimal installations compatible by default.
    Set RF983_REQUIRE_MEDIA_PROBE=1 to make probe availability a launch requirement.
    Invalid or corrupt media is always rejected when a probe can run.
    """
    result = inspect_media(media_path)
    if result.get("state") == "unavailable":
        return {
            "ok": not require_probe,
            "reason": result.get("reason", "probe_unavailable"),
            "probe_available": False,
        }
    return {
        "ok": bool(result.get("ok")),
        "reason": result.get("reason", "invalid_probe_result"),
        "probe_available": True,
    }


def validate_media_rights_for_playout(database: str | Path, registry_path: str | Path | None,
                                      territory: str = "IN") -> dict:
    """Fail-closed station-wide rights gate backed by the operator rights registry."""
    if not registry_path:
        return {"ok": False, "reason": "rights_registry_not_configured", "errors": 1}
    ops_directory = str(Path(__file__).resolve().parents[1] / "ops")
    if ops_directory not in sys.path:
        sys.path.insert(0, ops_directory)
    try:
        from media_rights import audit_rights
        report = audit_rights(Path(database), Path(registry_path), territory=territory)
    except (ImportError, OSError, ValueError):
        return {"ok": False, "reason": "rights_audit_unavailable", "errors": 1}
    summary = report.get("summary", {})
    return {
        "ok": bool(report.get("ok")),
        "reason": "rights_policy_passed" if report.get("ok") else "rights_policy_failed",
        "errors": int(summary.get("errors", 1 if not report.get("ok") else 0)),
        "warnings": int(summary.get("warnings", 0)),
        "enabled_assets": int(summary.get("enabled_assets", 0)),
    }


def validate_content_governance_for_playout(database: str | Path, media_root: str | Path,
                                              decision, territory: str = "IN") -> dict:
    """Validate the selected asset against Part 5 before decoder handoff."""
    try:
        from content_governance import ContentGovernanceStore
        registry = ContentGovernanceStore(database, media_root, initialize_schema=False)
        result = registry.decision_eligibility(
            decision, territory=territory,
            at=__import__("datetime").datetime.now().astimezone().isoformat(),
        )
    except Exception as exc:
        return {"ok": False, "reason": "content_governance_unavailable",
                "reason_codes": [type(exc).__name__]}
    return {
        "ok": result.eligible,
        "reason": "content_governance_passed" if result.eligible else "content_governance_rejected",
        "reason_codes": list(result.reason_codes),
        "rights_record_id": result.rights_record_id,
    }


def should_preempt_for_news(current_decision, due_items) -> bool:
    """Preempt an intro for due news; let every music item finish naturally.

    Due news remains highest priority in the next-play planner. This in-item
    preemption hook is intentionally narrower: it may stop an intro, but never
    a music/fallback/programme item that could contain an active song. Once the
    current media reaches EOF, the next planner decision can select the due news.
    """
    next_news = next((item for item in due_items if item.kind == "news"), None)
    return bool(next_news is not None and current_decision.kind == "intro")


def should_record_failed_music_attempt(kind: str, output_bytes: int,
                                     preempted: bool = False) -> bool:
    """Keep failed music out of immediate rotation without recording intentional skips."""
    return kind == "music" and not preempted and output_bytes <= 0


def record_failed_music_attempt(store, kind: str, item_id: str,
                                output_bytes: int = 0,
                                preempted: bool = False) -> bool:
    """Put an unplayable music item into the existing rotation cooldown.

    Media resolution and integrity failures happen before the decoder starts;
    recording those failures here prevents a broken first playlist item from
    being selected repeatedly and starving every healthy track behind it.
    """
    if not should_record_failed_music_attempt(kind, output_bytes, preempted):
        return False
    store.record_play(item_id)
    return True


def run(store: AutomationStore, playlist_id: str, source_url: str,
        fallback_path: str | None = None, cooldown_tracks: int = 5,
        retry_seconds: float = 5.0, status_path: str | Path | None = None,
        failover_playlist_id: str | None = None) -> None:
    """Run one persistent encoded output and publish credential-free status."""
    global RUNNING
    RUNNING = True
    validate_source_url(source_url)
    if not playlist_id:
        raise ValueError("RF983_DEFAULT_PLAYLIST_ID is required")
    if retry_seconds < 1:
        raise ValueError("retry_seconds must be at least one second")

    status = RuntimeStatus(status_path) if status_path else None
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    encoder = None
    restart_count = 0
    current = {}
    suppressed_news_ids: set[str] = set()
    restart_policy = RestartPolicy(initial_seconds=retry_seconds, maximum_seconds=60.0)
    watchdog = SystemdWatchdog(interval=10.0)
    if status:
        status.update("starting", restart_count=restart_count)
    # READY means the local supervisor initialized, not that Icecast is reachable.
    # Keep retrying an unavailable source without tripping systemd start timeout.
    watchdog.ready()
    watchdog.ping(force=True)
    try:
        while RUNNING:
            if encoder is None or encoder.poll() is not None:
                _terminate(encoder)
                if status:
                    status.update("connecting", restart_count=restart_count)
                try:
                    encoder = subprocess.Popen(
                        encoder_command(source_url), stdin=subprocess.PIPE,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, bufsize=0,
                    )
                    time.sleep(1)
                    if encoder.poll() is not None:
                        raise RuntimeError("publisher exited during startup")
                    watchdog.ping(force=True)
                except (OSError, RuntimeError) as exc:
                    restart_count += 1
                    if status:
                        status.update("recovering",
                                      error=classify_failure("publisher_start", exc),
                                      restart_count=restart_count)
                    delay = restart_policy.next_delay()
                    print(f"Publisher startup failed; retrying in {delay:.1f}s", file=sys.stderr)
                    _terminate(encoder)
                    encoder = None
                    _watchdog_sleep(delay, watchdog)
                    continue
            watchdog.ping()
            decision_at = __import__("datetime").datetime.now().astimezone()
            due_for_decision = store.due_items(decision_at)
            active_news_ids = {item.id for item in due_for_decision if item.kind == "news"}
            suppressed_news_ids.intersection_update(active_news_ids)
            decision = store.next_decision(
                playlist_id, decision_at,
                fallback_path=fallback_path, cooldown_tracks=cooldown_tracks,
                failover_playlist_id=failover_playlist_id,
                exclude_news_ids=suppressed_news_ids,
            )
            # News is absolute priority; intro takes the next slot before music.
            if decision is None or decision.kind != "news":
                intro_path = os.environ.get("RF983_INTRO_MEDIA_PATH", "").strip()
                try:
                    intro_decision = store.intro_decision(
                        decision_at, intro_path, exclude_news_ids=suppressed_news_ids
                    )
                except Exception as exc:
                    print(f"RF983 intro unavailable; retaining normal playout: {type(exc).__name__}", file=sys.stderr)
                    intro_decision = None
                if intro_decision is not None:
                    decision = intro_decision
            if decision is None:
                if status:
                    status.update("idle", restart_count=restart_count)
                _watchdog_sleep(retry_seconds, watchdog)
                continue
            require_rights = os.environ.get("RF983_REQUIRE_MEDIA_RIGHTS", "").strip().lower() in {"1", "true", "yes", "on"}
            if require_rights:
                rights_check = validate_media_rights_for_playout(
                    store.database,
                    os.environ.get("RF983_MEDIA_RIGHTS_REGISTRY", "").strip(),
                    os.environ.get("RF983_MEDIA_RIGHTS_TERRITORY", "IN").strip().upper(),
                )
                if not rights_check["ok"]:
                    if status:
                        status.update("recovering", item_id=decision.item_id,
                                      title=decision.title, kind=decision.kind,
                                      error=rights_check["reason"],
                                      rights_errors=rights_check["errors"],
                                      restart_count=restart_count)
                    print("Playout blocked by media-rights policy; no media will be broadcast until the registry passes.", file=sys.stderr)
                    _watchdog_sleep(max(retry_seconds, 5.0), watchdog)
                    continue
            require_content_governance = (
                decision.kind == "news"
                or os.environ.get("RF983_REQUIRE_CONTENT_GOVERNANCE", "").strip().lower()
                in {"1", "true", "yes", "on"}
            )
            if require_content_governance:
                content_check = validate_content_governance_for_playout(
                    store.database,
                    os.environ.get("RF983_MEDIA_ROOT", str(store.media_root)),
                    decision,
                    os.environ.get("RF983_MEDIA_RIGHTS_TERRITORY", "IN").strip().upper(),
                )
                if not content_check["ok"]:
                    if decision.kind == "news":
                        # Suppress this ineligible bulletin for the remainder of its due window,
                        # then resume the normal music path.
                        suppressed_news_ids.add(decision.item_id)
                        if status:
                            status.update("idle", item_id=decision.item_id,
                                          title=decision.title, kind=decision.kind,
                                          error=content_check["reason"],
                                          content_policy_reasons=content_check["reason_codes"],
                                          restart_count=restart_count)
                        print("Skipping ineligible Malayalam bulletin; continuing normal music rotation.", file=sys.stderr)
                        continue
                    if status:
                        status.update("recovering", item_id=decision.item_id,
                                      title=decision.title, kind=decision.kind,
                                      error=content_check["reason"],
                                      content_policy_reasons=content_check["reason_codes"],
                                      restart_count=restart_count)
                    print("Playout blocked by Part 5 content-governance policy; no media will be decoded until approval passes.", file=sys.stderr)
                    _watchdog_sleep(max(retry_seconds, 5.0), watchdog)
                    continue
            try:
                media = store.resolve_media(decision.media_path)
            except Exception as exc:
                if status:
                    status.update("recovering", item_id=decision.item_id,
                                  title=decision.title, kind=decision.kind,
                                  error=f"media_{type(exc).__name__}",
                                  restart_count=restart_count)
                print(f"Skipping unavailable media item {decision.item_id}: {type(exc).__name__}", file=sys.stderr)
                record_failed_music_attempt(store, decision.kind, decision.item_id)
                if decision.kind == "news":
                    store.record_news_failure(decision.item_id, f"media_{type(exc).__name__}")
                watchdog.ping()
                time.sleep(0.2)
                continue

            require_media_probe = os.environ.get("RF983_REQUIRE_MEDIA_PROBE", "").strip().lower() in {"1", "true", "yes", "on"}
            media_check = validate_media_for_playout(media, require_probe=require_media_probe)
            if not media_check["ok"]:
                reason = str(media_check["reason"] or "invalid_media")
                if status:
                    status.update("recovering", item_id=decision.item_id,
                                  title=decision.title, kind=decision.kind,
                                  error=f"media_probe_{reason}",
                                  restart_count=restart_count)
                print(f"Skipping media item {decision.item_id}: integrity check {reason}", file=sys.stderr)
                record_failed_music_attempt(store, decision.kind, decision.item_id)
                if decision.kind == "news":
                    store.record_news_failure(decision.item_id, f"media_probe_{reason}")
                watchdog.ping()
                time.sleep(0.2)
                continue

            decoder = None
            started_recorded = False
            decoder_output_bytes = 0
            preempted = False
            decoder_stalled = False
            decoder_pcm_invalid = False
            artist = ""
            language = "ml" if decision.kind == "news" else None
            if decision.kind == "music":
                track = next((item for item in store.list_tracks(enabled_only=False)
                              if item.id == decision.item_id), None)
                if track:
                    artist, language = track.artist, track.language
            due = store.due_items(__import__("datetime").datetime.now().astimezone())
            programme = next((item.title for item in due if item.kind == "programme"), None)
            current = {"item_id": decision.item_id, "title": decision.title,
                       "kind": decision.kind, "decision_reason": decision.reason,
                       "artist": artist or None, "language": language,
                       "programme": programme,
                       "started_at": __import__("datetime").datetime.now().astimezone().isoformat()}
            admin_user = os.environ.get("RF983_ICECAST_ADMIN_USER", "")
            admin_password = os.environ.get("RF983_ICECAST_ADMIN_PASSWORD", "")
            if admin_user and admin_password:
                try:
                    result = update_icecast_metadata(source_url, admin_user, admin_password,
                                                     decision.title, artist)
                    if not result["ok"]:
                        print(result["message"], file=sys.stderr)
                except (ValueError, OSError) as exc:
                    print(f"Icecast metadata update skipped: {type(exc).__name__}", file=sys.stderr)
            last_status_update = time.monotonic()
            last_news_preemption_check = last_status_update
            silence_monitor = SilenceMonitor(
                threshold_dbfs=float(os.environ.get("RF983_SILENCE_THRESHOLD_DBFS", "-55")),
                hold_seconds=float(os.environ.get("RF983_SILENCE_HOLD_SECONDS", "15")),
            )
            audio_quality = AudioQualityMonitor(
                clip_threshold=int(os.environ.get("RF983_CLIP_THRESHOLD", "32760")),
                max_clip_ratio=float(os.environ.get("RF983_CLIP_RATIO", "0.001")),
                hold_seconds=float(os.environ.get("RF983_CLIP_HOLD_SECONDS", "2")),
            )
            audio_metrics = {
                "audio_level_dbfs": None, "silence_seconds": 0.0, "audio_warning": False,
                "peak_dbfs": None, "clipped_samples": 0, "clipping_ratio": 0.0,
                "clipping_seconds": 0.0, "clipping_warning": False,
            }
            if status:
                status.update("playing", **current, restart_count=restart_count, **audio_metrics)
            try:
                decoder = subprocess.Popen(
                    decoder_command(media), stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, bufsize=0,
                )
                while RUNNING:
                    watchdog.ping()
                    if encoder.poll() is not None:
                        raise RuntimeError("persistent stream publisher stopped")
                    stall_timeout = float(os.environ.get(
                        "RF983_DECODER_STALL_TIMEOUT_SECONDS", "30"
                    ))
                    try:
                        chunk = read_decoder_chunk(
                            decoder, stall_timeout=stall_timeout,
                            on_wait=watchdog.ping,
                        )
                    except DecoderStallError:
                        decoder_stalled = True
                        _terminate(decoder)
                        break
                    except DecoderPCMAlignmentError:
                        decoder_pcm_invalid = True
                        _terminate(decoder)
                        break
                    if not chunk:
                        break
                    # A newly due bulletin may take over an intro, but never a
                    # song. The chunk has not reached the encoder yet, so this
                    # transition cannot truncate already-published music audio.
                    if (decision.kind == "intro"
                            and time.monotonic() - last_news_preemption_check >= 1.0):
                        last_news_preemption_check = time.monotonic()
                        newly_due = [
                            item for item in store.due_items(
                                __import__("datetime").datetime.now().astimezone()
                            )
                            if not (item.kind == "news" and item.id in suppressed_news_ids)
                        ]
                        if should_preempt_for_news(decision, newly_due):
                            preempted = True
                            _terminate(decoder)
                            break
                    decoder_output_bytes += len(chunk)
                    command_file, result_file = command_paths(status.path if status else None)
                    if consume_command(current_item_id=decision.item_id, command_path=command_file, result_path=result_file):
                        preempted = True
                        print(f"Skipping current item {decision.item_id} on operator command", file=sys.stderr)
                        _terminate(decoder)
                        break
                    encoder_timeout = float(os.environ.get(
                        "RF983_ENCODER_STALL_TIMEOUT_SECONDS", "30"
                    ))
                    write_encoder_chunk(
                        encoder, chunk, stall_timeout=encoder_timeout,
                        on_wait=watchdog.ping,
                    )
                    audio_metrics = silence_monitor.observe(chunk)
                    audio_metrics.update(audio_quality.observe(chunk))
                    if status and time.monotonic() - last_status_update >= 5:
                        status.update("playing", **current, restart_count=restart_count, **audio_metrics)
                        last_status_update = time.monotonic()
                    if not started_recorded and decision.kind == "music":
                        store.record_play(decision.item_id)
                        started_recorded = True
                    # Scheduling changes are applied only after this media item
                    # reaches EOF; no news event may truncate an active song.
                code = decoder.wait()
                news_decode_failed = (
                    decision.kind == "news"
                    and (code != 0 or decoder_stalled or decoder_pcm_invalid
                         or decoder_output_bytes <= 0 or preempted)
                )
                if decision.kind == "news":
                    if news_decode_failed:
                        reason = ("operator_skipped" if preempted else
                                  "media_pcm_frame_alignment_failed" if decoder_pcm_invalid else
                                  "media_decoder_stalled" if decoder_stalled else
                                  "media_decode_failed" if code != 0 else
                                  "media_no_audio_output")
                        store.record_news_failure(decision.item_id, reason)
                    else:
                        store.record_news_completion(decision.item_id)
                if decision.kind == "intro" and code == 0 and not preempted:
                    store.record_intro_slot(decision.item_id)
                if should_record_failed_music_attempt(
                    decision.kind, decoder_output_bytes, preempted
                ):
                    # A corrupt/empty item must not be selected on every loop.
                    # Put it into the existing rotation cooldown, but do not
                    # record operator/news preemptions as completed plays.
                    store.record_play(decision.item_id)
                    reason = ("media_pcm_frame_alignment_failed" if decoder_pcm_invalid else
                              "media_decoder_stalled" if decoder_stalled else
                              "media_decode_failed" if code != 0 else "media_no_audio_output")
                    if status:
                        status.update("recovering", **current, error=reason,
                                      restart_count=restart_count)
                    print(f"Skipping failed music item {decision.item_id}: {reason}", file=sys.stderr)
                if preempted:
                    restart_policy.reset()
                elif decoder_stalled:
                    if status:
                        status.update("recovering", **current,
                                      error="media_decoder_stalled",
                                      restart_count=restart_count)
                    print(f"Media decoder stalled for item {decision.item_id}; skipping", file=sys.stderr)
                elif decoder_pcm_invalid:
                    if status:
                        status.update("recovering", **current,
                                      error="media_pcm_frame_alignment_failed",
                                      restart_count=restart_count)
                    print(f"Media decoder emitted an incomplete PCM frame for item {decision.item_id}; skipping", file=sys.stderr)
                elif code != 0:
                    if status:
                        status.update("recovering", **current,
                                      error="media_decode_failed",
                                      restart_count=restart_count)
                    print(f"Media decode failed for item {decision.item_id}; skipping", file=sys.stderr)
                elif decision.kind != "music":
                    restart_policy.reset()
                    print(f"Completed {decision.kind}: {decision.title}", file=sys.stderr)
                else:
                    restart_policy.reset()
                    print(f"Completed music: {decision.title}", file=sys.stderr)
            except (BrokenPipeError, OSError, RuntimeError) as exc:
                print(f"Playout output interrupted: {type(exc).__name__}", file=sys.stderr)
                restart_count += 1
                reason = classify_failure("publisher_runtime", exc)
                if status:
                    status.update("recovering", **current,
                                  error=reason, restart_count=restart_count)
                _terminate(encoder)
                encoder = None
                delay = restart_policy.next_delay()
                print(f"Publisher recovery scheduled in {delay:.1f}s ({reason})", file=sys.stderr)
                _watchdog_sleep(delay, watchdog)
            finally:
                _terminate(decoder)
    finally:
        _terminate(encoder)
        if status:
            status.update("stopped", restart_count=restart_count)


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
        with ProcessLock(lock_path):
            run(
                store, playlist, source, fallback, status_path=status_path,
                failover_playlist_id=os.environ.get("RF983_FAILOVER_PLAYLIST_ID") or None,
            )
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"RF983 playout cannot start: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
