# RF983 RADIO — Live status bridge

The playout process and control API run independently. This bridge gives them
a shared atomic status document so the website can query whether the station is
on air and which scheduled item is currently being fed to the encoder.

States: `offline`, `connecting`, `buffering`, `on_air`, and `retrying`.
The file is atomically replaced with mode 0600. Missing, malformed or older
than 30 seconds is reported as offline. Only status, title, kind, schedule item
ID and timestamps are exposed; the Icecast URL and credentials are not stored.

Set the same `RF983_LIVE_STATUS_FILE` for playout and API processes, such as
`/var/lib/rf983/live_status.json`. The directory must be writable by playout
and readable by the API. Default: `RF983_DATA_DIR/live_status.json`.

`GET /api/live` returns a no-store JSON status object. `GET /health` includes
`audio_pipeline` and `live_status`; the pipeline is marked connected only
while a fresh on-air heartbeat exists.

This reports what the local playout process is feeding to FFmpeg. It is not an
Icecast listener probe and does not prove remote/public playback. Title comes
from the scheduler; artist/album and ICY metadata updates are not included.
