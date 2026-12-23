# RF983 RADIO — Continuous Playout Runtime

## What this milestone adds

`engine/playout.py` is the first executable bridge between the Part 2
automation decision-maker and a real audio output. It uses one long-lived
FFmpeg encoder process to publish one Icecast MP3 source. Each selected media
file is decoded to 44.1 kHz, stereo, signed 16-bit PCM and written to the
encoder's stdin. The publisher process is kept alive across item boundaries,
so a new Icecast source session is not intentionally created for every track.

The runtime asks `AutomationStore.next_decision()` for each item. Existing
priority remains in force: scheduled Malayalam news, the active programme playlist,
the default playlist, an optional continuity/failover playlist, then optional
single-file fallback audio. The failover playlist is consulted only when the
active/default playlist has no tracks; it never displaces scheduled
news or a populated programme/default playlist. Media is resolved beneath the
configured media root. Decode failures are skipped; output failures trigger a
bounded-delay publisher restart. A Linux advisory lock prevents a second local
publisher from starting against the same lock file. The runtime also publishes
an atomic, permission-restricted status document with lifecycle state, current
item metadata, last update time and publisher restart count. It refreshes the
heartbeat during long tracks and never stores the Icecast URL or credentials.
The operator-authenticated control API exposes it at
`GET /api/v2/playout/status`; missing/corrupt status is reported as offline or
unknown, and old heartbeats are marked stale.

## Configuration

Install FFmpeg with Icecast output support and Python 3.10+. No Python package
dependency is added.

Required environment:
- `RF983_ICECAST_SOURCE_URL`: private Icecast source URL, including source
  username/password, host, port and mount.
- `RF983_DEFAULT_PLAYLIST_ID`: existing playlist ID in the automation DB.
- `RF983_OPERATOR_TOKEN` remains required by the separate control API.

Optional:
- `RF983_DATA_DIR`: default `engine/data`.
- `RF983_AUTOMATION_DB`: default `RF983_DATA_DIR/automation.sqlite3`.
- `RF983_MEDIA_ROOT`: default `engine/media`.
- `RF983_FAILOVER_PLAYLIST_ID`: optional ID of a separately created continuity playlist. It is used only when the active/default playlist has no tracks. Leave empty to disable playlist failover.
- `RF983_FALLBACK_PATH`: optional relative path under the media root, used only when both primary and failover playlists have no tracks.
- `RF983_PLAYOUT_LOCK`: default `RF983_DATA_DIR/playout.lock`.
- `RF983_PLAYOUT_STATUS_FILE`: default `RF983_DATA_DIR/playout-status.json`.
- `RF983_SILENCE_THRESHOLD_DBFS`: RMS silence threshold, default `-55` dBFS.
- `RF983_SILENCE_HOLD_SECONDS`: sustained silence warning duration, default `15` seconds.
- `RF983_CLIP_THRESHOLD`: signed 16-bit sample threshold for clipping detection, default `32760`.
- `RF983_CLIP_RATIO`: minimum fraction of near-full-scale samples per PCM chunk, default `0.001` (0.1%).
- `RF983_CLIP_HOLD_SECONDS`: continuous clipping duration before warning, default `2` seconds.

Start from the repository root:

```sh
RF983_ICECAST_SOURCE_URL='icecast://source:REDACTED@127.0.0.1:8000/rf983' \
RF983_DEFAULT_PLAYLIST_ID='YOUR_EXISTING_PLAYLIST_ID' \
python engine/playout.py
```

Do not put the real source URL in shell history, process supervisors' world-
readable configuration, issue comments, logs, or source control. Use a
permission-restricted environment file (for example mode 0600) or a host secret
manager. The program does not print the source URL.

## Important behavior and limits

- Exactly one encoder/publisher is used by this process. The process lock
  prevents duplicate local instances sharing the lock path; it is not a
  distributed lock across different hosts.
