# RF983 host service activation audit

Run this check on the actual RF983 Linux host after the operator has completed
manual configuration and deliberately enabled the required services:

```sh
sudo python3 ops/service_activation_audit.py
sudo python3 ops/service_activation_audit.py --json
```

The read-only audit checks that these six fixed units are **enabled at boot**
and **currently running**:

- `rf983-control.service`
- `rf983-playout.service`
- `rf983-monitor.service`
- `rf983-watchdog.service`
- `icecast2.service`
- `nginx.service`

It uses bounded `systemctl show` calls and accepts only the exact state tuple
`loaded / active / running / enabled`. Missing units, static or disabled
units, inactive/exited services, malformed output, unavailable systemd and
timeouts all fail closed. Reports contain only fixed unit names and status
summaries; raw command output is never copied.

This tool does not enable or start anything. It does not inspect DNS, TLS,
firewall or router configuration, prove the public website/API/stream works,
decode listener audio, test restart recovery, or certify 24/7 uptime. Run the
full launch acceptance sequence against real public endpoints as a separate
gate. A passing point-in-time service audit is not permission to broadcast
uncleared material.
