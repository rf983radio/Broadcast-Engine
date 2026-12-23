# RF983 RADIO — full-catalogue audio preflight

## Purpose

Run a read-only full-file audio integrity pass before launch. The command reads
only enabled rows from the existing automation SQLite database, then invokes
the bounded FFprobe/FFmpeg checks in `media_validation.py` for each enabled
music track and Malayalam news bulletin. An optional station-intro file can be
included explicitly.

## Example

```bash
cd engine
python catalogue_preflight.py \
  --database /var/lib/rf983/automation.sqlite3 \
  --media-root /srv/rf983/media \
  --intro station-intro.mp3 \
  --report /var/lib/rf983/reports/catalogue-preflight.json
status=$?
if [ "$status" -ne 0 ]; then
  echo "Catalogue preflight failed; do not enable production gates."
  exit "$status"
fi
```

Exit status is 0 only when at least one asset was checked and every checked
asset passed; status 2 means fail-closed. Missing FFprobe/FFmpeg, unavailable
files, unsafe paths, metadata failures, duration mismatches and full-file decode
errors all prevent a pass. The JSON report includes opaque catalogue IDs and
sanitized reason codes, never local absolute paths or raw decoder stderr.

## Safety and policy

- SQLite is opened with URI `mode=ro`; the command does not call
  `AutomationStore`, create database directories, migrate schemas, or update records. If `--report` is used, only the report's parent directory may be created.
- Only enabled tracks/news are scanned. Pass `--intro` to include the intro
  because the existing catalogue schema does not store a canonical intro row.
- Every media path must be relative to the configured media root. Traversal and
  symlink components are rejected.
- Every asset receives a full FFmpeg decode with a bounded timeout.
- News must have catalogue language `ml`, catalogue duration exactly 600
  seconds, and probed duration within 2 seconds of 600 seconds.
- Music probe duration is compared with the catalogue duration using a 3-second
  tolerance. This is a technical integrity check, not a language or rights check.
- A successful report does not establish copyright, source permission,
  editorial approval, Malayalam-language correctness, loudness compliance,
  host readiness, listener reachability, or live stream stability.
- Run against the actual production host and approved media catalogue. CI
  fixtures and mocked decoders do not certify real assets.
- This command does not start, stop, configure, or publish a broadcast.
