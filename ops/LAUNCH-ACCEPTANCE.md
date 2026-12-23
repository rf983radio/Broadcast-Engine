# RF983 RADIO — ordered launch acceptance

Use this command for the final launch rehearsal after the website has been
deployed and the self-hosted broadcast host has been configured. It combines
the static public-website audit, a real public HTTPS reachability probe, a
read-only public live-status API contract probe, and the existing full
operational acceptance sequence in one ordered, fail-closed command.

## Run on the RF983-controlled host

Run as the dedicated `rf983` account with the protected runtime environment
loaded. Set `RF983_PUBLIC_STREAM_URL` to the actual public listener URL,
`RF983_PUBLIC_API_BASE_URL` to the public API origin, and
`RF983_PUBLIC_WEBSITE_URL` to the deployed public website URL. The API URL must
match the deployed website's `apiBaseUrl` exactly. The launch
runner and endpoint audit share `RF983_PUBLIC_STREAM_URL`; if the legacy
`STREAM_URL` alias is also present, it must match exactly.

Set `RF983_EXPECTED_WEBSITE_SOURCE_REVISION` to the full Git commit SHA of
the approved `rf983radio/RF983-Radio` release that was used to create the
deployed website's `website-release-manifest.json`. The launch runner compares
that expected revision with the source revision inside the verified deployed
manifest. A missing, malformed or different revision is NO_GO before public
website, API, content or operational probes can proceed. Do not use the
Broadcast-Engine commit here; this value identifies the website repository
release. Do not put source credentials or operator tokens in browser
configuration.

```sh
sudo -u rf983 -H bash -lc '
  set -a
  . /etc/rf983/rf983.env
  set +a
  test -n "${RF983_PUBLIC_STREAM_URL:-}" || { echo "RF983_PUBLIC_STREAM_URL is required" >&2; exit 2; }
  test -n "${RF983_PUBLIC_API_BASE_URL:-}" || { echo "RF983_PUBLIC_API_BASE_URL is required" >&2; exit 2; }
  test -n "${RF983_PUBLIC_WEBSITE_URL:-}" || { echo "RF983_PUBLIC_WEBSITE_URL is required" >&2; exit 2; }
  test -n "${RF983_EXPECTED_WEBSITE_SOURCE_REVISION:-}" || { echo "RF983_EXPECTED_WEBSITE_SOURCE_REVISION is required" >&2; exit 2; }
  python3 /opt/rf983/Broadcast-Engine/ops/launch_acceptance.py \
    --site-root /var/www/rf983 \
    --media-root /var/lib/rf983/media \
    --output-dir /var/lib/rf983/acceptance \
    --soak-seconds 360 --listeners 5 --audio-seconds 30
'
```

Replace the website document root and all three public URLs with the real values
for the RF983-controlled deployment. The stream URL must be identical in the
website's `config.js` and `RF983_PUBLIC_STREAM_URL`. The protected environment must enable
`RF983_REQUIRE_MEDIA_RIGHTS=1` and point to the private, owner-only rights
registry for India (`IN`).

## Execution order

1. Audit the deployed website's required files, local resource graph, HTTPS
   stream/API endpoint configuration and public-config secret hygiene.
2. If the website audit is NO_GO or cannot run, stop the sequence. No live
   acceptance checks are started.
3. If the static audit passes, probe `RF983_PUBLIC_WEBSITE_URL` over HTTPS.
   Require valid TLS, a successful response, HTML content and HTTPS-only
   redirects. A missing URL or failed probe stops the sequence.
4. Only after both website gates pass, request the public `/api/live` endpoint
   over verified HTTPS. Require HTTP 200, JSON content type, a bounded response,
   and the documented public-field allowlist schema. Unknown fields (including
   credentials or private operational data), malformed types, redirects and
   transport failures fail closed. The probe is read-only and sends no token.
5. Only after the public website and live API gates pass, probe both
   read-only public content feeds over HTTPS. Validate the seven-day response
   range, bounded JSON schema, schedule item timestamps, and Malayalam-only
   news language. Empty feeds are allowed; endpoint failures or malformed data
   stop the sequence.
