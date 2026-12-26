import io
import json
import sqlite3
import tempfile
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playout import (decoder_command, encoder_command, validate_source_url, ProcessLock,
                     validate_media_for_playout, should_record_failed_music_attempt,
                     read_decoder_chunk, DecoderStallError,
                     record_failed_music_attempt, validate_media_rights_for_playout,
                     validate_content_governance_for_playout)


class ContentGovernancePlayoutGateTests(unittest.TestCase):
    def test_gate_rejects_unregistered_selected_asset(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            media = root / "media"
            media.mkdir()
            (media / "song.mp3").write_bytes(b"synthetic")
            from content_governance import ContentGovernanceStore
            ContentGovernanceStore(root / "state.sqlite3", media)
            result = validate_content_governance_for_playout(
                root / "state.sqlite3", media,
                SimpleNamespace(kind="music", item_id="missing", media_path="song.mp3"),
            )
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "content_governance_rejected")

    def test_gate_fails_closed_when_registry_cannot_be_opened(self):
        from types import SimpleNamespace
        result = validate_content_governance_for_playout(
            "/proc/rf983-denied/state.sqlite3", "/proc/rf983-denied/media",
            SimpleNamespace(kind="music", item_id="track-1", media_path="song.mp3"),
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "content_governance_unavailable")


