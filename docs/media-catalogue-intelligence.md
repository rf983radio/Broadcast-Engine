# Part 10 — Media Catalogue Intelligence

This audit reconciles the SQLite automation catalogue with the actual media directory. It supplements, rather than replaces, the existing FFmpeg media decode audit.

## Run

```sh
python3 ops/catalogue_intelligence.py \
  --database /var/lib/rf983/automation.sqlite3 \
  --media-root /var/lib/rf983/media \
  --timeout 180 \
  --max-files 10000 \
  --json-out /var/tmp/rf983-catalogue-audit.json
```

FFmpeg and ffprobe must be installed. The database is opened read-only. The report uses paths relative to the media root and does not emit database absolute paths.

## What it checks

- Every track and Malayalam news entry points to a non-empty file inside the configured media root.
- Supported audio files are probed and fully decoded using the existing FFmpeg media audit implementation.
- File identity, size and filesystem change timestamps are compared before and after decode and hashing; a file modified during the audit fails closed and receives no trusted hash.
- SHA-256 hashes identify byte-identical files, including duplicates with different filenames.
- Unreferenced audio files are listed as orphan candidates.
- Track catalogue durations are compared with probed durations; mismatches are warnings using the larger of the configured tolerance or 2% of the catalogue duration.
- Playlists with no enabled tracks are reported.
- News catalogue entries must be tagged `ml`.
- File count, per-file decoder timeout and path traversal boundaries are enforced.

## Severity and exit codes

- Error findings (missing references, unsafe paths, failed decode, invalid news language) make the report fail and return exit code 1.
- Warnings (duplicates, orphan files, duration drift, empty playlists) remain review items and do not alone fail the audit.
- Missing tools, invalid invocation, unreadable database or safety-limit violation returns exit code 2.
- Exit code 0 means no error findings; inspect warnings before broadcast.

## Safety

This is an audit-only workflow. It never deletes files, edits metadata, changes playlists, or mutates the automation database. Duplicate hashes mean byte-identical files, not musically similar audio. Language tags are catalogue metadata; this tool does not perform speech recognition or infer language from audio. A clean report does not certify copyright, editorial suitability, loudness, stream quality or live broadcasting.
