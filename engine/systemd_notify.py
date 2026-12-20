"""Minimal, dependency-free systemd readiness and watchdog notifications."""
from __future__ import annotations

import os
import socket
import time
from collections.abc import Mapping


def _notify(message: str, environ: Mapping[str, str] | None = None) -> bool:
    """Send one sd_notify datagram; return false when not supervised by systemd."""
    env = os.environ if environ is None else environ
    address = env.get("NOTIFY_SOCKET", "")
    if not address:
        return False
    if address.startswith("@"):
        address = "\0" + address[1:]
    client = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    try:
        client.settimeout(0.2)
        client.sendto(message.encode("utf-8"), address)
        return True
    except OSError:
        return False
    finally:
        client.close()


class SystemdWatchdog:
    """Rate-limited sd_notify heartbeat, harmless outside a systemd unit."""

    def __init__(self, environ: Mapping[str, str] | None = None,
                 *, interval: float = 10.0, clock=time.monotonic):
        if interval < 1:
            raise ValueError("watchdog interval must be at least one second")
        self.environ = os.environ if environ is None else environ
        self.interval = interval
        self.clock = clock
        self.last_ping: float | None = None
        raw_usec = self.environ.get("WATCHDOG_USEC", "")
        try:
            self.enabled = int(raw_usec) > 0
        except (TypeError, ValueError):
            self.enabled = False
        watchdog_pid = self.environ.get("WATCHDOG_PID")
        if watchdog_pid:
            try:
                self.enabled = self.enabled and int(watchdog_pid) == os.getpid()
            except ValueError:
                self.enabled = False

    def ready(self) -> bool:
        """Tell systemd the local supervisor initialized; this is not stream readiness."""
        return _notify("READY=1\nSTATUS=RF983 playout supervisor running", self.environ)

    def ping(self, *, force: bool = False) -> bool:
        """Send a watchdog heartbeat at most once per interval."""
        if not self.enabled:
            return False
        now = self.clock()
        if not force and self.last_ping is not None and now - self.last_ping < self.interval:
            return False
        if not _notify("WATCHDOG=1", self.environ):
            return False
        self.last_ping = now
        return True