class PlayoutCommandTests(unittest.TestCase):
    def test_process_lock_prevents_two_local_publishers(self):
        with tempfile.TemporaryDirectory() as directory:
            lock_path = Path(directory) / "playout.lock"
            with ProcessLock(lock_path):
                with self.assertRaises(RuntimeError):
                    with ProcessLock(lock_path):
                        self.fail("second publisher unexpectedly acquired the lock")
            # A clean shutdown releases the lock for a controlled restart.
            with ProcessLock(lock_path):
                self.assertTrue(lock_path.is_file())

    def test_process_lock_rejects_symlink_without_touching_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "important.txt"
            target.write_text("do not modify", encoding="utf-8")
            lock_path = root / "playout.lock"
            lock_path.symlink_to(target)
            with self.assertRaises(OSError):
                with ProcessLock(lock_path):
                    self.fail("symlink lock unexpectedly opened")
            self.assertEqual(target.read_text(encoding="utf-8"), "do not modify")

    def test_process_lock_rejects_hard_linked_lock_inode(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original = root / "original"
            original.write_text("unrelated data", encoding="utf-8")
            lock_path = root / "playout.lock"
            import os
            os.link(original, lock_path)
            with self.assertRaisesRegex(RuntimeError, "singly-linked regular file"):
                with ProcessLock(lock_path):
                    self.fail("hard-linked lock unexpectedly accepted")
            self.assertEqual(original.read_text(encoding="utf-8"), "unrelated data")

    def test_process_lock_restricts_existing_lock_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            lock_path = Path(directory) / "playout.lock"
            lock_path.write_text("old pid", encoding="ascii")
            lock_path.chmod(0o644)
            with ProcessLock(lock_path):
                self.assertEqual(lock_path.stat().st_mode & 0o777, 0o600)

    def test_process_lock_rejects_group_writable_lock_directory(self):
        import os
        if not hasattr(os, "geteuid"):
            self.skipTest("POSIX ownership checks are required")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.chmod(0o770)
            try:
                with self.assertRaisesRegex(RuntimeError, "not group/world-writable"):
                    with ProcessLock(root / "playout.lock"):
                        self.fail("unsafe lock directory unexpectedly accepted")
            finally:
                root.chmod(0o700)

    def test_encoder_is_one_icecast_mp3_output(self):
        url = "icecast://source:secret@icecast.rf983.internal:8000/live"
        command = encoder_command(url)
        self.assertEqual(command[-3:], ["-f", "mp3", url])
        self.assertIn("pipe:0", command)
        self.assertIn("128k", command)

    def test_encoder_rejects_public_and_cloud_metadata_destinations(self):
        for host in ("example.com", "169.254.169.254", "100.100.100.200",
                     "metadata.google.internal", "instance-data.ec2.internal"):
            value = f"icecast://source:secret@{host}:8000/live"
            with self.subTest(host=host), self.assertRaises(ValueError):
                encoder_command(value)

    def test_encoder_accepts_private_service_destination(self):
        command = encoder_command("icecast://source:secret@icecast.rf983.internal:8000/live")
        self.assertEqual(command[-1], "icecast://source:secret@icecast.rf983.internal:8000/live")

    def test_encoder_rejects_ipv6_link_local_and_metadata_destinations(self):
        for host in ("[fe80::1]", "[fd00:ec2::254]"):
            value = f"icecast://source:secret@{host}:8000/live"
            with self.subTest(host=host), self.assertRaises(ValueError):
                encoder_command(value)

    def test_encoder_rejects_non_icecast_and_missing_credentials(self):
        for value in ("https://example.test/live", "icecast://example.test:8000/live",
                      "icecast://source:pass@example.test/live"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                encoder_command(value)

    def test_decoder_emits_fixed_pcm_for_persistent_encoder(self):
        command = decoder_command(Path("/media/song.mp3"))
        self.assertIn("s16le", command)
        self.assertIn("44100", command)
        self.assertIn("pipe:1", command)
        self.assertIn("-re", command)

    def test_url_query_and_fragment_rejected(self):
        with self.assertRaises(ValueError):
            validate_source_url("icecast://source:pass@example.test:8000/live?token=x")

    @patch("playout.inspect_media", return_value={"ok": True, "state": "valid"})
    def test_valid_media_passes_runtime_gate(self, probe):
        result = validate_media_for_playout(Path("/media/song.mp3"))
        self.assertTrue(result["ok"])
        self.assertTrue(result["probe_available"])
        probe.assert_called_once()

    @patch("playout.inspect_media", return_value={
        "ok": False, "state": "invalid", "reason": "decode_probe_failed"
    })
    def test_corrupt_media_is_always_rejected(self, _probe):
        result = validate_media_for_playout(Path("/media/broken.mp3"))
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "decode_probe_failed")

    @patch("playout.inspect_media", return_value={
        "ok": False, "state": "unavailable", "reason": "ffprobe_not_installed"
    })
    def test_missing_probe_is_compatible_by_default(self, _probe):
        result = validate_media_for_playout(Path("/media/song.mp3"))
        self.assertTrue(result["ok"])
        self.assertFalse(result["probe_available"])

    @patch("playout.inspect_media", return_value={
        "ok": False, "state": "unavailable", "reason": "ffprobe_not_installed"
    })
    def test_strict_mode_rejects_unavailable_probe(self, _probe):
        result = validate_media_for_playout(Path("/media/song.mp3"), require_probe=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "ffprobe_not_installed")

    def test_decoder_read_returns_pcm_when_pipe_is_ready(self):
        class Decoder:
            stdout = io.BytesIO(b"pcm-data")
            def poll(self):
                return None

        with patch("playout.select.select", return_value=([Decoder.stdout], [], [])):
            self.assertEqual(read_decoder_chunk(Decoder()), b"pcm-data")

    def test_decoder_buffers_arbitrary_pipe_reads_to_complete_stereo_frames(self):
        class Output:
            def __init__(self):
                self.parts = [bytes([1]), bytes([2, 3, 4]), bytes([5, 6]), bytes([7, 8])]
            def read(self, _size):
                return self.parts.pop(0) if self.parts else b""
        class Decoder:
            stdout = Output()
            def poll(self): return None

        with patch("playout.select.select", return_value=([Decoder.stdout], [], [])):
            decoder = Decoder()
            first = read_decoder_chunk(decoder)
            second = read_decoder_chunk(decoder)
        self.assertEqual(first, bytes([1, 2, 3, 4]))
        self.assertEqual(second, bytes([5, 6, 7, 8]))
        self.assertEqual(len(first) % 4, 0)
        self.assertEqual(len(second) % 4, 0)

    def test_decoder_rejects_incomplete_stereo_frame_at_eof(self):
        from playout import DecoderPCMAlignmentError
        class Output:
            def __init__(self): self.parts = [bytes([1, 2]), b""]
            def read(self, _size): return self.parts.pop(0)
        class Decoder:
            stdout = Output()
            def poll(self): return None

        with patch("playout.select.select", return_value=([Decoder.stdout], [], [])):
            with self.assertRaises(DecoderPCMAlignmentError):
                read_decoder_chunk(Decoder())

    def test_decoder_stall_raises_after_bounded_wait(self):
        class Decoder:
            stdout = io.BytesIO(b"")
            def poll(self):
                return None

        with (patch("playout.select.select", return_value=([], [], [])),
              patch("playout.time.monotonic", side_effect=[0.0, 0.5, 1.0])):
            with self.assertRaises(DecoderStallError):
                read_decoder_chunk(Decoder(), stall_timeout=0.75, poll_interval=0.5)

    def test_decoder_eof_returns_empty_bytes(self):
        class Decoder:
            stdout = io.BytesIO(b"")
            def poll(self):
                return 0

        with patch("playout.select.select", return_value=([], [], [])):
            self.assertEqual(read_decoder_chunk(Decoder()), b"")

    def test_decoder_wait_keeps_supervisor_heartbeat_alive(self):
        class Decoder:
            stdout = io.BytesIO(b"ready")
            def poll(self):
                return None

        heartbeat = unittest.mock.Mock()
        with patch("playout.select.select", return_value=([], [], [])) as wait:
            # The process exits after the first bounded wait.
            Decoder.poll = lambda self: 0
            self.assertEqual(read_decoder_chunk(Decoder(), on_wait=heartbeat), b"")
        heartbeat.assert_called_once()
        wait.assert_called_once()

    def test_decoder_stall_configuration_bounds_are_validated(self):
        class Decoder:
            stdout = io.BytesIO(b"")
            def poll(self):
                return 0

        for timeout in (0, -1, 3601, float("inf")):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                read_decoder_chunk(Decoder(), stall_timeout=timeout)


    def test_encoder_pipe_handles_partial_nonblocking_writes(self):
        from playout import write_encoder_chunk
        class Stream:
            def fileno(self): return 42
        class Encoder:
            stdin = Stream()
            def poll(self): return None
        writes = []
        def write(fd, data):
            writes.append(bytes(data))
            return min(2, len(data))
        with (patch("playout.os.set_blocking") as nonblocking,
              patch("playout.select.select", return_value=([], [42], [])),
              patch("playout.os.write", side_effect=write)):
            write_encoder_chunk(Encoder(), b"abcdefgh")
        nonblocking.assert_called_once_with(42, False)
        self.assertEqual(writes, [b"abcdefgh", b"cdefgh", b"efgh", b"gh"])

    def test_encoder_pipe_stall_is_bounded_and_keeps_heartbeat_alive(self):
        from playout import write_encoder_chunk, EncoderStallError
        class Stream:
            def fileno(self): return 43
        class Encoder:
            stdin = Stream()
            def poll(self): return None
        heartbeat = unittest.mock.Mock()
        with (patch("playout.os.set_blocking"),
              patch("playout.select.select", return_value=([], [], [])),
              patch("playout.time.monotonic", side_effect=[0.0, 0.5, 1.0])):
            with self.assertRaises(EncoderStallError):
                write_encoder_chunk(Encoder(), b"pcmx", stall_timeout=0.75,
                                    poll_interval=0.5, on_wait=heartbeat)
        self.assertEqual(heartbeat.call_count, 2)

    def test_encoder_rejects_incomplete_stereo_pcm_frames(self):
        from playout import write_encoder_chunk
        class Stream:
            def fileno(self): return 46
        class Encoder:
            stdin = Stream()
            def poll(self): return None
        with patch("playout.os.set_blocking") as set_blocking:
            with self.assertRaisesRegex(ValueError, "complete stereo PCM frames"):
                write_encoder_chunk(Encoder(), bytes([1, 2, 3]))
        set_blocking.assert_not_called()

    def test_encoder_exit_is_reported_without_waiting_for_timeout(self):
        from playout import write_encoder_chunk
        class Stream:
            def fileno(self): return 44
        class Encoder:
            stdin = Stream()
            def poll(self): return 1
        with patch("playout.os.set_blocking"):
            with self.assertRaises(BrokenPipeError):
                write_encoder_chunk(Encoder(), b"pcmx")

    def test_encoder_stall_configuration_bounds_are_validated(self):
        from playout import write_encoder_chunk
        class Stream:
            def fileno(self): return 45
        class Encoder:
            stdin = Stream()
            def poll(self): return None
        for timeout in (0, -1, 3601, float("inf")):
            with self.subTest(timeout=timeout), patch("playout.os.set_blocking"):
                with self.assertRaises(ValueError):
                    write_encoder_chunk(Encoder(), b"pcm", stall_timeout=timeout)

    def test_due_news_does_not_interrupt_an_active_song(self):
        from types import SimpleNamespace
        from playout import should_preempt_for_news

        current = SimpleNamespace(kind="music", item_id="track-1")
        due = [SimpleNamespace(kind="news", id="bulletin-1")]
        self.assertFalse(should_preempt_for_news(current, due))

    def test_due_news_does_not_interrupt_fallback_audio(self):
        from types import SimpleNamespace
        from playout import should_preempt_for_news

        current = SimpleNamespace(kind="fallback", item_id="fallback")
        due = [SimpleNamespace(kind="news", id="bulletin-1")]
        self.assertFalse(should_preempt_for_news(current, due))

    def test_due_news_preempts_an_intro(self):
        from types import SimpleNamespace
        from playout import should_preempt_for_news

        current = SimpleNamespace(kind="intro", item_id="intro-1")
        due = [SimpleNamespace(kind="news", id="bulletin-1")]
        self.assertTrue(should_preempt_for_news(current, due))

    def test_due_news_does_not_interrupt_programme_media(self):
        from types import SimpleNamespace
        from playout import should_preempt_for_news

        current = SimpleNamespace(kind="programme", item_id="programme-1")
        due = [SimpleNamespace(kind="news", id="bulletin-1")]
        self.assertFalse(should_preempt_for_news(current, due))

    def test_current_news_is_not_restarted_by_its_own_schedule(self):
        from types import SimpleNamespace
        from playout import should_preempt_for_news

        current = SimpleNamespace(kind="news", item_id="bulletin-1")
        due = [SimpleNamespace(kind="news", id="bulletin-1")]
        self.assertFalse(should_preempt_for_news(current, due))

    def test_no_due_news_does_not_preempt(self):
        from types import SimpleNamespace
        from playout import should_preempt_for_news

        current = SimpleNamespace(kind="intro", item_id="intro-1")
        due = [SimpleNamespace(kind="programme", id="programme-1")]
        self.assertFalse(should_preempt_for_news(current, due))

    def test_failed_music_decode_is_recorded_for_rotation_cooldown(self):
        self.assertTrue(should_record_failed_music_attempt("music", 0))
        self.assertFalse(should_record_failed_music_attempt("music", 4096))

    def test_intentional_preemption_is_not_recorded_as_failed_music(self):
        self.assertFalse(should_record_failed_music_attempt("music", 0, True))

    def test_non_music_failures_do_not_enter_music_history(self):
        self.assertFalse(should_record_failed_music_attempt("news", 0))
        self.assertFalse(should_record_failed_music_attempt("fallback", 0))

    def test_unplayable_music_is_recorded_for_rotation_cooldown(self):
        store = unittest.mock.Mock()
        self.assertTrue(record_failed_music_attempt(store, "music", "broken-track"))
        store.record_play.assert_called_once_with("broken-track")

    def test_unplayable_news_and_preemptions_are_not_recorded_as_music_failures(self):
        store = unittest.mock.Mock()
        self.assertFalse(record_failed_music_attempt(store, "news", "bulletin"))
        self.assertFalse(record_failed_music_attempt(
            store, "music", "preempted-track", preempted=True
        ))
        store.record_play.assert_not_called()

    def test_new_bulletin_does_not_interrupt_current_bulletin(self):
        from types import SimpleNamespace
        from playout import should_preempt_for_news

        current = SimpleNamespace(kind="news", item_id="bulletin-1")
        due = [SimpleNamespace(kind="news", id="bulletin-2")]
        self.assertFalse(should_preempt_for_news(current, due))


    def test_new_bulletin_waits_for_current_bulletin_boundary(self):
        from types import SimpleNamespace
        from playout import should_preempt_for_news

        current = SimpleNamespace(kind="news", item_id="bulletin-1")
        due = [SimpleNamespace(kind="news", id="bulletin-2")]
        self.assertFalse(should_preempt_for_news(current, due))


class PlayoutRightsPolicyTests(unittest.TestCase):
    def test_rights_gate_fails_when_registry_is_not_configured(self):
        result = validate_media_rights_for_playout("/tmp/automation.sqlite3", "")
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "rights_registry_not_configured")

    def test_rights_gate_blocks_missing_rights_record(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "automation.sqlite3"
            registry = root / "rights.json"
            with sqlite3.connect(database) as db:
                db.executescript("""
                    CREATE TABLE tracks(id TEXT, path TEXT, enabled INTEGER);
                    CREATE TABLE news(id TEXT, media_path TEXT, enabled INTEGER);
                    INSERT INTO tracks VALUES('track-1', 'music/song.mp3', 1);
                """)
            registry.write_text(json.dumps({"schema_version": 1, "assets": []}), encoding="utf-8")
            result = validate_media_rights_for_playout(database, registry)
            self.assertFalse(result["ok"])
            self.assertEqual(result["reason"], "rights_policy_failed")
            self.assertGreater(result["errors"], 0)

    def test_rights_gate_allows_current_india_broadcast_permission(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "automation.sqlite3"
            registry = root / "rights.json"
            with sqlite3.connect(database) as db:
                db.executescript("""
                    CREATE TABLE tracks(id TEXT, path TEXT, enabled INTEGER);
                    CREATE TABLE news(id TEXT, media_path TEXT, enabled INTEGER);
                    INSERT INTO tracks VALUES('track-1', 'music/song.mp3', 1);
                """)
            entry = {
                "path": "music/song.mp3", "rights_holder": "Verified rights holder",
                "licence_id": "LIC-1", "evidence_ref": "private/LIC-1.pdf",
                "status": "active", "valid_from": "2026-01-01",
                "valid_until": "2027-12-31", "permitted_uses": ["broadcast"],
                "territories": ["IN"],
            }
            registry.write_text(json.dumps({"schema_version": 1, "assets": [entry]}), encoding="utf-8")
            result = validate_media_rights_for_playout(database, registry, "IN")
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["reason"], "rights_policy_passed")
            self.assertEqual(result["enabled_assets"], 1)

    def test_rights_gate_blocks_wrong_territory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "automation.sqlite3"
            registry = root / "rights.json"
            with sqlite3.connect(database) as db:
                db.executescript("""
                    CREATE TABLE tracks(id TEXT, path TEXT, enabled INTEGER);
                    CREATE TABLE news(id TEXT, media_path TEXT, enabled INTEGER);
                    INSERT INTO tracks VALUES('track-1', 'music/song.mp3', 1);
                """)
            entry = {
                "path": "music/song.mp3", "rights_holder": "Verified rights holder",
                "licence_id": "LIC-1", "evidence_ref": "private/LIC-1.pdf",
                "status": "active", "valid_from": "2026-01-01",
                "valid_until": "2027-12-31", "permitted_uses": ["broadcast"],
                "territories": ["US"],
            }
            registry.write_text(json.dumps({"schema_version": 1, "assets": [entry]}), encoding="utf-8")
            result = validate_media_rights_for_playout(database, registry, "IN")
            self.assertFalse(result["ok"])
            self.assertEqual(result["reason"], "rights_policy_failed")


class FFmpegContinuousOutputIntegrationTests(unittest.TestCase):
    """Exercise real FFmpeg decode -> shared PCM pipe -> one MP3 encoder."""

    @classmethod
    def setUpClass(cls):
        import shutil
        cls.ffmpeg = shutil.which("ffmpeg")
        if not cls.ffmpeg:
            raise unittest.SkipTest("FFmpeg is required for real audio integration tests")

    @staticmethod
    def _write_tone(path: Path, frequency: float, duration: float = 0.4) -> None:
        import math
        import struct
        import wave

        sample_rate = 44100
        frames = int(sample_rate * duration)
        samples = bytearray()
        for index in range(frames):
            value = int(12000 * math.sin(2.0 * math.pi * frequency * index / sample_rate))
            samples.extend(struct.pack("<hh", value, value))
        with wave.open(str(path), "wb") as output:
            output.setnchannels(2)
            output.setsampwidth(2)
            output.setframerate(sample_rate)
            output.writeframes(bytes(samples))

    def test_two_real_media_items_share_one_mp3_encoder_without_pcm_silence(self):
        import math
        import struct
        import subprocess
        from playout import write_encoder_chunk

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "first.wav"
            second = root / "second.wav"
            encoded = root / "continuous.mp3"
            self._write_tone(first, 440.0)
            self._write_tone(second, 880.0)

            # This is the same raw PCM contract used by encoder_command(), with
            # a local file destination replacing only the Icecast network sink.
            encoder = subprocess.Popen(
                [
                    self.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                    "-f", "s16le", "-ar", "44100", "-ac", "2", "-i", "pipe:0",
                    "-vn", "-codec:a", "libmp3lame", "-b:a", "128k",
                    "-f", "mp3", str(encoded),
                ],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, bufsize=0,
            )
            encoder_pid = encoder.pid
            try:
                for media_path in (first, second):
                    decoder = subprocess.Popen(
                        decoder_command(media_path), stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL, bufsize=0,
                    )
                    try:
                        while True:
                            chunk = read_decoder_chunk(decoder, stall_timeout=10.0)
                            if not chunk:
                                break
                            write_encoder_chunk(encoder, chunk, stall_timeout=10.0)
                        self.assertEqual(decoder.wait(timeout=10), 0)
                    finally:
                        if decoder.poll() is None:
                            decoder.terminate()
                            decoder.wait(timeout=5)
                        if decoder.stdout is not None:
                            decoder.stdout.close()
                    self.assertEqual(encoder.pid, encoder_pid)
                    self.assertIsNone(encoder.poll(), "shared MP3 encoder exited at a track boundary")

                encoder.stdin.close()
                self.assertEqual(encoder.wait(timeout=15), 0)
            finally:
                if encoder.poll() is None:
                    encoder.terminate()
                    encoder.wait(timeout=5)

            self.assertGreater(encoded.stat().st_size, 1000)
            decoded = subprocess.run(
                [
                    self.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                    "-i", str(encoded), "-map", "0:a:0", "-f", "s16le",
                    "-acodec", "pcm_s16le", "-ar", "44100", "-ac", "2", "pipe:1",
                ],
                capture_output=True, check=False, timeout=20,
            )
            self.assertEqual(decoded.returncode, 0, decoded.stderr.decode("utf-8", "replace"))
            pcm = decoded.stdout
            self.assertGreaterEqual(len(pcm), int(44100 * 2 * 2 * 0.65))
            self.assertEqual(len(pcm) % 4, 0, "decoded output must contain complete stereo PCM frames")

            # Ignore encoder/decoder priming at the outer edges. Every interior
            # 50ms window must retain meaningful energy across the track switch.
            samples = struct.unpack("<" + "h" * (len(pcm) // 2), pcm)
            window_samples = int(44100 * 0.05) * 2
            first_window = int(44100 * 0.15) * 2
            last_window = len(samples) - int(44100 * 0.15) * 2
            levels = []
            for offset in range(first_window, last_window - window_samples + 1, window_samples):
                window = samples[offset:offset + window_samples]
                rms = math.sqrt(sum(value * value for value in window) / len(window))
                levels.append(rms)
            self.assertGreaterEqual(len(levels), 8)
            self.assertGreater(min(levels), 1000.0, "unexpected silent PCM window in encoded output")


if __name__ == "__main__":
    unittest.main()
