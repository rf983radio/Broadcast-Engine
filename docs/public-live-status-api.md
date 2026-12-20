# Public live status API

The public website can query the broadcast engine without an operator token:

`GET /api/live`

The endpoint reads the existing atomic runtime status file written by
`engine/playout.py` through `RuntimeStatus`. It returns a deliberately small
allowlist: status, title, kind, item ID, timestamp and stale flag. It does not
return PID, restart count, internal error fields, media paths or stream
credentials.

The file path is controlled by `RF983_PLAYOUT_STATUS_FILE`, which must be the
same for the playout process and control API. Its default is
`RF983_DATA_DIR/playout-status.json`.

If the heartbeat is stale or the runtime is stopped/offline, the public status
is `offline` and current item details are suppressed. The endpoint is
`Cache-Control: no-store`. `GET /health` reports the local pipeline as
connected only when a fresh runtime state is `playing`.

This is a local process status, not an Icecast admin/stream probe. It confirms
that the playout process reports feeding the encoder, not that remote listeners
can hear audio. The public player must still check the actual stream URL for
playback and handle browser autoplay restrictions.
