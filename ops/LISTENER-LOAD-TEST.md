# RF983 RADIO — concurrent public-listener smoke test

Run the bounded listener probe only against the RF983-controlled public stream.
It opens one independent HTTPS connection per simulated listener and reads a
small byte sample from each connection.

```sh
export RF983_PUBLIC_STREAM_URL='https://YOUR-PUBLIC-LISTENER/stream'
python3 ops/listener_load_test.py --listeners 5 --timeout 10 \
  --report /var/lib/rf983/evidence/listener-load.json
```

The probe requires a canonical HTTPS URL on port 443 without embedded
credentials, query parameters or fragments. Redirects are limited to the
original HTTPS origin. A successful HTTP response must advertise an audio
media type (`audio/*`, Ogg, or octet-stream) and deliver non-empty bytes;
HTML login pages and JSON status responses do not count as successful
listeners.

The report is written atomically with owner-only permissions. The report path
must be absolute; symbolic-link path components and existing hard-linked
report targets are rejected. Keep the report directory under an RF983-owned
private evidence location.

## Limits and launch interpretation

This is a bounded connection/byte-delivery smoke test, not an audio decoder,
long-duration soak, listener-capacity certification, or proof of public
availability. It does not establish a safe maximum audience. Run it with a
conservative listener count against the actual public endpoint, then separately
run the FFmpeg decode watchdog and sustained stream-soak acceptance. A passing
smoke test must never override a failed audio decode, rights gate, host check,
or launch evidence gate.

The tool uses the canonical `RF983_PUBLIC_STREAM_URL` environment variable.
The legacy `STREAM_URL` variable remains a fallback for existing local
operator scripts; prefer the canonical setting for launch operations.
