# RF983 RADIO — Music Library & Broadcasting Operations (Part 6)

**Target:** 26 December 2026 night launch  
**Scope:** Music assets only. Malayalam news remains governed by Part 5.

## 1. Architecture and ownership

Part 6 is the controlled music-asset operations layer. It does not become a
second scheduler, publisher, rights authority or media database.

- **Part 5** owns content governance, legal-rights decisions, editorial policy
  and the authoritative asset eligibility decision.
- **Part 4** owns the SQLite track/playlist catalogue, rotation history,
  playout selection, decoding and the one continuous Icecast publisher.
- **Part 6** inventories assets, validates metadata and technical files,
  reports duplicates and readiness, and coordinates operator evidence.
- **Part 2** confirms host storage, backup/restore, FFmpeg/FFprobe versions and
  operational capacity. No new external media platform is introduced.

The existing integration contract at
`docs/part5-part4-part6-contract.md` remains authoritative. This report
never approves rights, changes the catalogue, writes playlists or starts audio.

## 2. Directory layout

The proposed production media root is outside Git and outside the application
checkout, for example `/var/lib/rf983/media`:

```text
media/
  music/
    ml/
      film/
      independent/
      devotional/
      folk/
      classical/
      other/
    ta/
      film/
      independent/
      devotional/
      folk/
      classical/
      other/
    hi/
      film/
      independent/
      devotional/
      folk/
      classical/
      other/
    en/
      film/
      independent/
      devotional/
      folk/
      classical/
      other/
    te/
      film/
      independent/
      devotional/
      folk/
      classical/
      other/
  station-id/
  continuity/
  quarantine/
```

Only `music/<language-code>/...` is eligible for music ingestion. Station
identifiers and continuity assets are separate asset types, not music tracks.
Quarantine is never scanned into an enabled playlist. Do not place licensed
audio or licence documents in Git. Use the existing RF983-controlled media
root and backup process.

## 3. Metadata contract

Every enabled music record must contain an actual operator-verified:
`id`, `title`, `artist`, `language`, `category`, relative `path` and
positive integer `duration_seconds`. Language is exactly one of:

| Code | Language | Priority |
|---|---|---|
| `ml` | Malayalam | Primary |
| `ta` | Tamil | Secondary |
| `hi` | Hindi | Secondary |
| `en` | English | Secondary |
| `te` | Telugu | Secondary |

Do not infer language from filename, artist, script or sound. Missing metadata
is a blocking finding, not a value to guess. The canonical catalogue path is
relative POSIX syntax in the form
`music/<language-code>/<category>/<filename>`. The language and category
directory segments must exactly match the catalogue metadata. Absolute paths,
backslashes, control characters, empty or dot segments, and parent-directory
(`..`) traversal are rejected. This prevents station-ID/continuity assets and
paths outside the intended music tree from being treated as music inventory.
Preserve original file names where practical; stable catalogue IDs, not file
names, identify tracks.

## 4. Technical ingest profile (proposal for Part 2/4/5 sign-off)

Part 4 currently decodes inputs through FFmpeg and publishes one MP3 stream
encoded at 128 kbit/s, 44.1 kHz stereo. The following is a conservative
candidate library profile, not a claim that every existing host decoder has
been certified:

- Containers/extensions already recognised by the engine: MP3, AAC/M4A,
  Ogg/Opus, FLAC and WAV.
- Candidate codec allowlist: MP3, AAC, Vorbis, Opus, FLAC, ALAC and
  signed 16-bit PCM WAV.
- Preferred sample rates: 44.1 kHz or 48 kHz.
- Mono or stereo only; multichannel assets require manual review/downmix.
- Lossy source bitrates should normally be 96–320 kbit/s; lossless source
  bitrate is not a useful acceptance metric.
- Every candidate must pass FFprobe metadata inspection and a full FFmpeg
  decode with error detection. File extension alone is never proof.

Before making this profile a production hard gate, Part 2/4/5 must confirm
their installed FFmpeg build and decoder support. The current Part 4
`media_audit.py` performs a full decode; `media_validation.py` is a lighter
runtime FFprobe check. Do not confuse the two.

## 5. Validation and reports

Run on the RF983-controlled host against the exact production database, media
root and rights registry:

```sh
python3 ops/music_library_report.py \
  --database /var/lib/rf983/automation.sqlite3 \
  --media-root /var/lib/rf983/media \
  --rights-registry /etc/rf983/media-rights.json \
  --territory IN \
  --json-out /var/tmp/rf983-music-library-report.json
```

