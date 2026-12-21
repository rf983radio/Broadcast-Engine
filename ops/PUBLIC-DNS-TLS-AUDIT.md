# RF983 public DNS and TLS audit

The public DNS/TLS audit is a read-only launch check for the actual RF983
listener hostname. It resolves the supplied DNS name, opens a bounded TLS
connection, requires the operating system CA trust store, verifies the
certificate hostname through TLS SNI/hostname checking, requires TLS 1.2 or
newer, and enforces a configurable minimum remaining certificate lifetime.

Run it from the RF983 host or another trusted administrative machine:

```sh
python3 ops/public_tls_audit.py --hostname radio.example.org --min-validity-days 21
python3 ops/public_tls_audit.py --hostname radio.example.org --json
```

Replace the example with the real RF983-controlled public hostname. The
default port is 443 and the default connection timeout is five seconds. The
default certificate renewal safety window is 21 days; the accepted range is
1–365 days. The command exits 0 only when DNS and all TLS checks pass, 1 when
the observed public endpoint is not ready, and 2 for invalid command
configuration.

The report includes unique resolved IP addresses, DNS success, TLS protocol,
system trust-chain verification, hostname validation and certificate
expiry. Error output is deliberately generic and does not include raw
socket, resolver or certificate exception details.

This check does not modify DNS, issue or renew certificates, alter firewall
rules, or install a monitoring dependency. It does not prove that the address
belongs to RF983, that the website or audio stream is healthy, that the
listener can decode audio, or that capacity and uptime requirements are met.
Run it alongside the local `edge_preflight.py`, `public_edge_audit.py`,
public audio decode probe and full production release gate.

No third-party service or hosted runtime is required. The TLS connection uses
the local Python/OpenSSL trust configuration and ordinary DNS resolution.
