# RF983 RADIO — Production release gate

`ops/production_gate.py` is the final evidence aggregator for a release decision. It consumes reports produced by the existing host acceptance, independent monitor, stream soak, concurrent-listener smoke test, media decode audit and independent public audio decode probe tools. It does not start services, contact a provider, or create evidence itself.

## Collect evidence on the target host

Run each underlying check against the same deployment and media snapshot. Keep the original reports private because they may contain internal paths or operational details.

```sh
python3 ops/host_acceptance.py > /var/tmp/rf983-host.json
python3 ops/continuous_monitor.py --once --report /var/tmp/rf983-monitor.json
python3 ops/stream_soak_test.py --url "$STREAM_URL" --duration 360 --report /var/tmp/rf983-soak.json
python3 ops/listener_load_test.py --url "$STREAM_URL" --listeners 5 --report /var/tmp/rf983-listeners.json
python3 ops/media_audit.py "$RF983_MEDIA_ROOT" --json-out /var/tmp/rf983-media.json
python3 ops/audio_stream_probe.py --url "$STREAM_URL" --duration 30 --timeout 50 --report /var/tmp/rf983-audio.json
```

The monitor, host acceptance and FFmpeg audio decode reports must be fresh and timezone-aware. The default maximum evidence age is 24 hours. The default continuous stream soak is six minutes and the listener smoke test requires at least two successful concurrent connections. The media library must contain at least one supported audio file and every audited file must decode successfully. The public listener must also decode at least 90% of a 30-second FFmpeg sample; the gate default requires a requested sample of at least 20 seconds.

## Make the release decision

```sh
python3 ops/production_gate.py \
  --host-report /var/tmp/rf983-host.json \
  --monitor-report /var/tmp/rf983-monitor.json \
  --soak-report /var/tmp/rf983-soak.json \
  --listener-report /var/tmp/rf983-listeners.json \
  --media-report /var/tmp/rf983-media.json \
  --audio-report /var/tmp/rf983-audio.json \
  --min-audio-seconds 20 \
  --report /var/tmp/rf983-release-decision.json
```

Exit codes: `0` = GO, `1` = NO_GO because one or more acceptance checks failed, `2` = invalid/missing evidence or invocation error. The generated decision report is deliberately redacted: it records gate names and outcomes, not raw source reports, stream URLs, credentials or file paths.

## What GO means — and does not mean

A GO means only that the supplied, recent evidence met the configured gates at evaluation time, including a bounded FFmpeg decode of the actual public listener. It is not a capacity certification, full-programme editorial approval, a 24/7 uptime guarantee, proof of a successful cloud deployment, or proof that hosting is genuinely free. The listener test is a bounded connection smoke test; the stream soak measures byte delivery. Preserve the original evidence and run a longer supervised soak before public launch.

Never fabricate reports or reuse old evidence. Run the checks on the actual target host, actual public listener and actual media library.

## Fail-closed input validation

The release gate rejects malformed evidence rather than trying to repair it:

- All five evidence documents must be JSON objects and must be present.
- Host evidence must contain exactly one `public_stream` check; missing or duplicate checks fail.
- Every evidence timestamp must include a timezone, must not be more than 60 seconds in the future, and must be within the configured age.
- Thresholds must be finite and positive. Evidence age is capped at 30 days, stream soak at seven days, and concurrent listener sample size at 100.
- Listener/media counts must be non-negative integers (booleans are not counts); listener successes must equal attempts, and media pass/fail totals must be internally consistent.
- Source reports are not copied into the decision report. URLs, paths and raw report details stay out of the redacted decision.

Run the complete regression suite after changing the gate:

```sh
python -m unittest ops.tests.test_production_gate -v
python -m unittest discover -s ops/tests -v
```

A successful unit test run verifies the decision logic against fixtures only. It does not generate real host, stream, listener or media evidence.


## Evidence integrity manifest (runner)

`ops/release_evidence_runner.py` now writes `integrity-manifest.json` beside each private run's evidence and decision files. The manifest records each artifact's logical name, byte length and SHA-256 digest, plus the gate exit code and producer exit codes. It contains no stream URL, credentials or raw report contents. Recompute each digest against the corresponding local JSON file before reviewing or archiving the bundle. The runner also rejects a zero-exit gate invocation unless the decision has schema version 2, `decision: GO`, `ok: true`, and a non-empty list of uniquely named successful checks. This is tamper-evidence for accidental or post-generation changes, not a digital signature: anyone able to replace both a report and its manifest can recompute the hashes. Keep the bundle in the owner-only evidence directory and copy it only through an RF983-controlled backup process.


## Verify an archived evidence bundle

The runner writes seven JSON artifacts and an `integrity-manifest.json` into a private, owner-only run directory. Verify the bundle after copying it to an RF983-controlled archive location:

```sh
python3 ops/verify_release_evidence.py /var/lib/rf983/release-evidence/run-YYYYMMDDTHHMMSSffffffZ
```

The verifier checks the exact expected artifact set, rejects symbolic links and unexpected names, validates each JSON object, and recomputes every byte length and SHA-256 digest. It also checks the manifest's six producer statuses and validates the GO decision schema. Exit code 0 means the bundle is internally consistent with its manifest; exit code 1 means verification failed. Run it while the evidence directory is not being modified.

A hash manifest is not a digital signature or independent proof of report origin. An actor able to replace both evidence and manifest can recompute the hashes. Keep archives on RF983-controlled storage with restrictive permissions. The verifier performs no network requests and does not contact or modify radio services.