6. Only after all four public-facing gates pass, run the full operational
   acceptance. Its first local gate requires a synchronized host clock: systemd
   must report `NTPSynchronized=yes`, or chrony must report a normal leap status
   and an absolute measured offset within 0.5 seconds by default. It then checks
   host/runtime readiness, runtime rights enforcement, fresh state and media
   backups, isolated recovery drills, operator audit-chain integrity, incident
   source availability, a fresh decoded-audio/silence watchdog snapshot, and the
   full production release gate. Missing, malformed, stale or unhealthy evidence
   blocks the release gate.
7. Return one combined GO/NO_GO JSON result. The output omits private evidence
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

A GO is a point-in-time result for the supplied host, website, public live API,
rights, recovery and public-listener evidence. It does not prove 24/7 uptime, legal
validity of agreements, domain ownership, long-term capacity or zero-cost
hosting. Never fabricate evidence or reuse stale reports. Re-run against the
actual deployed website, target host, cleared catalogue and public stream
immediately before launch. A passing CI suite alone is not a production GO.


## Public schedule and Malayalam-news feed contract gate

The ordered launch runner now probes both public content endpoints after the
`/api/live` contract and before expensive operational acceptance. It requests
an HTTPS read-only seven-day window and requires HTTP 200, JSON content, bounded
responses, a valid range, and well-formed schedule/news items. Items overlapping
either edge of the requested window are valid even when their start or end falls
just outside it; items wholly outside the window fail closed. Programme items
must be `programme`; news items must be Malayalam (`ml`). Empty feeds are valid
before programmes or bulletins are published; the gate proves endpoint/schema
readiness, not that editorial content exists, is accurate, or is rights-cleared.
Redirects, malformed timestamps, duplicate scheduled occurrences, private fields, and non-
Malayalam news entries fail closed. Each item's explicit IANA timezone must
agree with the UTC offsets on both its start and end timestamps; duplicate
occurrences are compared as UTC instants so alternate offset spellings cannot
bypass the duplicate check. The probe sends no operator token and does not echo
URLs or feed content in its report.

## Fresh public-audio watchdog requirement

Full operational acceptance additionally requires a separate, fresh watchdog
status snapshot. The watchdog must identify itself as `rf983-stream-watchdog`,
have at least one completed check, be available and not stale, report
`healthy`, and show that its last sample decoded audio and ran the silence
check. A readable historical incident log alone is not evidence that the
listener stream is healthy now. The evidence bundle stores only an allowlisted
status summary, not listener URLs, FFmpeg command lines, credentials, or raw
diagnostics. Freshness is controlled by
`RF983_WATCHDOG_STATUS_MAX_AGE` (default 120 seconds).

## Mandatory host clock synchronization gate

The full operational acceptance sequence begins with the read-only host clock
synchronization audit, before host readiness, rights, backup/recovery, watchdog
or public-stream release checks. The required check is named
`host_clock_synchronization`; its evidence is written to the private
`host-clock-sync.json` artifact. If systemd cannot confirm
`NTPSynchronized=yes`, the audit may use `chronyc tracking` and requires a
normal leap status plus an absolute measured offset no greater than the
configured threshold (0.5 seconds by default). If neither supported interface
proves synchronization, or the audit raises an error, acceptance is NO_GO and
the public-stream release checks are not run. See
[HOST-CLOCK-SYNCHRONIZATION.md](HOST-CLOCK-SYNCHRONIZATION.md) for the read-only
audit contract and threshold override. This is a point-in-time gate; it does
not configure NTP or guarantee future synchronization.


## Per-gate evidence freshness (26 December release control)

Every detailed section in the five-gate report carries its own timezone-aware
`checked_at` timestamp. The launch-day verifier validates each timestamp
against the same maximum evidence age and future-clock tolerance as the bundle
timestamp. A fresh wrapper timestamp cannot make an older website, API, content
or operational check appear current. Timestamps are captured when each gate
finishes, not retroactively copied from the final bundle timestamp. Missing,
malformed, stale or future-dated section timestamps are NO_GO. A passing
freshness verifier validates the supplied evidence only; it never substitutes
for running the underlying probes or obtaining the required human sign-offs.
