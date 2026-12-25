# RF983 host clock synchronization audit

Run this read-only check before operational acceptance:

```sh
python3 ops/host_clock_sync_audit.py
```

The audit first asks systemd whether the host clock is synchronized. If that
interface is unavailable or returns an unrecognized value, it checks
`chronyc tracking`, requiring a normal leap status and an absolute measured
offset no greater than 0.5 seconds. Override the chrony offset threshold with
`--max-offset-seconds` (strictly greater than zero and no more than five
seconds).

The check never enables NTP, changes the system clock, installs packages or
starts services. If neither supported interface can establish synchronization,
the result is NO-GO. The report contains no hostnames, addresses, command output
or credentials.

This is a point-in-time check, not a time-service configuration audit or a
guarantee that the clock will remain synchronized. The full operational
acceptance runner also validates that this report identifies the supported
source, contains the exact source-specific check set, and carries a timezone-
aware generation timestamp no more than 30 seconds old (with at most five
seconds of future skew). Missing, stale, naive, future-dated or mismatched
evidence is rejected. Production hosts must keep their own approved time
synchronization service enabled. Correct clock synchronization matters for
schedule boundaries, news timing, evidence freshness and incident chronology.
