# RF983 public edge security audit

Run this bounded, read-only live probe from an independent network after the
RF983 public hostname, TLS reverse proxy and stream are deployed:

~~~sh
python3 ops/public_edge_audit.py --base-url https://radio.your-domain
python3 ops/public_edge_audit.py --base-url https://radio.your-domain --json
~~~

The probe checks the HTTPS homepage, HSTS, nosniff, frame and referrer headers;
HTTP 200 and an audio-compatible content type for /stream; a bounded stream
byte sample (4 KiB by default, 64 KiB maximum); and denial of /operator,
/api/v2/, /admin/ and /status.xsl.

Redirects are not treated as success. The tool sends no credentials, does not
follow redirects, and never prints response bodies or exception messages.
Restricted paths are accepted only when they return 401, 403, 404 or 410.

A passing result is not a full security certification. It does not decode the
audio, test listener capacity, validate application authorization, prove DNS
ownership, measure uptime, or replace a full TLS and firewall audit. Run it
against the real public hostname from outside the host's local network.
