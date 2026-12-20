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