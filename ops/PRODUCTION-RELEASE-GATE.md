# RF983 RADIO — Production release gate

`ops/production_gate.py` is the final evidence aggregator for a release decision. It consumes reports produced by the existing host acceptance, independent monitor, stream soak, concurrent-listener smoke test, media decode audit, India broadcast-rights audit and independent public audio decode probe tools. It does not start services, contact a provider, or create evidence itself.

## Mandatory broadcast-rights evidence

The release runner invokes the fail-closed rights audit against the configured automation database and operator-maintained registry, then performs a separate Part 5 content-governance audit over every enabled catalogue item. For manual evidence collection, run it against the same catalogue snapshot:

```sh
python3 ops/media_rights.py --database "$RF983_AUTOMATION_DB" --registry /etc/rf983/media-rights.json --territory IN --json-out /var/tmp/rf983-rights-audit.json
```

A rights report is mandatory input to `production_gate.py`; missing, stale, wrong-territory, incomplete or failing evidence produces NO_GO. The default territory is India (`IN`). The rights audit validates supplied metadata only, not the legal validity of the underlying agreements. The gate also validates the report schema and requires a findings list with no error-severity entries; contradictory clean summaries fail closed.

The automated `release_evidence_runner.py` adds a configuration prerequisite before collecting evidence: the loaded runtime environment must set `RF983_REQUIRE_MEDIA_RIGHTS=1`, point `RF983_MEDIA_RIGHTS_REGISTRY` at an existing regular file through an absolute path with no symbolic-link components, and use `RF983_MEDIA_RIGHTS_TERRITORY` for the station territory. The runner passes that exact same registry and territory to the audit and final gate. On POSIX, the registry must be owner-only and must not grant any group or world permissions. This prevents a release audit from passing while continuous playout has rights enforcement disabled or is configured for a different territory.

Load the protected runtime environment before invoking the automated runner:

```sh
set -a
. /etc/rf983/rf983.env
set +a
test "${RF983_REQUIRE_MEDIA_RIGHTS}" = "1"
python3 ops/release_evidence_runner.py
```

The example environment intentionally defaults runtime enforcement to disabled for development compatibility. Production release evidence refuses to start until the operator explicitly enables both rights enforcement and content governance. The rights registry must be independently checked against actual agreements; the separate content-governance audit must contain current approvals for every enabled music/news asset.

## Mandatory Part 5 content-governance evidence

Production release requires `RF983_REQUIRE_CONTENT_GOVERNANCE=1` in the same protected runtime environment used by playout. The release runner invokes `ops/content_governance_preflight.py` against the configured automation database and media root, using the exact `RF983_MEDIA_RIGHTS_TERRITORY` value. The preflight must find at least one enabled catalogue item, validate every enabled track/news item against its registered media path and current file hash, and return zero failures. Missing, stale, wrong-territory, unregistered, revoked, expired, path-mismatched or unreviewed content produces NO_GO.

The content-governance report is a separate, eighth evidence document. It is timestamped, included in the private SHA-256 evidence manifest, checked for freshness and territory by `production_gate.py`, and summarized as `content_governance_clearance` in the redacted decision. The station-wide rights registry and the Part 5 content-governance database are independent controls: both must pass. Neither registry authenticates the underlying legal agreement; human review of source permissions and media rights remains mandatory.

Run the preflight manually against the same database and media root:

```sh
python3 ops/content_governance_preflight.py \
  --database "$RF983_AUTOMATION_DB" \
  --media-root "$RF983_MEDIA_ROOT" \
  --territory "$RF983_MEDIA_RIGHTS_TERRITORY"
```

Do not set the production flag to 1 until the catalogue has been populated and each enabled item has been individually reviewed and approved. The example defaults to 0; that is intentionally not a production-ready setting.

## Verify the installed audio toolchain

Before configuring the publisher, run the isolated FFmpeg round-trip check on the target host:

