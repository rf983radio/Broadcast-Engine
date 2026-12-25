# Part 4 — Audio pipeline integration validation

## Purpose

The Part 4 runtime uses a single long-lived FFmpeg MP3 encoder. Each catalogue
item is decoded to the same 44.1 kHz, stereo, signed 16-bit PCM format and
handed to that encoder. The public Icecast source connection is therefore not
recreated for each track.

The engine CI now includes a real FFmpeg integration test for that local audio
path. It generates two short stereo WAV programme items, decodes each using
the production `decoder_command()`, transfers the resulting PCM using
`read_decoder_chunk()` and `write_encoder_chunk()`, and feeds both items to
one MP3 encoder process. It then decodes the resulting MP3 and checks:

- both source items were accepted by the same still-running encoder process;
- the output is a decodable MP3 audio stream;
- decoded PCM contains only complete stereo sample frames;
- the interior audio windows retain signal energy across the item boundary,
  catching an unintended silent gap in this controlled test.

The test is deterministic and uses only locally generated test tones. It does
not download copyrighted music or connect to an Icecast endpoint.

## Run locally

Install FFmpeg with MP3 (libmp3lame) support, then run:

```sh
python -m unittest discover -s engine/tests -p 'test_playout.py' -v
```

The test skips with an explicit reason when FFmpeg is not installed. GitHub
Actions installs FFmpeg in the Python test matrix so this integration test is
executed in CI rather than silently skipped there.

## What this test establishes

It exercises the real FFmpeg decoder command and the PCM pipe read/write helpers
with two sequential media items and one persistent local MP3 encoder. It is
stronger than command-construction-only unit tests and catches regressions in
real decoding, encoder handoff, PCM alignment and silent boundaries in this
controlled fixture.

## What this test does not establish

It is not a live radio rehearsal. In particular, it does not establish:

- an Icecast handshake, source authentication, public URL reachability or
  independent listener playback;
- crossfade, loudness normalization, true-peak control or subjective
  programme quality;
- behaviour with every MP3 variant, malformed media, variable-bitrate edge
  case, long-form news file or a large production catalogue;
- network interruption recovery, host reboot recovery, disk failure,
  sustained 24-hour operation, concurrent listener capacity or failover to a
  second physical host;
- rights ownership, broadcast permission, Malayalam-language correctness or
  editorial approval.

The production output remains one MP3 stream. Do not create a second listener
player or a separate intro stream.

## Target-host acceptance before launch

Run these checks only after Part 1 supplies the RF983-controlled host, storage
paths and approved network interface, and after the owner authorizes a
non-public rehearsal. Keep source credentials in a permission-restricted host
environment file; never put them in shell history, GitHub, logs or reports.

1. Install the reviewed Broadcast-Engine revision, FFmpeg with MP3 encoding,
   Icecast and the hardened systemd unit on the RF983-controlled host.
2. Populate the local catalogue with a small, rights-cleared test set covering
   Malayalam, Tamil, Hindi, English and Telugu music plus an approved Malayalam
   news test bulletin and the RF983 intro.
3. Run the media, rights, content-governance and deployment preflights. A
   missing rights record or failed governance check must block playout.
4. Verify one publisher process only; inspect service status, sanitized
   runtime status, journal output, PCM silence/clipping diagnostics and
   publisher restart counters.
5. Exercise an unavailable Icecast source, restore it, and confirm bounded
   publisher recovery without starting a second publisher.
6. Exercise a corrupt media item and a decoder stall; confirm the bad item is
   skipped while the persistent publisher remains healthy.
7. Exercise schedule boundaries: news waits for an active song to finish,
   newly due news can pre-empt an intro, and the intro resumes only according
   to the planner after the bulletin completes.
8. Decode a sample from the actual listener-facing stream using the independent
   audio decode probe. A successful HTTP response or MP3 frame signature alone
   is not enough.
9. Run a sustained stream soak and verify audio at an independent listener
   network. Capture timestamps, tested revision, sanitized logs and the
   acceptance report.
10. Reboot the host under an approved maintenance window and verify that the
    service returns only under the configured authorization and release gates.

A passing local FFmpeg integration test is necessary engineering evidence, not
production approval. No service should be activated and no public broadcast
should begin until the owner has reviewed the evidence and explicitly approved
the launch.