- The output is MP3 at 128 kbit/s. Input files are decoded by FFmpeg and
  resampled to 44.1 kHz, stereo, signed 16-bit PCM. Pipe reads are not assumed
  to preserve write boundaries: the runtime buffers arbitrary partial reads
  and forwards only complete four-byte stereo sample frames to the persistent
  encoder. An incomplete trailing frame at decoder EOF is treated as a media
  decode failure and skipped; it does not corrupt the next track or force an
  unnecessary publisher restart. Encoder writes independently reject any
  non-frame-aligned input.
- Item transitions are sequential PCM handoffs. This milestone does not
  implement crossfades, loudness normalization, live microphone input, or
  operator skip/pause controls. The runtime measures decoded PCM peak level and
  sustained clipping, but does not alter gain or prove listener-side quality. Dynamic ICY metadata is an optional admin API
  update at item transitions and depends on configured Icecast admin credentials.
- The optional failover playlist is a second catalogue rotation, not a second publisher. It uses the same single FFmpeg encoder, media root, cooldown history and programme/news priority. Configure it with an existing playlist ID; the engine does not create or populate it automatically. An empty or invalid failover playlist falls through to the optional single-file fallback or idle state.
- A corrupt/unreadable item is skipped. Publisher failures use bounded exponential
  backoff with a 60-second ceiling. This is process-local recovery, not a
  process supervisor or distributed failover.
- The runtime currently writes music play history after the first PCM chunk is
  accepted by the encoder pipe. This is an output handoff acknowledgement, not
  proof that a remote listener heard the item. News and fallback items are not
  inserted into the music play history.
- The stream URL and source credentials must be configured against an actual
  Icecast server. No server, cloud VM, public endpoint, credentials, or live
  stream are provisioned by this code change.

## Local validation

Run:

```sh
python -m unittest discover -s engine/tests -v
```

A successful unit test run validates command construction, URL validation,
atomic status writes, stale-heartbeat detection and authenticated status API
access.
It does not prove an actual Icecast handshake, gapless audio, metadata updates,
listener capacity, long-duration stability, or 24/7 readiness. Before launch,
test with a local Icecast instance and real media, then monitor the public
endpoint from an independent network.



## Artist-aware music rotation

The automation selector applies two independent diversity checks to music:
the existing recent-track cooldown (default five track IDs) and a new
artist cooldown (default one distinct artist from recent play history).
Artist matching is case-insensitive and ignores surrounding whitespace.
When the playlist contains another artist, that artist is preferred over a
recently played artist even when the song file and track ID are different.

Small libraries must not deadlock: if the artist rule would leave no candidate,
the selector relaxes the artist rule while retaining the recent-track cooldown.
If every track is still in the track cooldown, the established final fallback
allows the playlist to continue. Set `cooldown_artists=0` in direct
`choose_track()` calls to disable artist filtering for controlled tests or
special rotations. The normal `next_decision()` path uses the default.

This is artist-level diversity only. The current track schema has no album or
record-label field, so this change does not claim album-level spacing. It does
not alter the scheduled Malayalam news priority, intro insertion, playlist
selection, language mix, rights checks or single-publisher architecture.

## Publisher recovery policy

The runtime uses `engine/recovery.py` to apply bounded exponential backoff
to publisher failures. The delay sequence starts at `retry_seconds`, doubles
after each consecutive publisher failure and never exceeds 60 seconds. A
The sequence resets after a media item completes successfully. Media decode failures are classified separately and skipped without restarting
the shared publisher.

The recovery controller is intentionally process-local. It does not supervise
the Python process itself, coordinate multiple hosts, or replace systemd (or
another host process supervisor). The restart counter is cumulative for the
current runtime process; the delay counter resets after a media item
completes successfully.


## Operator health and incident history

