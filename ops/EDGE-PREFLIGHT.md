# RF983 public-edge preflight

Run this read-only check after Nginx, Icecast and the control API have been configured, but before public launch:

```sh
sudo python3 ops/edge_preflight.py --json
```

Override the Nginx main configuration path when the host uses a different location:

```sh
python3 ops/edge_preflight.py --nginx-config /etc/nginx/nginx.conf
```

The check uses the installed Nginx binary to validate syntax and inspect the effective configuration, checks that a real non-placeholder server name is configured and every concrete server name is covered by a configured TLS certificate using OpenSSL hostname verification, as well as requiring a TLS certificate/key pair, requires the certificate to remain valid for at least 30 days by default, and rejects TLS private keys readable by group or other users. Set `RF983_TLS_MIN_VALID_DAYS` to a value from 1 to 365 to change the expiry threshold.

It inspects the live TCP listening table and requires:
- public HTTPS on a non-loopback interface at port 443;
- Icecast on loopback only (default port 8000);
- the RF983 control API on loopback only (default port 8783);
- active Nginx and Icecast system services.

Set `RF983_ICECAST_PORT` and `RF983_PORT` if the local ports differ. The command does not print certificate/key contents, command output, passwords or environment secrets. It does not change configuration, start/restart services, modify firewall rules or contact external services.

## Limits

A passing report is a local edge configuration and socket check only. It does not prove DNS points to this host, that the firewall is correct from the public internet, that the stream decodes, that the website is reachable externally, or that the station will remain online. Continue with the independent public audio decode and full release-evidence runner against the real listener URL.
