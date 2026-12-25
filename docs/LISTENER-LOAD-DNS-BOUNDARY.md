# Listener load probe — public DNS boundary

The concurrent-listener smoke test now resolves the configured HTTPS listener
hostname before opening worker connections. DNS must return at least one
address, and every returned address must be globally routable. Mixed public and
private answers, empty or malformed answers, local/reserved names, and
non-global literal IP addresses fail closed.

Redirects remain limited to the original HTTPS origin and are independently
checked for globally routable DNS answers before being followed. The probe
continues to reject non-audio content types and never reports the listener URL
or resolved addresses.

## DNS rebinding limitation

This is a preflight guard, not socket-level address pinning. The standard
library HTTP client performs its own name resolution when establishing the
connection, so a DNS answer can change between validation and connection.
The check therefore does not claim to eliminate DNS rebinding. Use an
operator-controlled resolver and network egress policy, and independently
verify the deployed listener from an external client.

## Scope

This is a bounded concurrent connection/byte-delivery smoke test. It does not
decode audio, certify listener capacity, establish rights, prove editorial
approval, or demonstrate continuous uptime. The report's
`public_dns_verified` field records the preflight result only.

## Regression command

```sh
python -m unittest ops.tests.test_listener_load_test -v
```

The full repository CI matrix remains the merge prerequisite.