The authenticated control API exposes `GET /api/v2/health` and
`GET /api/v2/incidents`. Health evaluation distinguishes a fresh active
media handoff, transitional/idle states, and stale/offline/recovering states.
The incident ledger stores a deduplicated SQLite history: repeated observations
update the active incident count, a changed condition resolves the previous
incident, and a healthy observation resolves the active incident.

Health observations are request-driven: the ledger is evaluated when an
operator or monitoring client polls `/api/v2/health`. This is not a background
monitor, notification service, or proof that a remote listener can hear audio.
The `playing` state confirms the local runtime is handing PCM to its encoder,
not successful public delivery. Configure `RF983_HEALTH_DB` to move the
incident database from its default `engine/data/health.sqlite3` location.

## Audio-level and silence monitoring

The decoder PCM handoff is measured as signed 16-bit little-endian RMS dBFS.
The runtime publishes the latest measured level, continuous low-level duration,
and a warning flag in its atomic status document. A silence interval is only
flagged after the configured hold duration; normal audio resets the timer.
The default threshold is -55 dBFS held for 15 seconds. Tune these values for
the actual programme material: quiet intros, pauses, and intentionally silent
content can otherwise produce warnings. This is a diagnostic, not automatic
track skipping, loudness normalization, or a listener-side measurement.

The Operator Studio displays the reported level and silence warning. The
health API marks sustained silence as degraded and records it in the incident
ledger when `/api/v2/health` is polled. Monitoring remains request-driven;
there is no independent background alerting or external stream decoder yet.

## Public stream verification

The authenticated `GET /api/v2/stream/probe` route performs a bounded sample
request to the host-configured `RF983_PUBLIC_STREAM_URL`. It reports HTTP status,
content type, bytes received, time to sample, and whether the sample contains
an MP3 frame or Ogg container signature. It never returns or stores audio bytes.
The URL is configured on the engine host, not supplied by the API caller.

The Operator Studio exposes an on-demand probe button. The endpoint returns
503 when no public stream URL is configured. A successful probe demonstrates
that a sample was delivered and had a recognisable container/frame signature;
it does not decode the audio, verify programme correctness, test all listener
networks, measure capacity, or establish continuous uptime. The probe is not
a background monitor and does not automatically create incidents.
## Now-playing and Icecast metadata

The playout status document now includes the current title, artist when the
catalogue provides one, language, active programme title, item kind and start
timestamp. The public read-only endpoint `GET /api/public/now-playing` returns
only these allowlisted fields and reports offline when the heartbeat is stale.
It does not expose media paths, internal item errors, source URLs or secrets.

To update listener-visible Icecast metadata automatically, configure both
`RF983_ICECAST_ADMIN_USER` and `RF983_ICECAST_ADMIN_PASSWORD` on the playout
host. At each item transition the runtime sends an Icecast `updinfo` request
for the mount in `RF983_ICECAST_SOURCE_URL`, using `Title - Artist` when artist
metadata exists. Metadata update failures are logged without stopping audio.
If the credentials are absent, local/public now-playing metadata still updates
but Icecast listener metadata is not changed. Confirm the admin endpoint and
permissions with the actual Icecast version before enabling this in production.

## Audio quality telemetry

The decoder emits signed 16-bit little-endian PCM. During each media item the
runtime measures RMS level and peak level, counts samples at or above the
configured near-full-scale threshold, and tracks sustained clipping. A clipping
warning requires the clipped-sample ratio to exceed the configured ratio for
the configured hold duration; a clean chunk resets the timer. The values are
written to the atomic playout status document and shown in Operator Studio.

Health polling records `sustained_audio_clipping` as a degraded condition,
separately from sustained silence. These diagnostics are measured before the
persistent encoder, not from a decoded public listener stream. They do not
normalise loudness, repair clipped source audio, inspect true-peak inter-sample
overs, or guarantee what listeners receive.

## Systemd playout watchdog and stalled-loop recovery

