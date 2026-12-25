# RF983 RADIO — extended public-stream reliability evidence

## Purpose

This additional fail-closed gate combines three independent reports:
- **stream_soak_test.py**: one continuous HTTPS listener connection.
- **listener_load_test.py**: a bounded concurrent-listener smoke test.
- **audio_stream_probe.py**: FFmpeg decode and continuous-silence analysis.

Default policy: 24-hour stream soak, at least five successful concurrent listeners, a 24-hour decoded-audio sample, maximum continuous silence of three seconds, and evidence no older than two hours. Store reports in a private RF983-controlled directory. Prefer an independent verifier machine/network rather than adding probe load to the broadcast host. This gate is read-only and does not contact the stream.

## Collect evidence on the actual public endpoint

Load the real, verified public stream URL from the protected RF983 environment. Do not put URLs, credentials, or raw reports in GitHub or public tickets.

```sh
umask 077
EVIDENCE_DIR=/var/lib/rf983/acceptance/extended-stream
export STREAM_URL="${RF983_PUBLIC_STREAM_URL:?set the verified public stream URL in the protected environment}"
mkdir -p "$EVIDENCE_DIR"
python3 ops/stream_soak_test.py --duration 86400 --report "$EVIDENCE_DIR/stream-soak.json"
python3 ops/listener_load_test.py --listeners 5 --report "$EVIDENCE_DIR/listener-smoke.json"
python3 ops/audio_stream_probe.py --duration 86400 --timeout 86415 --max-silence-seconds 3 --report "$EVIDENCE_DIR/audio-decode.json"
```

Use the actual options supported by the checked-out revision. Each tool reads the configured public endpoint from its documented environment variable. Do not run probes simultaneously against a small host unless the operator has verified that the extra traffic is safe. The listener smoke test is not a capacity benchmark.

## Endpoint identity binding

All three producers calculate the same privacy-preserving endpoint fingerprint from the canonical HTTPS hostname and path. The raw stream URL is never written into a report. The validator rejects missing, malformed or mismatched fingerprints; older reports without this field must be regenerated. A fingerprint match does not authenticate the reports or prove that the endpoint was controlled by RF983.

## Validate the evidence bundle

```sh
python3 ops/extended_stream_evidence.py --soak-report "$EVIDENCE_DIR/stream-soak.json" --listener-report "$EVIDENCE_DIR/listener-smoke.json" --audio-report "$EVIDENCE_DIR/audio-decode.json"
```

Exit status 0 means all supplied reports meet configured thresholds. Exit status 1 means NO-GO or invalid evidence. Output is redacted and does not print stream URLs, local paths, or raw report content.

## Limitations and safety

- Each probe report includes a SHA-256 fingerprint of the normalized HTTPS endpoint (hostname plus path, with the URL itself withheld). The validator requires all three fingerprints to match before GO, preventing a soak, listener sample and decoded-audio report from being accidentally combined across different public endpoints. This is correlation evidence, not producer authentication: an operator could still fabricate JSON, and the fingerprint does not bind a report to a deployed code revision or prove DNS resolved to the same IP at every instant. Preserve the private source reports and independently record the deployed revision and endpoint change history.
- The concurrent-listener check is only a smoke test. It never certifies capacity, maximum listeners, bandwidth headroom or expected peak load.
- HTTP continuity does not decode audio. FFmpeg decodes audio only for its measured sample window.
- A 24-hour result does not prove indefinite uptime, failover, legal rights, editorial approval, backup restoration, or successful recovery.
- This is additional evidence, not a replacement for launch_acceptance.py, launch_day_gate.py, rights/editorial sign-off, host recovery drills, or explicit release-owner approval.
- Never manufacture, edit or reuse old reports to obtain GO. Changes to host, stream URL, deployed code, media, schedule, rights or runtime configuration invalidate affected evidence and require a fresh rehearsal.
