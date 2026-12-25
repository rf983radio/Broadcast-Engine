# RF983 RADIO — Media audit and deployment preflight

These tools provide launch-gate evidence for the existing automation and control components. They do not start audio playback or prove a public stream exists.

## Media audit (requires FFmpeg)

Install FFmpeg and ffprobe on the audit host, then run:

```sh
python3 ops/media_audit.py /var/lib/rf983/media --timeout 180 --json-out media-audit.json
```

Every supported audio file is inspected with ffprobe and fully decoded by FFmpeg with error detection enabled. The report includes codec, sample rate, channel count, duration, pass/fail totals and a bounded error message. Exit codes: 0 all files pass, 1 at least one file fails, 2 tool or invocation problem.

This is a technical decode check, not a copyright, language, editorial, loudness, clipping, or subjective-quality check. A successful decode does not prove the file can be streamed to listeners.

## Deployment preflight

Run from the repository root after setting the deployment environment:

```sh
python3 ops/preflight.py
python3 ops/preflight.py --require-stream
```

Checks include Python version, FFmpeg/ffprobe presence, writable data and media directories, SQLite quick_check (when the database exists), operator-token length, API bind exposure warning, and stream-source URL presence. The source URL is never printed because it may contain credentials.

The stream-source check is configuration-only. It does not connect to Icecast or prove that a mount can accept audio. `--require-stream` makes missing or invalid source configuration a hard failure.

### Strict December 27 production configuration gate

After the RF983-controlled website, stream endpoint, Icecast source and India
media-rights registry have been configured, run this additional fail-closed
check on the broadcast host:

```sh
sudo -u rf983 -H bash -lc '
  set -a
  . /etc/rf983/rf983.env
  set +a
  python3 /opt/rf983/Broadcast-Engine/ops/deployment_preflight.py --production
'
```

The production profile requires:
- Explicit public HTTPS website origins, including the configured website origin.
- A real public HTTPS website URL and public `/stream` listener URL; any
  legacy `STREAM_URL` value must match the canonical listener exactly.
- India broadcast-rights enforcement enabled, territory `IN`, and an
  existing rights registry that is not world-accessible or group-writable.
- A configured RF983 Cloud network interface and a complete Icecast source
  URL. Secret-bearing source URLs are never printed.
- The operator API remains loopback-only.

The check validates configuration and registry-file protection only. It does
not validate the legal sufficiency of licences, connect to Icecast, resolve
DNS, test TLS, inspect whether the named network interface is present, start
services, or prove that the public stream carries audio. Continue with the
ordered live launch acceptance after this preflight passes.

## Security and readiness limits

- Keep source credentials and operator tokens in protected environment files; never commit them.
- A non-loopback API bind is warned because the current API needs a TLS reverse proxy and further security review before public exposure.
- Media audit and preflight are point-in-time checks.
- Passing both tools does not demonstrate continuous playback, schedule transitions, metadata synchronization, listener capacity, cloud deployment, or 24/7 uptime.


## Playout handling of unusable music entries

The playout supervisor places a music item into the existing recent-play
cooldown when its media path cannot be resolved or its configured media
integrity probe rejects the file before decoding begins. This prevents one
missing or corrupt catalogue entry from being selected on every scheduler
iteration and starving healthy tracks later in the playlist. Scheduled news,
fallback audio, and intentional operator/news preemptions are not added to
music history by this preflight-failure path. The cooldown uses the existing persistent SQLite play-history store; it does
not create a separate quarantine database or disable or delete the catalogue
entry. Operators should still repair or
disable persistently bad media after reviewing the media audit.
