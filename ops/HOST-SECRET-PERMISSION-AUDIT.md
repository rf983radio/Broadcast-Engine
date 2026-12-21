# RF983 host secret and permission audit

Run this read-only check on the RF983-controlled Linux host after bootstrap and
before enabling public listener services:

```sh
sudo python3 ops/host_security_audit.py
sudo python3 ops/host_security_audit.py --json
```

The audit verifies that `/etc/rf983/rf983.env` is a regular, non-symlink file
owned by root, grouped to the RF983 service group, and has exact mode 0640.
It checks that the operator token is not the bootstrap placeholder and meets
the minimum length, and that the Icecast source URL targets a local/private
endpoint. Secret values are never included in the report.

It also checks the expected owner/group and exact permission modes of the
persistent data, media, backup, media-backup and log directories. Symlinks in
any path component are rejected. The defaults match the host bootstrap
directory layout.

This tool is read-only. It does not chmod/chown files, rotate credentials,
inspect firewall rules, validate TLS, probe the public listener, or certify
host security. Correct any reported issue manually using the documented
administrator procedure, then rerun the audit. Run as root to inspect the
root-owned environment file and compare the service account ownership.