The report combines the existing read-only catalogue integrity audit,
byte-identical SHA-256 duplicate detection, full media decode and rights
registry audit with Part 6 metadata/language/directory checks. Exit code 0
means the report's configured checks passed; 1 means one or more readiness
findings; 2 means the report could not run. Review warnings and the complete
report, not only the exit code.

Existing tools remain available:

- `ops/media_audit.py`: full FFmpeg decode of each supported file.
- `ops/catalogue_intelligence.py`: catalogue reconciliation, SHA-256 exact
  duplicate detection and orphan-file reporting.
- `ops/media_rights.py`: fail-closed rights metadata check.
- `ops/content_governance_preflight.py`: Part 5 content eligibility audit.
- `ops/part5_launch_readiness.py`: combined Part 5 launch readiness gate.

No duplicate implementation of these tools is introduced.

### Combined Part 5 + Part 6 content preflight

For one read-only view of the Part 5 governance/news checks and Part 6 music
inventory checks, run:

```sh
python3 ops/content_release_preflight.py \\
  --database /var/lib/rf983/automation.sqlite3 \\
  --media-root /var/lib/rf983/media \\
  --rights-registry /etc/rf983/media-rights.json \\
  --evidence-root /etc/rf983/content-evidence \\
  --source-permissions-manifest source-permissions.json \\
  --territory IN
```

The command runs both component reports against the same resolved database,
media root and rights registry, even when one fails, so operators can see
both sets of blockers in one output. Exit code 0 means only that both content
checks passed at that instant; exit code 1 means at least one content gate
failed. The report always returns `broadcast_authorized=false`.

This is deliberately **not** a whole-station release gate: it does not verify
host services, DNS/TLS, public stream delivery, listener devices, load,
backups, restore, failover or the other project parts. It does not change
runtime switches or start playback. Use the separate whole-project acceptance
record and explicit owner GO/NO-GO decision for launch.


## 6. Rights and permission evidence

Every enabled music file must have a current rights record covering India
(`IN`) and the actual intended use: linear radio broadcast and online
simulcast/streaming where applicable. Confirm master recording rights,
composition/publishing rights, performer and neighbouring rights, collecting
society obligations, territory, term, platform/use scope and any attribution
or reporting conditions with qualified rights review.

The existing Part 5 rights registry and content-governance database remain
authoritative. Evidence files stay outside Git under restricted RF983
ownership. Record evidence references and hashes; keep the original agreement
available for human inspection. A SHA-256 match proves file identity, not
ownership or legal sufficiency. “Royalty-free”, “free download”, public
availability, personal subscription access or an uploader's assertion does
not by itself grant radio broadcast rights.

Pending, unknown, expired, revoked, territory-limited or hash-mismatched assets
must not enter an enabled playlist. A human reviewer must confirm the actual
grant before an asset is marked approved. This report always sets
`broadcast_authorized=false`.

## 7. Rotation and repeat control

Part 4 already records music play history in SQLite and excludes the most
recent configurable number of tracks (default documented as five) from
selection where alternatives exist. It falls back to the full playlist only
when all candidates are in the cooldown set. Broken music attempts also enter
that history so a bad first item cannot starve the playlist.

For launch operations:
- Keep the Part 4 cooldown enabled; do not reset play history for convenience.
- Build language-balanced playlists using real licensed inventory. Malayalam
  remains the largest share; the precise ratio is an editorial decision and
  must not be invented by this tool.
- Avoid the same artist/album back-to-back as a future diversity enhancement;
  current track-level cooldown does not prove artist/album separation.
- Review short playlists: a five-track cooldown cannot guarantee meaningful
  spacing if a playlist contains only a few eligible tracks.
- News keeps its scheduled priority under Part 4. Music-library logic must
  never preempt or reschedule the Malayalam :00/:30 news bulletin.

## 8. Launch acceptance evidence

Before the 26 December night decision, retain private, timestamped evidence
for: inventory by language; full decode result for every enabled file;
metadata/path validation; duplicate and orphan review; India rights audit;
Part 5 content-governance and expiry preflights; playlist/cooldown rehearsal;
backup and isolated restore; and operator sign-off.

A repository CI pass proves code/tests only. It does not prove production
assets exist, rights are legally sufficient, a host is ready, or listeners can
hear the stream. If the licensed library is empty or too small to sustain the
schedule, reduce the music schedule or delay launch; never fill it with
unlicensed content.