```sh
python3 ops/audio_toolchain_smoke.py --json
```

This generates a one-second synthetic tone in a temporary directory, encodes it with the installed `libmp3lame` encoder, and independently probes the resulting MP3 with `ffprobe`. The temporary file is removed automatically. A failure means the host toolchain is not ready; do not treat the presence of an encoder name in FFmpeg's capability list as proof that MP3 output works. This is a local toolchain check only: it does not contact Icecast, verify a public listener, or replace the actual-media decode and public-stream evidence below.

## Collect evidence on the target host

Run each underlying check against the same deployment and media snapshot. Keep the original reports private because they may contain internal paths or operational details.

```sh
python3 ops/host_acceptance.py > /var/tmp/rf983-host.json
python3 ops/continuous_monitor.py --once --report /var/tmp/rf983-monitor.json
python3 ops/stream_soak_test.py --url "$STREAM_URL" --duration 360 --report /var/tmp/rf983-soak.json
python3 ops/listener_load_test.py --url "$STREAM_URL" --listeners 5 --report /var/tmp/rf983-listeners.json
python3 ops/media_audit.py "$RF983_MEDIA_ROOT" --json-out /var/tmp/rf983-media.json
python3 ops/media_rights.py --database "$RF983_AUTOMATION_DB" --registry /etc/rf983/media-rights.json --territory IN --json-out /var/tmp/rf983-rights.json
python3 ops/content_governance_preflight.py --database "$RF983_AUTOMATION_DB" --media-root "$RF983_MEDIA_ROOT" --territory "$RF983_MEDIA_RIGHTS_TERRITORY" > /var/tmp/rf983-content-governance.json
python3 ops/audio_stream_probe.py --url "$STREAM_URL" --duration 30 --timeout 50 --report /var/tmp/rf983-audio.json
```

The monitor, host acceptance and FFmpeg audio decode reports must be fresh and timezone-aware. The default maximum evidence age is 24 hours. The default continuous stream soak is six minutes and the listener smoke test requires at least two successful concurrent connections. The listener report must also include a non-empty, duplicate-free list of normalized audio media types; HTML, JSON, missing, malformed, or mixed invalid content types fail the final production gate even if all HTTP connections returned success. The stream-soak and concurrent-listener reports share one strict media-type validator: accept a syntactically valid normalized `audio/subtype` token or exactly `application/ogg` or `application/x-ogg`; generic `application/octet-stream` is rejected because it does not identify audio. Parameters, whitespace, malformed subtype tokens, and other application types are rejected; a successful HTTP response alone is never audio evidence. The media library must contain at least one supported audio file and every audited file must decode successfully. The public listener must also decode at least 90% of a 30-second FFmpeg sample; the gate default requires a requested sample of at least 20 seconds. The probe runs FFmpeg `silencedetect` at -50 dB with a 0.5-second detection window. The default release limit is no more than 3 seconds of continuous silence, including silence that continues to the end of the sample. The probe report must explicitly contain silence metrics; older decode-only reports fail closed.

## Make the release decision

```sh
python3 ops/production_gate.py \
  --host-report /var/tmp/rf983-host.json \
  --monitor-report /var/tmp/rf983-monitor.json \
  --soak-report /var/tmp/rf983-soak.json \
  --listener-report /var/tmp/rf983-listeners.json \
  --media-report /var/tmp/rf983-media.json \
  --rights-report /var/tmp/rf983-rights.json --rights-territory IN \
  --audio-report /var/tmp/rf983-audio.json \
  --content-governance-report /var/tmp/rf983-content-governance.json \
  --part5-report /var/lib/rf983/acceptance/part5-readiness.json \
  --min-audio-seconds 20 \
  --max-silence-seconds 3 \
  --report /var/lib/rf983/acceptance/release-decision.json
```

