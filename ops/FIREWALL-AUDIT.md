# UFW host firewall policy audit

`ops/firewall_audit.py` is a read-only, fail-closed check for the host's UFW inbound policy. It complements the public edge/socket audit: a service bound to loopback can still be affected by forwarding rules, while a host firewall can accidentally expose Icecast or the control API.

Run on the RF983-controlled Debian/Ubuntu host:

```sh
python3 ops/firewall_audit.py
python3 ops/firewall_audit.py --ssh-port 2222 --json
```

The audit requires UFW to be active, the default incoming and routed policies to be deny/reject, and every inbound allow/limit rule to be an explicit TCP rule for the configured SSH port, HTTP 80, or HTTPS 443. It rejects service aliases, UDP rules, broad ranges, unexpected ports, and forwarding allows. IPv4 and IPv6 status rows are inspected equally.

**Important:** This tool never enables UFW, changes rules, or modifies SSH. Before applying a firewall policy manually, confirm the real SSH port and preserve an active recovery session to avoid locking yourself out. A passing report covers UFW's reported policy only; it does not inspect raw nftables or iptables rules, upstream provider firewalls, NAT, or public reachability. Review [Public edge preflight](EDGE-PREFLIGHT.md) and [Public DNS and TLS audit](PUBLIC-DNS-TLS-AUDIT.md).
