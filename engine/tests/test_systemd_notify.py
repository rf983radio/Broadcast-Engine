import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from systemd_notify import SystemdWatchdog, _notify


class FakeSocket:
    def __init__(self, *args):
        self.sent = []
        self.closed = False

    def settimeout(self, value):
        self.timeout = value

    def sendto(self, payload, address):
        self.sent.append((payload, address))

    def close(self):
        self.closed = True


class SystemdNotifyTests(unittest.TestCase):
    def test_noop_outside_systemd(self):
        watchdog = SystemdWatchdog({}, clock=lambda: 0)
        self.assertFalse(watchdog.enabled)
        self.assertFalse(watchdog.ready())
        self.assertFalse(watchdog.ping())

    def test_ready_notification_uses_abstract_socket_address(self):
        fake = FakeSocket()
        with patch("systemd_notify.socket.socket", return_value=fake):
            self.assertTrue(_notify("READY=1", {"NOTIFY_SOCKET": "@rf983-notify"}))
        self.assertEqual(fake.sent, [(b"READY=1", "\\0rf983-notify")])
        self.assertTrue(fake.closed)

    def test_watchdog_pid_must_match_current_process(self):
        watchdog = SystemdWatchdog(
            {"WATCHDOG_USEC": "30000000", "WATCHDOG_PID": "1"},
            clock=lambda: 0,
        )
        self.assertFalse(watchdog.enabled)

    def test_heartbeat_is_rate_limited_and_forceable(self):
        now = [100.0]
        fake = FakeSocket()
        with patch("systemd_notify.socket.socket", return_value=fake):
            watchdog = SystemdWatchdog(
                {"NOTIFY_SOCKET": "/run/systemd/notify", "WATCHDOG_USEC": "30000000"},
                interval=10,
                clock=lambda: now[0],
            )
            self.assertTrue(watchdog.ping())
            self.assertFalse(watchdog.ping())
            now[0] += 10
            self.assertTrue(watchdog.ping())
            self.assertTrue(watchdog.ping(force=True))
        self.assertEqual(len(fake.sent), 3)
        self.assertTrue(all(item[0] == b"WATCHDOG=1" for item in fake.sent))

    def test_invalid_interval_is_rejected(self):
        with self.assertRaises(ValueError):
            SystemdWatchdog({}, interval=0)


if __name__ == "__main__":
    unittest.main()
