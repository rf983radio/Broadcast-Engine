# One-command production evidence run

Run this only on the RF983-controlled production host after the station has been configured:

```sh
export RF983_PUBLIC_STREAM_URL="https://YOUR-RF983-HOST/stream"
export RF983_CONTENT_EVIDENCE_ROOT="/etc/rf983/content-evidence"
python3 ops/release_evidence_runner.py
```

The runner executes nine production evidence producers:

1. Host acceptance: playout preflight, fresh runtime status, control API and public stream checks.
2. Broadcast-rights clearance for every enabled catalogue asset in the configured territory.
3. Content-governance clearance for media registry, rights and Malayalam-news governance.
4. Part 5 evidence provenance and launch readiness: protected licence/news/source-permission documents, exact source identity, review expiry and catalogue evidence.
5. One independent Part 7 monitor cycle.
6. Continuous stream byte-delivery soak (default 300 seconds).
7. Concurrent listener smoke test (default five connections).
8. Full media-library FFmpeg decode audit.
9. Independent FFmpeg decode of the actual public listener (default 30 seconds), including continuous-silence detection.

It then invokes the fail-closed `production_gate.py` with matching minimum thresholds. Every producer is attempted even if an earlier check fails. Missing or malformed reports become failed evidence, never success. Each run receives a new private subdirectory so old reports cannot be reused accidentally.

## Options

```sh
python3 ops/release_evidence_runner.py \
  --media-root /var/lib/rf983/media \
  --output-dir /var/lib/rf983/release-evidence \
  --soak-seconds 900 --listeners 10 --audio-seconds 3600
```

- `RF983_PUBLIC_STREAM_URL` (or the compatibility `STREAM_URL`) must be the exact public HTTPS listener URL with path `/stream`, standard HTTPS port, a real public hostname, and no credentials, query or fragment.
- Production requires all three runtime gates: `RF983_REQUIRE_MEDIA_RIGHTS=1`, `RF983_REQUIRE_CONTENT_GOVERNANCE=1` and `RF983_REQUIRE_MEDIA_PROBE=1`. The Part 5 readiness check verifies the configured values; the release runner does not switch them on for you.
- The rights audit reads `RF983_AUTOMATION_DB` (default `/var/lib/rf983/automation.sqlite3`), `RF983_MEDIA_RIGHTS_REGISTRY` (default `/etc/rf983/media-rights.json`) and `RF983_MEDIA_RIGHTS_TERRITORY` (default `IN`). Every enabled music track and news bulletin must have current broadcast permission for that territory.
- The content-governance preflight independently checks the content-governance registry and the configured media root. A Malayalam `ml` label is not a substitute for human editorial and audio review.
- `RF983_CONTENT_EVIDENCE_ROOT` must point to the existing owner-only Part 5 evidence directory. `RF983_SOURCE_PERMISSIONS_MANIFEST` selects its source-permissions manifest (default `source-permissions.json`). The manifest must use schema version 2; see `ops/PART5-SOURCE-PERMISSION-MANIFEST.md`. The manifest and actual licence/permission documents must remain on the RF983-controlled host and must never be committed to Git.
- The Part 5 source-permissions manifest uses schema version 2 and binds each permission-evidence digest to the exact registered publisher, canonical domain, official URL, reuse basis and named reviewer. See `ops/PART5-SOURCE-PERMISSION-MANIFEST.md`; changing a source identity requires a fresh human review and matching manifest update.
- Defaults are a five-minute byte-delivery soak, five concurrent listeners and a 30-second FFmpeg decode. Set `--audio-seconds` as high as `86365` for a near-24-hour decoded-audio continuity run; set `--command-timeout` high enough to cover the sequential run (maximum `86400`).
- The soak duration is also the minimum duration required by the release gate.
- Evidence output is stored locally in a new run directory. The output root must be owner-only on POSIX systems; JSON files are written with mode `0600`.
- Command output and errors are not copied into the summary, and the stream URL is never printed by the runner. The runner does not change services, systemd, firewall, Icecast or website configuration.

## Decision and evidence verification

Exit code `0` means the existing release gate returned GO. Exit code `1` means NO_GO. Exit code `2` means the runner could not safely start or the gate report was invalid.

Each run contains ten JSON artifacts: nine producer reports (`host`, `rights`, `content_governance`, `part5`, `monitor`, `soak`, `listeners`, `media`, `audio`) and `decision.json`. The integrity manifest records SHA-256 and byte length for all ten artifacts, plus all nine producer exit codes.

Verify the exact run directory:

```sh
python3 ops/verify_release_evidence.py \
  /var/lib/rf983/release-evidence/RUN_DIRECTORY
```

The verifier independently enforces the same ten-artifact, nine-producer, nine-check contract as the runner and production gate. A GO bundle is accepted only when all nine named release checks pass, the gate exit code is zero, all nine producer commands exited successfully, and every artifact matches its manifest digest.

The verifier rejects symlinked path components and non-regular files, uses no-follow file opens where supported, and bounds manifest/report sizes. Hashes verify file integrity and internal consistency; they do not authenticate who created the manifest. Store the bundle in the owner-only evidence directory and protect host access.

A GO is time-bounded evidence for the exact host, media library and listener tested. A long decode window provides stronger continuity evidence for that window only; it does not prove future uptime, listener capacity, editorial approval, off-host disaster recovery or ₹0 hosting.


## Part 5 identity validation

The Part 5 preflight validates database and manifest record identifiers as bounded, non-empty, trimmed text without control characters before constructing evidence labels, source-coverage sets or source lookups. Duplicate rights, news and enabled-source identifiers, and malformed asset or news-to-source references, return a controlled NO_GO. This is data-integrity validation only; it does not establish legal permission or authorize broadcasting.
