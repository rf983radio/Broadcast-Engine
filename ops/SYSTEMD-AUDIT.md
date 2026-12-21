# RF983 systemd deployment audit

Run this audit before enabling RF983 services. It checks all ten unit files
installed under `/etc/systemd/system` without starting, stopping, or changing
any service:

```sh
sudo python3 /opt/rf983/Broadcast-Engine/ops/systemd_audit.py
sudo python3 /opt/rf983/Broadcast-Engine/ops/systemd_audit.py --json
```

The audit fails closed when a unit is missing or unreadable. It checks that
long-running services and one-shot backup services run as the dedicated
`rf983` user/group, use a restrictive umask, prohibit privilege escalation,
isolate temporary files and protect system/home paths. It verifies restart
policies for long-running services and checks their writable state scopes.

Both backup jobs receive dedicated least-privilege checks:
- State backup reads `/var/lib/rf983` read-only and writes only to
  `/var/backups/rf983`.
- Media backup reads `/var/lib/rf983/media` read-only and writes only to
  `/var/backups/rf983/media`.

The daily state-backup timer, weekly media-backup timer and 15-minute egress-accounting timer must each be
persistent, have an `OnCalendar` schedule and target their corresponding
one-shot service. The egress service is read-only against the repository and
kernel counter, and can write only its private state under `/var/lib/rf983`.

## Deployment sequence

1. Review `/etc/rf983/rf983.env` and generate secrets locally.
2. Run `self_hosted_preflight.py` and `deployment_preflight.py`.
3. Run this ten-unit systemd audit.
4. Review installed unit files and host firewall/TLS configuration.
5. Enable services individually during a maintenance window, then verify
   service health, decoded public audio and recovery from a controlled restart.

This is a static configuration audit. It does not query systemd, change unit
files, enable/start services, test network exposure, decode audio, or certify
public availability or uptime.
