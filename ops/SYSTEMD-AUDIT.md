# RF983 systemd deployment audit

Run this audit before enabling the RF983 services. It checks the six unit files
installed under `/etc/systemd/system` without starting, stopping, or changing
any service:

```sh
sudo python3 /opt/rf983/Broadcast-Engine/ops/systemd_audit.py
sudo python3 /opt/rf983/Broadcast-Engine/ops/systemd_audit.py --json
```

The audit fails closed when a unit is missing or unreadable. It checks that
service processes run as the dedicated `rf983` user/group, use a restrictive
umask, prohibit privilege escalation, isolate temporary files, protect system
and home paths, use the expected restart policy, and invoke Python through an
absolute interpreter path. It also checks that ordinary services keep their
writable state scope under `/var/lib/rf983`, while the backup unit reads state
read-only and writes only to its dedicated backup destination. The timer must
be persistent and target `rf983-backup.service`.

## Deployment sequence

1. Review `/etc/rf983/rf983.env` and generate secrets locally.
2. Run `self_hosted_preflight.py` and `deployment_preflight.py`.
3. Run this systemd unit audit.
4. Review the installed unit files and host firewall/TLS configuration.
5. Enable services individually during a maintenance window, then verify
   service health, decoded public audio and recovery from a controlled restart.

This is a static configuration audit. It does not query systemd, change unit
files, enable/start services, test network exposure, decode audio, or certify
public availability or uptime.
