# RF983 RADIO — Public audio stream validation

## FFmpeg audio decode probe

`audio_stream_probe.py` makes a short, independent listener connection to the
public HTTPS stream and asks FFmpeg to decode the received audio. This is a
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
RF983_PUBLIC_STREAM_URL='https://YOUR-PUBLIC-LISTENER/mount' \
  python3 ops/audio_stream_probe.py --duration 30 --timeout 50 \
  --report /var/tmp/rf983-audio-probe.json
```

The duration is a finite numeric value bounded to 1–86400 seconds (up to 24 hours). Timeout must be a finite numeric value, exceed the duration and may be up to 90000 seconds. Boolean, non-numeric, NaN and infinite values are rejected before FFmpeg is started. Long runs should be
launched inside a persistent terminal session (for example, `tmux`) on the
RF983-controlled host. A 24-hour run is a sustained single-connection decode
test, not a guarantee of future uptime.

The report contains the requested and decoded duration, elapsed time, decoder
name, a single-connection count and silence metrics. It never records the
stream URL. Report files are created with mode 0600 and atomically replaced.

## Continuous connection soak test

`stream_soak_test.py` holds one public HTTPS listener connection open for a
bounded duration and measures received bytes and average transfer rate. It
rejects redirects that downgrade HTTPS, use a non-standard port, add embedded
credentials, or introduce query/fragment data. It also rejects non-audio
content types, early stream termination, and average throughput below the
configured floor.

The default minimum is 16 kbit/s. This is a conservative transport-continuity
floor, not a statement of the station's configured encoder bitrate. Set a
different threshold with `--min-kbit-s` or
`RF983_STREAM_SOAK_MIN_KBIT_S` after checking the actual encoder and stream
format. The report is atomically written with owner-only mode 0600 and omits
the listener URL.

```sh
RF983_PUBLIC_STREAM_URL='https://YOUR-PUBLIC-LISTENER/mount' \
  python3 ops/stream_soak_test.py --duration 3600 --timeout 15 \
  --min-kbit-s 16 --report /var/tmp/rf983-stream-soak.json
```

The soak test verifies transport continuity and byte throughput only. It does
not decode audio; run the FFmpeg decode probe separately. A successful
single-connection soak also does not prove concurrent-listener capacity or
24/7 reliability.

## Acceptance sequence

1. Run the deployment preflight on the target host.
2. Confirm local playout status and authenticated control API health.
3. Run the short decode probe from a machine outside the broadcast host.
4. Run the separate long-duration `stream_soak_test.py` for continuity.
5. Run `listener_load_test.py` conservatively for a bounded connection smoke test.
6. Preserve timestamped reports and investigate any gaps or failures.

A decode probe is a point-in-time sample. A successful sample is not a
capacity test, a monitoring service, or evidence of long-duration reliability.


### HTTPS redirect downgrade protection

The public FFmpeg decode probe uses an explicit protocol allowlist containing
HTTPS and its required transport protocols, but not plain HTTP. A listener
redirect that attempts to downgrade the probe from HTTPS to HTTP therefore
fails closed. The probe still does not prove DNS ownership, certificate
trust-chain policy beyond FFmpeg's TLS behaviour, or continuous availability.
