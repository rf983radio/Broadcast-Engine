# Privacy-first listener intelligence

RF983 samples the aggregate listener count for the configured Icecast mount from a **loopback-only** Icecast status JSON endpoint. It stores only a UTC timestamp and integer count in a local SQLite database.

## Privacy contract

- Never store or expose listener IP addresses, user agents, cookies, referrers, per-listener IDs or connection histories.
- The collector extracts only the configured mount's `listeners` integer and discards the source payload.
- The stats URL must target loopback (`127.0.0.1`, `::1` or `localhost`); redirects away from that exact URL are rejected.
- The API is operator-authenticated. It is not a public audience counter endpoint.
- Default retention is 30 days, configurable only from 1 to 365 days.
- The summary is aggregate data: current/peak/average counts and at most 500 recent samples.
- No external analytics, hosted database, webhook, relay or SaaS service is used.

## Configure

Add to the protected RF983 environment file:

```sh
RF983_ICECAST_STATS_URL=http://127.0.0.1:8000/status-json.xsl
RF983_ICECAST_MOUNT=/rf983.mp3
RF983_LISTENER_DB=/var/lib/rf983/listener-intelligence.sqlite3
RF983_LISTENER_RETENTION_DAYS=30
```

The status URL is local to the RF983 host. Keep the Icecast admin interface and stats endpoint bound to loopback or an equivalently isolated local interface. Do not expose Icecast admin endpoints to the public internet.

## Collect and inspect

```sh
python3 ops/listener_intelligence.py
python3 ops/listener_intelligence.py --summary --hours 24
```

Install the optional units explicitly (the general host bootstrap does not enable or install this opt-in collector):\n\n```sh\nsudo install -o root -g root -m 0644 ops/rf983-listener-sample.service /etc/systemd/system/\nsudo install -o root -g root -m 0644 ops/rf983-listener-sample.timer /etc/systemd/system/\nsudo systemctl daemon-reload\nsudo systemctl enable --now rf983-listener-sample.timer\n```\n\nReview the unit files and ensure the protected environment file is readable by the service account. The timer runs once per minute and the service is not installed/enabled by the general host bootstrap.

Authenticated operator API:

```
GET /api/v2/listeners/summary?hours=24
```

The supported window is 1–720 hours. Missing samples return `available: false`; they are never interpreted as zero listeners. A sample count is a point-in-time Icecast counter, not unique people, sessions or capacity. The arithmetic average of samples is not a time-weighted audience estimate.

## Limitations

This feature is inactive until the actual local Icecast stats endpoint, mount, environment and timer are configured on the RF983 host. It does not measure listening duration, unique listeners, geographic distribution, listener audio quality or public capacity. It cannot prove production readiness.
