# RF983 bounded playout recovery controller

The recovery controller adds a deliberately narrow, auditable path for an
operator to request recovery of the local playout service when systemd reports
that service as `inactive` or `failed`.

It does **not** infer a publisher fault from the public stream watchdog. A
listener-side failure can be caused by DNS, routing, firewall, Icecast, TLS,
or a remote path outside the encoder. Restarting playout in response to that
signal could make a healthy local publisher worse.

## Safety model

- The only permitted target is `rf983-playout.service`.
- The default mode is **dry-run**. No service is restarted unless the operator
  supplies `--apply`.
- The controller queries only systemd's `ActiveState`. It permits a restart
  only for `inactive` or `failed`; active, activating, deactivating,
  reloading, unknown, and query-error states do not trigger a restart.
- The attempt is atomically recorded before calling systemd, so a process crash
  cannot erase the restart budget.
- A local advisory lock prevents concurrent controller invocations.
- The controller permits at most three attempts in a rolling 15-minute window,
  enforces a minimum 10-second spacing, and applies exponential cooldowns
  capped at five minutes.
- A malformed or unreadable state file fails closed. It is not silently reset.
- State and lock files are created with owner-only permissions.
- The controller never reads or prints the RF983 environment file, source URL,
  source password, operator token, webhook URL, or systemd command output.

The optional scheduled recovery timer is installed as a unit file by
host bootstrap but is never enabled by bootstrap. It is disabled by default
through `RF983_AUTO_RECOVERY_ENABLED=0`. The timer's service invokes the
same allowlisted controller in automatic mode; it does not create a separate
restart implementation. Automatic mode returns without querying systemd or
changing state unless the environment explicitly sets
`RF983_AUTO_RECOVERY_ENABLED=1`.

After production approval, an operator may opt in by setting the flag to 1 in
`/etc/rf983/rf983.env`, then explicitly enabling
`rf983-recovery.timer`. The timer checks every 30 seconds after boot and
can request a restart only when systemd reports the local playout unit as
`failed`, subject to the existing three-attempt/15-minute circuit breaker and
cooldown. An `inactive` unit is treated as an intentional operator stop and is
never automatically restarted. It never restarts an active service based only
on a public-listener failure. Bootstrap does not enable the timer and the
default flag prevents accidental automatic launch/recovery.

## Dry-run

Run the controller consistently as root for both dry-run and apply. The state
and lock files are owner-only (`0600`), so switching between the `rf983`
service account and root can make a later invocation unable to read the state
file created by the other identity:

```sh
sudo /usr/bin/python3 /opt/rf983/Broadcast-Engine/ops/recovery_controller.py
```

A dry-run reports whether a restart would be allowed, the observed systemd
state, and the reason. It does not write the attempt budget or call
`systemctl restart`.

## Explicit recovery request

After reviewing the dry-run and the local service journal, an authorised
operator may request a restart:

```sh
sudo /usr/bin/python3 /opt/rf983/Broadcast-Engine/ops/recovery_controller.py --apply
```

The controller still refuses the request if the service is active, its state
cannot be queried, the circuit breaker is open, or the cooldown has not
expired. A successful `systemctl restart` command means only that systemd
accepted the request; it does not prove playout recovered. Re-run the host
acceptance, local control API, public audio decode and independent monitor
checks after the request.

## State location and maintenance

The default state and lock paths are:

- `/var/lib/rf983/recovery-controller.json`
- `/var/lib/rf983/recovery-controller.lock`

The state file contains only schema version and Unix timestamps for restart
attempts. It contains no endpoint, credential, media, or operator data. Do not
delete it to bypass an open circuit breaker. Investigate the underlying fault
and allow the rolling window to expire. Any deliberate reset procedure should
be a separately reviewed maintenance operation.

## Verification and limits

Run the automated tests with the normal Broadcast Engine test suite. The
tests cover allowlisting, dry-run behaviour, active/transitional states,
restart failure accounting, corrupt state, exponential cooldown, rolling
window expiry, and circuit-breaker enforcement.

This utility is not installed on a live host by this change and has not
performed a production restart. Its existence and passing tests do not prove
that the host is provisioned, the service is enabled, or RF983 is broadcasting.
