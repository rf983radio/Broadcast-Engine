# Effective RF983 systemd security audit

The static unit audit checks repository unit files but cannot see local systemd drop-ins or runtime overrides. This audit queries effective loaded properties for all six RF983 services: control API, playout, monitor, watchdog, state backup and media backup.

It verifies the loaded unit path and daemon-reload state, dedicated rf983 user/group, NoNewPrivileges, private temporary storage, strict filesystem protection, protected home, restrictive umask, restart policy and exact service-specific writable/read-only path allowlists. A drop-in that weakens these values fails even if the repository unit file is unchanged.

Run on the RF983 host:

```sh
sudo python3 ops/effective_systemd_audit.py
sudo python3 ops/effective_systemd_audit.py --json
sudo python3 ops/readiness_report.py --require-running --json
```

The audit is read-only. It does not reload systemd, change unit files, or start, stop, enable or restart services. A passing result covers only queried properties at that moment; it does not certify the kernel, public edge, decoded listener audio, backups or uptime. Update intended policy and tests deliberately if a local override is genuinely required.
