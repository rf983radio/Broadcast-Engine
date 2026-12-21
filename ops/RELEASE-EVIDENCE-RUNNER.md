# One-command production evidence run

```sh
export STREAM_URL="https://YOUR-RF983-LISTENER/stream"
python3 ops/release_evidence_runner.py
```

The runner executes seven production evidence producers: host acceptance; one independent monitor cycle; a continuous stream byte-delivery soak (default 300 seconds); concurrent listener smoke test (default five connections); full media-library FFmpeg decode audit; a fresh broadcast-rights audit for every enabled catalogue asset in the configured territory; and independent FFmpeg decode of the actual listener (default 30 seconds).

It then invokes the existing fail-closed `production_gate.py` with matching minimum thresholds. Every check is attempted even if an earlier check fails. A missing or malformed report is converted into failed evidence, never success. Each run receives a new private subdirectory so old reports cannot be reused accidentally.

## Options

```sh
python3 ops/release_evidence_runner.py \
  --media-root /var/lib/rf983/media \
  --output-dir /var/lib/rf983/release-evidence \
  --soak-seconds 900 --listeners 10 --audio-seconds 3600
```

- `STREAM_URL` is read from the process environment; it must be an absolute HTTP(S) listener URL without embedded credentials.
- The mandatory rights audit reads `RF983_AUTOMATION_DB` (default `/var/lib/rf983/automation.sqlite3`), `RF983_MEDIA_RIGHTS_REGISTRY` (default `/etc/rf983/media-rights.json`) and `RF983_RIGHTS_TERRITORY` (default `IN`). Every enabled music track and news bulletin must have current broadcast permission for that territory.
- Defaults are a five-minute byte-delivery soak, five concurrent listeners and a 30-second FFmpeg decode. Set `--audio-seconds` as high as `86370` for a near-24-hour decoded-audio continuity run; set `--command-timeout` high enough to cover the full run (maximum `86400`).
- The soak duration is also the minimum duration required by the release gate.
- Evidence output is stored locally in a new run directory. The output root must be owner-only on POSIX systems; JSON files are written atomically with mode `0600`.
- Command output and errors are not copied into the summary, and the stream URL is never printed by the runner. The runner does not change services, systemd, firewall, Icecast or website configuration.

## Decision

Exit code `0` means the existing release gate returned GO. Exit code `1` means NO_GO. Exit code `2` means the runner could not safely start or the gate report was invalid. Inspect the private `decision.json` and seven underlying evidence reports on the RF983 host. Then run `python3 ops/verify_release_evidence.py /var/lib/rf983/release-evidence/RUN_DIRECTORY` to verify the eight-artifact SHA-256 manifest (seven evidence reports plus decision) and the decision schema. A GO bundle is accepted only when all seven named release checks pass, the gate exit code is zero, and all seven producer commands exited successfully.

The verifier checks file integrity and internal consistency; it does not authenticate who created the manifest, so store the bundle in the owner-only evidence directory and protect host access. A GO is time-bounded evidence for the exact host, media library and listener tested. A long decode window provides stronger continuity evidence for that window only; it does not prove future uptime, listener capacity, editorial approval, off-host disaster recovery or ₹0 hosting.