Exit codes: `0` = GO, `1` = NO_GO because one or more acceptance checks failed, `2` = invalid/missing evidence or invocation error. The generated decision report is deliberately redacted: it records gate names and outcomes, not raw source reports, stream URLs, credentials or file paths.

## What GO means — and does not mean

A GO means only that the supplied, recent evidence met the configured gates at evaluation time, including a bounded FFmpeg decode of the actual public listener. It is not a capacity certification, full-programme editorial approval, a 24/7 uptime guarantee, proof of a successful cloud deployment, or proof that hosting is genuinely free. The listener test is a bounded connection smoke test; the stream soak measures byte delivery. Preserve the original evidence and run a longer supervised soak before public launch.

Never fabricate reports or reuse old evidence. Run the checks on the actual target host, actual public listener and actual media library.

## Fail-closed input validation

The release gate rejects malformed evidence rather than trying to repair it:

- All nine evidence documents must be JSON objects and must be present: host, monitor, stream soak, concurrent listeners, media decode, broadcast rights, public audio decode, full-catalogue content governance, and the separate Part 5 source-permission/evidence-provenance report. The rights report must be fresh, target the required territory, cover every enabled catalogue asset, and contain zero rights errors.
- Host evidence must contain exactly one `public_stream` check; missing or duplicate checks fail.
- Every evidence timestamp must include a timezone, must not be more than 60 seconds in the future, and must be within the configured age.
- Thresholds must be finite and within supported bounds. Evidence age is capped at 30 days, stream soak at seven days, concurrent listener sample size at 100, and continuous silence at 0.5–120 seconds.
- Public audio evidence must include a successful decode, an explicit silence-check marker, internally consistent silence totals, and a longest silence no greater than both the probe-reported and release-gate limits.
- Listener/media counts must be non-negative integers (booleans are not counts); listener successes must equal attempts, and media pass/fail totals must be internally consistent.
- Source reports are not copied into the decision report. URLs, paths and raw report details stay out of the redacted decision.
- Duplicate JSON object keys are rejected at every nesting level; contradictory duplicate fields cannot be silently resolved using last-key-wins parsing.
- The release evidence runner applies the same recursive duplicate-key rejection and 2 MiB regular-file bound while ingesting each producer report, before rewriting it into the private evidence bundle.

Run the complete regression suite after changing the gate:

```sh
python -m unittest ops.tests.test_production_gate -v
python -m unittest discover -s ops/tests -v
```

A successful unit test run verifies the decision logic against fixtures only. It does not generate real host, stream, listener or media evidence.


## Public website deployment prerequisite

Before the public launch, run the static deployment audit against the actual
website document root:

~~~sh
sudo -u rf983 python3 /opt/rf983/Broadcast-Engine/ops/website_deployment_audit.py \
  --site-root /var/www/rf983 --json
~~~

A NO_GO blocks launch until the deployed HTML/CSS resource graph and public
HTTPS endpoint configuration are corrected. This is a separate prerequisite;
it does not replace the nine fresh evidence reports required below. See
[Public website deployment audit](WEBSITE-DEPLOYMENT-AUDIT.md) for checks and
limitations.

## Private evidence path contract

The automated runner requires absolute media and evidence-output paths and
rejects symbolic links in every existing path component for the media root,
runtime rights registry, evidence directory and generated evidence artifacts.
It repeats the evidence-directory check after creation, requires the output
directory to be owner-only on POSIX, and writes JSON artifacts with owner-only
permissions using temporary-file replacement. Existing artifact targets must
be regular files. This prevents a symlinked parent directory from redirecting
release evidence or causing the media audit to inspect an unintended tree.

These checks are filesystem path safeguards, not protection against a
privileged local attacker racing directory replacement between validation and
use. Run the release runner as the dedicated RF983 account in directories
owned by that account and not writable by other users. Preserve the evidence
directory on RF983-controlled storage; the integrity manifest detects later
content changes but does not authenticate who created the reports.

