# RF983 RADIO — Public audio stream decode probe

## Purpose

`audio_stream_probe.py` makes a short, independent listener connection to the
public HTTP(S) stream and asks FFmpeg to decode the received audio. This is a
stronger acceptance check than an HTTP status or byte-count test: it requires
an audio stream to be present, the decoder to exit successfully, and the
decoded timeline to reach at least 90% of the requested sample window.

The probe also runs FFmpeg `silencedetect` at -50 dB with a 0.5-second
detection window. More than three seconds of continuous silence fails the
probe by default, including silence that continues to the end of the sample.
Override the threshold with `--max-silence-seconds` or
`RF983_WATCHDOG_MAX_SILENCE_SECONDS`. Silence metrics and the configured limit
are included in the private report.

It does not prove that every listener can connect, that the stream stays
healthy after the sample, that metadata is correct, or that the service is
ready for 24/7 operation.

## Requirements

- Python 3.10 or newer.
- FFmpeg available on PATH (or provide `--ffmpeg`).
- A real public listener URL. Do not use the private Icecast source URL.

## Run a decode probe

```sh
STREAM_URL='https://YOUR-PUBLIC-LISTENER/mount' \
  python3 ops/audio_stream_probe.py --duration 30 --timeout 50 \
  --report /var/tmp/rf983-audio-probe.json
```

The duration is bounded to 1–86400 seconds (up to 24 hours). Timeout must exceed the duration and may be up to 90000 seconds. Long runs should be launched inside a persistent terminal session (for example, `tmux`) on the RF983-controlled host. A 24-hour run is a sustained single-connection decode test, not a guarantee of future uptime.
The report contains the requested and decoded duration, elapsed time, decoder
name, a single-connection count and silence metrics. It never records the
stream URL. Report files are created with mode 0600 and atomically replaced.

Exit codes:
- `0`: FFmpeg decoded the required sample window and continuous silence stayed within the configured limit.
- `1`: invalid configuration, connection/decode failure, excessive continuous silence, timeout or report error.
- `2`: no URL supplied.

## Acceptance sequence

1. Run the deployment preflight on the target host.
2. Confirm local playout status and authenticated control API health.
3. Run the short decode probe from a machine outside the broadcast host.
4. Run the separate long-duration `stream_soak_test.py` for continuity.
5. Run `listener_load_test.py` conservatively for a bounded connection smoke test.
6. Preserve timestamped reports and investigate any gaps or failures.

A decode probe is a point-in-time sample. A successful sample is not a capacity
test, a monitoring service, or evidence of long-duration reliability.
