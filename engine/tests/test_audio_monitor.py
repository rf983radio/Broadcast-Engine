import math
import struct
import unittest
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from audio_monitor import SilenceMonitor, rms_dbfs


class AudioMonitorTests(unittest.TestCase):
    def test_silence_floor(self):
        self.assertEqual(rms_dbfs(struct.pack("<4h", 0, 0, 0, 0)), -120.0)

    def test_full_scale_level(self):
        self.assertAlmostEqual(rms_dbfs(struct.pack("<4h", 32767, 32767, 32767, 32767)), 0.0, places=2)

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

    def test_empty_and_invalid_configuration(self):
        self.assertIsNone(rms_dbfs(b""))
        with self.assertRaises(ValueError):
            SilenceMonitor(hold_seconds=0)
        with self.assertRaises(ValueError):
            SilenceMonitor(threshold_dbfs=1)


if __name__ == "__main__":
    unittest.main()