The concurrent-listener smoke-test report uses a pinned directory descriptor,
rejects symlinked path components and unsafe existing targets, and is written
with owner-only permissions through a flushed and fsynced temporary file before
atomic replacement. The report path must be absolute and normalized.


## Ordered launch acceptance command

For the final launch rehearsal, use the single ordered command documented in
[Launch acceptance](LAUNCH-ACCEPTANCE.md). It runs the deployed website audit
first and only proceeds to the existing host, recovery, rights and public
stream acceptance sequence after the website returns GO:

~~~sh
python3 ops/launch_acceptance.py --site-root /var/www/rf983 \\
  --media-root /var/lib/rf983/media \\
  --output-dir /var/lib/rf983/acceptance \\
  --soak-seconds 360 --listeners 5 --audio-seconds 30
~~~

Run it as the dedicated `rf983` account with the protected runtime environment
loaded and the actual public `STREAM_URL` set. Exit 0 is GO, 1 is NO_GO, and 2
means the command could not start. This orchestration does not start or
configure services and does not weaken any existing release requirement.


## Evidence file input protection

`production_gate.py` requires every evidence report path to be absolute,
rejects symbolic links in all existing path components, opens the final file
without following a symlink where supported, verifies that the opened object is
a regular file, and enforces the 2 MiB limit while reading (not only before
opening). Malformed JSON and non-object documents are rejected. Keep all
evidence in RF983-owned directories that are not writable by untrusted local
users.

These checks protect evidence-file selection and bounded parsing; they do not
authenticate the report producer or prevent a privileged local attacker from
racing replacement of ancestor directories. The release decision still depends
on fresh, independently generated evidence from the actual RF983 host and
public listener.


## Public audio probe transport hardening

The FFmpeg public audio probe accepts HTTPS only, rejects embedded credentials,
query strings, fragments and non-standard ports, and explicitly allowlists only
the HTTP(S)/TCP/TLS/crypto protocols required for the public listener. This
prevents accidentally placing URL tokens in process arguments and blocks
FFmpeg from switching to local-file, device or unrelated protocol handlers.
Use a credential-free public HTTPS /stream URL. This is defense in depth; it
does not replace DNS/TLS validation, redirect destination controls, or network
egress restrictions on the RF983 host.

## Separate Part 5 source-permission and provenance evidence

The final production decision requires a ninth, independent Part 5 report. Generate
it from the same database, media root, rights registry, territory and private
evidence root used by the release runner:

```sh
python3 ops/part5_launch_readiness.py \\
  --database "$RF983_AUTOMATION_DB" \\
  --media-root "$RF983_MEDIA_ROOT" \\
  --rights-registry /etc/rf983/media-rights.json \\
  --territory IN \\
  --evidence-root /var/lib/rf983/part5-evidence \\
  --source-permissions-manifest /etc/rf983/source-permissions.json \\
  > /var/lib/rf983/acceptance/part5-readiness.json
```

The report must be fresh, target the same territory, pass the complete exact
Part 5 check inventory, and explicitly keep `broadcast_authorized: false`.
A Part 5 readiness result is not permission to broadcast; whole-project
approval and all other production gates remain mandatory. Never synthesize or
copy a prior report to satisfy this input.

## Protect the redacted decision artifact

When `--report` is supplied, `production_gate.py` writes the redacted
decision through a descriptor-relative, no-follow path walk and an atomic
same-directory replacement. The destination directory must already exist,
be owned by the current operator, and have no group/world permissions. An
existing destination must be a private, single-link regular file. The report
is created with mode `0600`, flushed and fsynced before publication, and the
directory is fsynced after replacement. Missing directories, symlinked path
components, hard-linked destinations and unsafe directory permissions return
exit code 2 rather than writing an artifact to an ambiguous location.

Use a dedicated private directory, for example `/var/lib/rf983/acceptance`,
owned by `rf983` with mode `0700`. This protects the decision output only;
the source evidence reports must still be protected and independently
generated as described above.

