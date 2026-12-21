# RF983 Cloud — host resource snapshot

The first RF983 Cloud observability component is a read-only Linux host snapshot.
It is deliberately local and dependency-free: Python standard library, Linux
procfs, systemd and the local filesystem only. It does not create a cloud
account, contact an external monitoring service, send webhooks or change host
configuration.

## Run

From the Broadcast Engine checkout:

```sh
python3 ops/cloud_host_snapshot.py --json
python3 ops/cloud_host_snapshot.py --output /var/lib/rf983/cloud-host-snapshot.json
```

The output file is atomically replaced and mode `0600`. Run it as the
`rf983` service account or root, with access to the selected data volume.
Use `--proc-root` and `--disk-path` for isolated tests or an alternate
persistent mount.

## Collected data

- Linux kernel/system and machine architecture; logical CPU count, 1/5/15
  minute load averages and cumulative kernel CPU time counters (for deriving
  utilisation from successive snapshots).
- Total, available and used memory from `/proc/meminfo`.
- Total, used and free bytes for the RF983 data filesystem.
- Per-interface receive/transmit byte and packet counters from
  `/proc/net/dev`; IP addresses and packet contents are not collected.
- Active state of Nginx, Icecast and RF983 control/playout/monitor/watchdog
  systemd units.

Warnings are emitted for memory use at or above 90%, disk use at or above 85%,
unavailable resource metrics, or missing/failed/unknown service states. These
are diagnostic thresholds, not a complete alerting policy. A unit in
`inactive` state is reported but is not currently treated as a warning,
because optional services may intentionally be disabled during provisioning.

## Security and scope

This command is read-only with respect to services and network configuration.
It does not read environment files, tokens, Icecast credentials, TLS private
keys, application databases or media contents. It does not enumerate IP
addresses, probe public endpoints, decode listener audio or claim uptime.
The report is a point-in-time host snapshot, not an independent monitoring
daemon. The existing RF983 stream monitor/watchdog remain responsible for
broadcast-specific checks.

## Deployment prerequisites still outside the repository

A real RF983-controlled Linux host, persistent storage, power, internet
connectivity and a reachable public address/domain are still required.
The code cannot make these resources free. Confirm actual incremental cost
before describing the deployment as ₹0. No host is provisioned or changed by
this tool.
