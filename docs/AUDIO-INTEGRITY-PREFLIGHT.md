# RF983 RADIO — audio integrity preflight

## Scope

`engine/media_validation.py` performs bounded metadata validation with FFprobe. It rejects missing/empty files, unsupported extensions, non-regular files, final-component symlinks, corrupt probe output, missing audio, ambiguous multi-audio containers, implausible audio properties, and catalogue-duration mismatches when an expected duration is supplied.

Where Linux `/proc/self/fd` is available, the probe reads an already-open descriptor passed to the child process rather than reopening a mutable pathname. The file's device, inode, size, modification time and change time are checked again after inspection. This closes the final-component symlink/path replacement window for the opened file and detects in-place mutation during the probe.

## Full-file decode

Call `inspect_media(path, full_decode=True)` during controlled asset-ingestion or pre-launch preflight to decode the entire file with FFmpeg using `-xerror`. Both probe and decode have hard timeouts; raw stderr and local paths are not returned. Full decode is intentionally opt-in because decoding every long music asset during every playout decision would add avoidable CPU load.

The live decoder remains authoritative at runtime: preflight cannot prevent later storage faults, process crashes, or stream write failures. Runtime PCM alignment, decoder-stall and encoder-stall checks remain necessary.

## Production policy

- Enable strict FFprobe availability for release preflight; do not treat missing FFprobe as a successful integrity result.
- Run full decode over the actual approved music/news/intro catalogue before launch, not on synthetic fixtures alone.
- Compare bulletin files against the required 600-second duration with a documented tolerance; do not use approximate duration to certify Malayalam language or editorial approval.
- Keep rights, content-governance, editorial and audio approval as separate mandatory gates.
- Never enable full-catalogue decode as a per-track runtime default without measuring CPU and disk I/O on the actual host.
- Unit tests use synthetic files and mocked FFmpeg tools; they do not constitute real media validation or a production stream soak.
