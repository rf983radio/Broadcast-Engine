# RF983 public endpoint configuration audit

Run this check on the broadcast host before enabling the public listener or
publishing the website configuration:

```sh
python3 ops/public_endpoint_audit.py
python3 ops/public_endpoint_audit.py --json
```

The audit is fail-closed and validates:

- `RF983_PUBLIC_STREAM_URL` is an explicit HTTPS URL on standard port 443.
- The listener path is exactly the public reverse-proxy route `/stream`, not
  the private Icecast source mount.
- The URL contains no embedded credentials, query string or fragment.
- The hostname is not localhost, a private/non-global IP, or a reserved
  placeholder/example domain.
- `RF983_PUBLIC_WEB_ORIGINS` is a comma-separated, non-empty list of explicit
  HTTPS origins. Wildcards, paths, credentials and nonstandard ports fail.
- The public listener hostname appears in that origin allowlist.

## Important limits

This is a configuration-policy check, not a network probe. A syntactically
valid DNS hostname may still be unregistered or resolve incorrectly. This
check does not resolve DNS, connect to the host, inspect TLS certificates,
check reverse-proxy routing, decode audio, measure uptime, or establish that
the host and domain are owned or controlled by RF983.

Use the deployment preflight, TLS checks, independent public audio decoder,
stream soak and production release gate for those separate acceptance steps.
Never interpret this audit's `ready: true` as permission to announce a live
broadcast.
