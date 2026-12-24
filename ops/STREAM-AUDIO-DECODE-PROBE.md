# Public stream audio decode probe

Use `ops/stream_audio_decode.py` from an RF983-controlled operator workstation or host to check that a real public listener response contains audio that local FFmpeg can decode.

This is deliberately separate from the byte-delivery checks:
- `stream_soak_test.py` checks one connection's continuity and throughput.
- `listener_load_test.py` checks bounded concurrent connections and byte delivery.
- This probe fetches a bounded sample and passes those bytes to local FFmpeg. A successful exit with an audio stream selected is evidence that the sample was decodable.

## Run

Install FFmpeg from a trusted operating-system package source on the machine performing the test. Then run:

```sh
python3 ops/stream_audio_decode.py \
  --url "$RF983_PUBLIC_STREAM_URL" \
  --max-bytes 4194304 \
  --network-timeout 10 \
  --max-download-seconds 30 \
  --decoder-timeout 20 \
  --report /var/lib/rf983/reports/public-audio-decode.json
```

The URL must be the real public listener URL, supplied locally and never committed to Git. The tool accepts standard HTTPS only, rejects credentials/query/fragment/non-standard ports, requires public DNS answers, and restricts redirects/final response to the original hostname. Reports omit the listener URL and are written using the existing private, atomic report writer.

## Bounds and interpretation

- The default sample cap is 4 MiB; the hard cap is 16 MiB.
- Network timeout is at most 30 seconds; the download deadline is checked between reads and is at most 120 seconds (default 30). A read already blocked on the socket may additionally take up to the configured network timeout.
- Decoder timeout is at most 60 seconds.
- The tool never writes downloaded audio to disk. It holds at most the configured sample cap in memory and sends it to FFmpeg over stdin.
- A failure to find FFmpeg, an HTTP error, invalid media type, too-short sample, timeout or non-zero decoder exit fails the probe.
- `audio_decoded=true` means FFmpeg successfully decoded the bounded sample and selected an audio stream. It does not prove the entire live programme, every codec transition, Malayalam speech correctness, loudness, gapless playout, rights, schedule compliance, capacity, uptime or listener experience.
- A sample cap being reached is reported explicitly; a successful bounded sample is not a whole-stream certification.
- Run this only against the actual public listener endpoint after the operator has approved a conservative test. It opens one listener connection and does not start or modify broadcasting.

## Automated tests

```sh
python -m unittest ops.tests.test_stream_audio_decode -v
```

Tests use mocked DNS, HTTP and decoder execution. They do not contact the production stream or require FFmpeg to be installed in CI.
