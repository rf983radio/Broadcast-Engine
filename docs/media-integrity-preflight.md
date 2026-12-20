# RF983 RADIO media integrity preflight

## Purpose

The media preflight uses FFprobe to detect files that have a supported extension but do not contain a readable audio stream. This closes a gap left by filesystem-only validation.

## Run

```sh
python3 ops/media_preflight.py /var/lib/rf983/media
python3 ops/media_preflight.py /var/lib/rf983/media --json
```

Install FFmpeg/FFprobe on the host first. The command is read-only: it does not modify, transcode, rename or delete media. Each file is probed without a shell and has a bounded timeout. The report contains relative file names and sanitized reason codes, not raw FFprobe stderr or absolute paths.

Exit codes:

- `0`: every discovered supported audio file passed.
- `1`: at least one file failed media inspection.
- `2`: the media root or FFprobe is unavailable, or a required probe could not run.

The check verifies the presence of an audio stream and plausible codec, sample rate, channel count and duration. It does not establish that the audio is the intended language, editorially approved, licensed, loudness-compliant or audible through the public Icecast listener.

## Scope

This is an optional operator preflight. The normal automation catalogue remains dependency-free and continues to perform path, extension and non-empty-file checks. Production operators should run this preflight before enabling new media batches.
