import math
import struct
import unittest
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from audio_monitor import AudioQualityMonitor, SilenceMonitor, rms_dbfs


class AudioMonitorTests(unittest.TestCase):
    def test_silence_floor(self):
        self.assertEqual(rms_dbfs(struct.pack("<4h", 0, 0, 0, 0)), -120.0)

    def test_full_scale_level(self):
        self.assertAlmostEqual(rms_dbfs(struct.pack("<4h", 32767, 32767, 32767, 32767)), 0.0, places=2)

    def test_rms_ignores_incomplete_trailing_pcm_byte(self):
        one_sample = struct.pack("<h", 12000)
        two_samples = struct.pack("<2h", 12000, -12000)
        self.assertIsNone(rms_dbfs(b"\x00"))
        self.assertAlmostEqual(rms_dbfs(one_sample + b"\xff"), rms_dbfs(one_sample), places=12)
        self.assertAlmostEqual(rms_dbfs(two_samples + b"\xff"), rms_dbfs(two_samples), places=12)

    def test_silence_monitor_accepts_odd_length_pcm_chunk(self):
        monitor = SilenceMonitor(threshold_dbfs=-50, hold_seconds=3)
        result = monitor.observe(struct.pack("<h", 12000) + b"\xff", now=1)
        self.assertIsNotNone(result["audio_level_dbfs"])
        self.assertFalse(result["audio_warning"])

    def test_quiet_then_audio_resets_silence(self):
        monitor = SilenceMonitor(threshold_dbfs=-50, hold_seconds=3)
        quiet = struct.pack("<4h", 0, 0, 0, 0)
        loud = struct.pack("<4h", 12000, 12000, 12000, 12000)
        self.assertFalse(monitor.observe(quiet, now=1)["audio_warning"])
        self.assertFalse(monitor.observe(quiet, now=3)["audio_warning"])
        self.assertTrue(monitor.observe(quiet, now=4)["audio_warning"])
        result = monitor.observe(loud, now=4.1)
        self.assertFalse(result["audio_warning"])
        self.assertEqual(result["silence_seconds"], 0.0)

    def test_peak_and_clipping_metrics(self):
        monitor = AudioQualityMonitor(clip_threshold=32000, max_clip_ratio=0.001, hold_seconds=2)
        clean = struct.pack("<4h", 1000, -1000, 2000, -2000)
        clipped = struct.pack("<4h", 32767, -32768, 32767, -32768)
        self.assertIsNone(monitor.observe(b"")["peak_dbfs"])
        result = monitor.observe(clean, now=1)
        self.assertFalse(result["clipping_warning"])
        self.assertGreater(result["peak_dbfs"], -30)
        first = monitor.observe(clipped, now=2)
        self.assertEqual(first["clipped_samples"], 4)
        self.assertFalse(first["clipping_warning"])
        warning = monitor.observe(clipped, now=4.1)
        self.assertTrue(warning["clipping_warning"])
        reset = monitor.observe(clean, now=4.2)
        self.assertFalse(reset["clipping_warning"])
        self.assertEqual(reset["clipping_seconds"], 0.0)

    def test_audio_quality_configuration_validation(self):
        with self.assertRaises(ValueError):
            AudioQualityMonitor(clip_threshold=0)
        with self.assertRaises(ValueError):
            AudioQualityMonitor(max_clip_ratio=1)
        with self.assertRaises(ValueError):
            AudioQualityMonitor(hold_seconds=0)

    def test_empty_and_invalid_configuration(self):
        self.assertIsNone(rms_dbfs(b""))
        with self.assertRaises(ValueError):
            SilenceMonitor(hold_seconds=0)
        with self.assertRaises(ValueError):
            SilenceMonitor(threshold_dbfs=1)


if __name__ == "__main__":
    unittest.main()
