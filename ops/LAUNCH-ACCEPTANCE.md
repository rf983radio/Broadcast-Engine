# RF983 RADIO — ordered launch acceptance

Use this command for the final launch rehearsal after the website has been
deployed and the self-hosted broadcast host has been configured. It combines
the static public-website audit, a real public HTTPS reachability probe, and
the existing full operational acceptance sequence in one ordered, fail-closed
command.

## Run on the RF983-controlled host

Run as the dedicated `rf983` account with the protected runtime environment
loaded. Set `STREAM_URL` to the actual public listener URL; do not put source
credentials or operator tokens in browser configuration.

```sh
sudo -u rf983 -H bash -lc '
  set -a
  . /etc/rf983/rf983.env
  set +a
  test -n "${STREAM_URL:-}" || { echo "STREAM_URL is required" >&2; exit 2; }
  test -n "${RF983_PUBLIC_STREAM_URL:-}" || { echo "RF983_PUBLIC_STREAM_URL is required" >&2; exit 2; }
  test "$RF983_PUBLIC_STREAM_URL" = "$STREAM_URL" || { echo "Public monitor stream URL must match STREAM_URL" >&2; exit 2; }
  test -n "${RF983_PUBLIC_WEBSITE_URL:-}" || { echo "RF983_PUBLIC_WEBSITE_URL is required" >&2; exit 2; }
  python3 /opt/rf983/Broadcast-Engine/ops/launch_acceptance.py \
    --site-root /var/www/rf983 \
    --media-root /var/lib/rf983/media \
    --output-dir /var/lib/rf983/acceptance \
    --soak-seconds 360 --listeners 5 --audio-seconds 30
'
```

Replace the website document root and stream URL with the real values for the
RF983-controlled deployment. The protected environment must enable
`RF983_REQUIRE_MEDIA_RIGHTS=1` and point to the private, owner-only rights
registry for India (`IN`).

## Shared public listener identity

The launch runner's `STREAM_URL` and the independent monitor/watchdog's
`RF983_PUBLIC_STREAM_URL` must be set to the exact same public HTTPS
`/stream` URL. The runner rejects a mismatch before starting any acceptance
work, and the launch command above requires both values. This prevents a
false-positive launch result where the browser/player and the independent
monitor are checking different listener mounts. Do not include source
credentials in either value.

## Execution order

1. Audit the deployed website's required files, local resource graph, HTTPS
   stream/API endpoint configuration and public-config secret hygiene.
2. If the website audit is NO_GO or cannot run, stop the sequence. No live
   acceptance checks are started.
3. If the static audit passes, probe `RF983_PUBLIC_WEBSITE_URL` over HTTPS.
   Require valid TLS, a successful response, HTML content and HTTPS-only
   redirects. A missing URL or failed probe stops the sequence.
4. Only after both website gates pass, run the existing full operational acceptance:
   host/runtime readiness, runtime rights enforcement, fresh state and media
   backups, isolated recovery drills, operator audit-chain integrity, incident
   source availability, and the full production release evidence gate.
5. Return one combined GO/NO_GO JSON result. The output omits private evidence
   directory paths and does not echo stream URLs or credentials.

## Public stream soak contract

The continuous stream soak now requires an absolute HTTPS listener URL on the
standard HTTPS port, rejects embedded credentials/query strings/fragments and
refuses redirects that downgrade to HTTP or introduce URL credentials. It
accepts only audio media types (`audio/*`, `application/ogg`,
`application/x-ogg`, or `application/octet-stream`), then measures byte
delivery on one connection for the requested interval. HTML and JSON responses
cannot satisfy the soak gate merely by returning bytes.

The soak remains a transport-continuity check, not an audio decoder. The
separate FFmpeg audio probe must still decode the public stream and enforce the
configured continuous-silence threshold. The soak report deliberately records
the normalized media type, not the full response header or listener URL.

## Safety and limits

This is an acceptance runner, not a deployment tool. It does not start, stop,
restart or configure Icecast, FFmpeg, Nginx, systemd, the scheduler or any
other service. It does not edit the website, media library, rights registry,
playlists or firewall. Recovery drills use isolated temporary targets. The
public listener tests make real read-only listener connections and may run for
several minutes.

A GO is a point-in-time result for the supplied host, website, rights,
recovery and public-listener evidence. It does not prove 24/7 uptime, legal
validity of agreements, domain ownership, long-term capacity or zero-cost
hosting. Never fabricate evidence or reuse stale reports. Re-run against the
actual deployed website, target host, cleared catalogue and public stream
immediately before launch. A passing CI suite alone is not a production GO.
