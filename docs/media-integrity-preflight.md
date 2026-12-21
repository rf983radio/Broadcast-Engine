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

## Runtime playout enforcement

The continuous playout process also calls the same FFprobe integrity checker immediately before launching a media decoder. When FFprobe is available, files that fail inspection (including files with no audio stream, invalid audio properties, corrupt data or a probe timeout) are skipped and the station proceeds to the next automation decision without restarting the persistent Icecast encoder.

For compatibility with minimal self-hosted installations, a missing or unusable FFprobe is non-blocking by default. Operators who want a strict requirement can set `RF983_REQUIRE_MEDIA_PROBE=1` (also accepts `true`, `yes` or `on`) in the private service environment. In strict mode, unavailable probing causes the media item to be skipped. Install FFmpeg/FFprobe and run the batch preflight before enabling strict mode.

This runtime gate verifies technical decodability only. It does not validate Malayalam language, editorial approval, rights/licensing, loudness or the public listener stream.
