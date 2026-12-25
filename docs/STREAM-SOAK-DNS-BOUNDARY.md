# Public stream soak — DNS and redirect boundary

The stream-soak probe now requires the configured listener hostname to resolve
to at least one address and rejects the entire answer set if any address is
not globally routable. Literal IP listeners are accepted only when the address
is globally routable. Reserved/local hostnames, empty DNS answers and malformed
DNS results fail closed.

HTTP redirects must remain on the exact original hostname, use HTTPS on the
standard port, and contain no credentials, query or fragment. The final
response URL is checked again against the same hostname. This prevents the
soak probe from silently following a listener redirect to a different host.

The report records only `public_dns_verified: true`; it does not disclose the
resolved address list or the listener URL.

## Important limitation

The standard-library HTTP client performs its own name resolution when opening
the connection. This preflight validates the DNS answer set before the request,
but does not pin the TCP connection to one of those checked addresses. A DNS
change between validation and connection (DNS rebinding) is therefore not
cryptographically or socket-level prevented by this check. Use an operator-
controlled resolver/network policy and independent external verification; do
not interpret this report as a complete SSRF or DNS-rebinding defence.

This remains a transport-delivery check only. It does not decode audio,
establish rights, verify editorial approval, or prove future uptime.

## Regression command

Run the focused suite with:

```sh
python -m unittest ops.tests.test_stream_soak_test -v
```

The repository-wide CI matrix remains the merge prerequisite; a focused run does not replace it.
