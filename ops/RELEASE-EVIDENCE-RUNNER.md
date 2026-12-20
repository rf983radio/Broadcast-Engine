# One-command production evidence run

```sh
export STREAM_URL="https://YOUR-RF983-LISTENER/stream"
python3 ops/release_evidence_runner.py
```

The runner executes the six existing production evidence producers: host acceptance; one independent monitor cycle; a continuous stream byte-delivery soak (default 300 seconds); concurrent listener smoke test (default five connections); full media-library FFmpeg decode audit; and independent FFmpeg decode of the actual listener (default 30 seconds).

It then invokes the existing fail-closed `production_gate.py` with matching minimum thresholds. Every check is attempted even if an earlier check fails. A missing or malformed report is converted into failed evidence, never success. Each run receives a new private subdirectory so old reports cannot be reused accidentally.

## Options

```sh
python3 ops/release_evidence_runner.py \
  --media-root /var/lib/rf983/media \
  --output-dir /var/lib/rf983/release-evidence \
  --soak-seconds 900 --listeners 10 --audio-seconds 60
```

- `STREAM_URL` is read from the process environment; it must be an absolute HTTP(S) listener URL without embedded credentials.
- Defaults are a five-minute soak, five concurrent listeners and a 30-second FFmpeg decode.
- The soak duration is also the minimum duration required by the release gate.
- Evidence output is stored locally in a new run directory. The output root must be owner-only on POSIX systems; JSON files are written atomically with mode `0600`.
- Command output and errors are not copied into the summary, and the stream URL is never printed by the runner. The runner does not change services, systemd, firewall, Icecast or website configuration.

## Decision

Exit code `0` means the existing release gate returned GO. Exit code `1` means NO_GO. Exit code `2` means the runner could not safely start or the gate report was invalid. Inspect the private `decision.json` and six underlying evidence files on the RF983 host.

A GO is point-in-time evidence for the exact host, media library and listener tested. It does not prove long-term capacity, editorial approval, 24/7 uptime, off-host disaster recovery or ₹0 hosting.
