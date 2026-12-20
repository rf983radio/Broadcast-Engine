# RF983 local Icecast configuration audit

Run this read-only check after configuring the host's Icecast XML and the
protected RF983 environment file:

```sh
sudo -u rf983 sh -c 'set -a; . /etc/rf983/rf983.env; set +a; python3 ops/icecast_config_audit.py'
python3 ops/icecast_config_audit.py --json
```

The audit reads `/etc/icecast2/icecast.xml` by default and compares it with
`RF983_ICECAST_SOURCE_URL`. It verifies the XML root, protected config-file
permissions, a non-placeholder hostname, strong distinct source/admin
passwords, the expected listener port, separation from the control API port,
one explicit Icecast `/rf983.mp3` mount (public within Icecast; Nginx exposes it externally only as `/stream`), and exact publisher port/mount/password
agreement.

The report never includes passwords, source URLs or raw XML. It does not edit
Icecast configuration, start or restart Icecast, open firewall ports, contact
external services, prove public reachability, or decode audio. A pass is local
configuration evidence only; complete the release evidence run against the
actual public listener before launch.

The default contract is listener port `8000`, control API port `8783`, and
mount `/rf983.mp3`. Override the mount or listener port only when the complete
RF983 deployment configuration is intentionally changed together.