The playout service uses systemd's native notification protocol without adding
Python packages or hosted services. The runtime sends `READY=1` after its local supervisor has initialized,
independent of whether Icecast is currently reachable. It then sends a
rate-limited watchdog heartbeat while the scheduler, publisher retry loop, idle
loop and media handoff are making progress. This keeps a temporarily unavailable
Icecast source in the bounded retry path instead of repeatedly failing systemd
startup. The unit requires `Type=notify`, `NotifyAccess=main` and
`WatchdogSec=30s`; a blocked local playout loop therefore stops heartbeating
and systemd terminates/restarts the stalled service. The existing in-process
publisher retry policy remains responsible for ordinary process exit and
connection startup failures, with systemd's existing start-rate limit as the
outer loop guard.

This is local process-liveness supervision, not proof of public listener audio.
A remote listener-only probe failure does not send a restart command to playout;
the independent public-stream watchdog remains diagnostic. If the encoder pipe
or local media handoff itself blocks long enough to stop the heartbeat, systemd
may restart the local service. A healthy heartbeat only means the playout supervisor is progressing, not that
the public mount is reachable or audible.

After installing an updated checkout on the RF983 host, reload and restart the
unit during a planned maintenance window:

```sh
sudo systemctl daemon-reload
sudo systemctl restart rf983-playout.service
sudo systemctl status rf983-playout.service --no-pager
sudo journalctl -u rf983-playout.service -n 100 --no-pager
```

The static and effective systemd audits now fail closed if the notify type,
notification access or 30-second watchdog is missing or overridden. These
checks are configuration evidence only; complete the public audio release gate
separately.


## Decoder stall detection and heartbeat-safe reads

The playout loop reads decoder PCM through a bounded readiness wait rather than a blocking pipe read. By default, a decoder that produces no PCM for 30 seconds is terminated and the selected item is skipped; the persistent Icecast encoder is kept alive. The timeout is configurable with `RF983_DECODER_STALL_TIMEOUT_SECONDS` (valid range: greater than 0 and at most 3600 seconds).

The wait is polled in one-second intervals and continues sending the systemd watchdog heartbeat while the decoder is legitimately working. This prevents a silent media decoder from freezing the application loop until the outer systemd watchdog restarts the entire station. A decoder that exits normally still produces the ordinary end-of-item path. The stall detector is local process supervision and does not establish that the public stream is audible; it also cannot recover a blocked write to the persistent encoder pipe, which remains covered by the outer service watchdog.

Validation: `python -m unittest discover -s engine/tests -v`. Unit tests cover ready PCM, EOF, bounded stall timeout, heartbeat callbacks and invalid timeout configuration. A real-host soak test with intentionally stalled FFmpeg processes is still required before production rollout.


## Persistent encoder backpressure and write-stall recovery

The PCM handoff to the persistent FFmpeg encoder uses a nonblocking pipe writer.
Partial writes are completed explicitly, and writable waits are polled in short
intervals while systemd watchdog heartbeats continue. If the encoder exits or
stops accepting PCM for the configured deadline, the runtime abandons that
publisher process and enters the existing bounded publisher-recovery loop.
This protects the station supervisor from an indefinite blocking write while
preserving the single persistent Icecast publisher model during normal playback.

Configure the deadline with `RF983_ENCODER_STALL_TIMEOUT_SECONDS`; the default
is 30 seconds and the valid range is greater than zero through 3600 seconds.
The wait poll interval is one second. This is local pipe backpressure detection:
it does not prove the remote Icecast mount or listener audio is healthy. Test
the behavior under real encoder/network backpressure on the RF983 host before
production rollout.


## PCM frame-integrity regression checks

The playout unit suite injects one-byte and irregular pipe reads, verifies that
the assembled output preserves byte order and contains only complete stereo
frames, verifies that an incomplete final frame is rejected, and confirms that
the encoder refuses non-aligned PCM input before touching its pipe. These are
deterministic software tests; target-host FFmpeg decode, audible track-boundary
checks and a public Icecast soak are still required for launch acceptance.
