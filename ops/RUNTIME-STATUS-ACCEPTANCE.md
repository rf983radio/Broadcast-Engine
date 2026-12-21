# Runtime status evidence validation

`ops/host_acceptance.py` reads the local playout heartbeat before it
reports a host as acceptable. Both the current `RF983_PLAYOUT_STATUS_FILE`
and legacy `RF983_LIVE_STATUS_FILE` paths are now read through the same
bounded, fail-closed reader.

The reader requires an absolute path, rejects symbolic links in every existing
path component, opens the final file without following a symlink where the
platform supports `O_NOFOLLOW`, verifies that the opened object is a
regular file, and caps the document at 64,000 bytes. It validates the JSON
object, allowed playout state and timezone-aware timestamp. Legacy live-status
documents must also carry schema version 1. Missing, malformed, oversized,
symlinked or otherwise unsafe status files are treated as offline/stale, so
they cannot satisfy the active-playout acceptance check.

These are local path and input-integrity checks. They do not authenticate the
writer, eliminate races involving privileged replacement of ancestor
directories, or prove that audio is reaching a public listener. The separate
public-stream, independent monitor and FFmpeg decode evidence remain required
for the production release gate.

Run the focused tests with:

```sh
python -m unittest ops.tests.test_host_acceptance -v
```
