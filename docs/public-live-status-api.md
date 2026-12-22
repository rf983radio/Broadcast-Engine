# Public live status API

The public website can query the broadcast engine without an operator token:

`GET /api/live`

The endpoint reads the existing atomic runtime status file written by
`engine/playout.py` through `RuntimeStatus`. It returns only this public allowlist: `status`, `title`, `kind`, `item_id`,
`updated_at`, `stale`, `listener_status`, `listener_verified` and
`listener_checked_at`. The `updated_at` value is an ISO-8601 timestamp with an
explicit timezone, or null when no runtime timestamp is available. It does not
return PID, restart count, internal error fields, media paths or stream
credentials.

The file path is controlled by `RF983_PLAYOUT_STATUS_FILE`, which must be the
same for the playout process and control API. Its default is
`RF983_DATA_DIR/playout-status.json`.

If the heartbeat is stale or the runtime is stopped/offline, the public status
is `offline` and current item details are suppressed. The endpoint is
`Cache-Control: no-store`. `GET /health` reports the local pipeline as
connected only when a fresh runtime state is `playing`.

The response also includes three independent-listener fields:
- listener_status: healthy, starting, degraded, offline, recovering, stopped, stale or unknown.
- listener_verified: true only when the independent watchdog is fresh, reports healthy, and its last probe confirms decoded audio.
- listener_checked_at: the watchdog's last check timestamp, or null when unavailable.

The launch probe validates `listener_checked_at` as a timezone-aware ISO-8601 timestamp or null. It also requires `listener_verified` to be true exactly when `listener_status` is `healthy`; contradictory combinations fail the public API contract gate.

For the final launch gate, a structurally valid API response is not enough:
the public probe also requires `status` to be `playing`, `stale` to be false,
both playout and listener timestamps to be present, and the independent listener
watchdog to report `healthy` with `listener_verified=true`. Offline or stale
states remain valid API contract states for normal website display, but they
cannot pass the final launch acceptance gate.

The listener fields come from the credential-safe watchdog status reader. A
missing, stale, malformed or non-decoding report fails closed to unverified.
The public response never includes the listener URL, source credentials,
private probe details or raw watchdog errors. GET /health also reports the
public_listener state separately from the local audio_pipeline state.

This distinction matters: local playout being active is not proof that remote
listeners can hear audio. The public player should show ON AIR only when both
the local playout heartbeat and fresh independent listener audio verification
are healthy. The listener watchdog must be installed and configured for this
stronger confirmation; until then the station remains explicitly unverified.


## Browser access from the public website

Set `RF983_PUBLIC_WEB_ORIGINS` on the control API host to a comma-separated
allowlist of exact website origins, for example:

```sh
RF983_PUBLIC_WEB_ORIGINS=https://radio.example.org,https://www.radio.example.org
```

Use the actual deployed website origins (scheme and hostname, plus a
non-default port if used); do not include URL paths and do not use a wildcard.
The older single-origin `RF983_CORS_ORIGIN` setting remains a compatibility
fallback only when `RF983_PUBLIC_WEB_ORIGINS` is unset.

CORS headers are emitted only for allowlisted origins on the unauthenticated
read-only `GET /api/live` and `GET /api/public/*` routes. Preflight requests
are accepted only for those routes and permit GET with the Accept header.
Operator routes, mutation endpoints, the Operator Studio and other API paths
do not receive browser CORS permission. An unlisted origin receives no
`Access-Control-Allow-Origin` header.

CORS is a browser policy, not authentication or network isolation. Keep the
operator API bound to loopback behind a reviewed deployment boundary; never
put the operator token or Icecast source credentials in the public website.
The website's `config.js` must contain only the public listener URL and the
public API base URL. The public player still requires a real, separately
validated listener URL before it can play audio.
