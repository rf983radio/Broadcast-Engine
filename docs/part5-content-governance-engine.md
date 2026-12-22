# Part 5 Content Governance Engine — Implementation Notes

## What is implemented

`engine/content_governance.py` provides a local SQLite-backed registry:

- Asset registration records a SHA-256 digest and starts every asset in quarantine.
- Rights records capture rights holder, evidence reference/hash, allowed use, territory, validity interval, status and reviewer.
- Eligibility is fail-closed: the file must still exist with the exact approved hash and a current approved grant must match the requested territory and use.
- Revoking/changing a rights status quarantines the asset; every subsequent eligibility check rejects the revoked grant.
- News sources record publisher domain, identity-review result, reuse/broadcast basis, attribution, reviewer and review expiry.
- News candidates require Malayalam Unicode script in headline and script, a registered source, HTTPS evidence URL on that source's registered domain, retrieval timestamp and evidence hash.
- Exact duplicate source URLs or normalized headlines are rejected with the existing story ID.
- News approval requires a current source review, evidence, a named Malayalam editor, a separate human audio reviewer, and a valid schedule window.
- News eligibility checks editorial approval, human audio review, source review expiry, source publication timestamp, news expiry/schedule and matching India (or requested territory) linear-radio rights.
- Governance changes are recorded in a local append-only audit table.
- `decision_eligibility()` offers a single-decision check for a Part 4 pre-playout adapter.

## Runtime integration and required configuration

The Part 4 playout loop now has an optional per-decision adapter. Enable it in the private systemd environment only after all intended production assets are registered and approved:

```sh
RF983_REQUIRE_CONTENT_GOVERNANCE=1
RF983_MEDIA_RIGHTS_TERRITORY=IN
```

The adapter runs after the existing station-wide `RF983_REQUIRE_MEDIA_RIGHTS` audit and before media decoding. For strict production operation, keep both gates enabled: the existing JSON registry checks every enabled catalogue asset, while the Part 5 SQLite registry checks the selected asset's exact media path/hash, granular rights record, source/editorial approval and news schedule. This is intentionally fail-closed; a missing or unregistered asset is blocked.

Register music using the same ID as its Part 4 track ID. Register each news audio asset, then link its news item to that asset. Register a fallback file with asset ID `fallback` if fallback-path playout is used. Existing catalogue records are not grandfathered or automatically approved.

The runtime calls the decision check immediately before decoder/handoff and does not spawn a second encoder. When `RF983_REQUIRE_CONTENT_GOVERNANCE` is unset, the adapter remains disabled for backward-compatible development; production acceptance must prove the setting is enabled and every enabled/selected item has been migrated and approved.

## Local operator administration CLI

The local CLI is the initial operator workflow; it is not exposed as a public API. Run it only on the RF983-controlled host as an authorised operator. Use real, reviewed evidence and actual track/news IDs; the examples below are templates, not approvals.

Register a music asset using the same ID as the Part 4 track:

```sh
python3 ops/content_governance_admin.py \
  --database /var/lib/rf983/automation.sqlite3 \
  --media-root /var/lib/rf983/media \
  register-asset --asset-type music --asset-id TRACK_ID \
  --media-path music/ml/pop/track.mp3 \
  --metadata-json '{"language":"ml","genre":"pop"}' --actor OPERATOR_ID
```

Record a rights decision only after verifying the underlying agreement:

```sh
python3 ops/content_governance_admin.py --database /var/lib/rf983/automation.sqlite3 \
  --media-root /var/lib/rf983/media add-rights --asset-id TRACK_ID \
  --rights-holder 'RIGHTS HOLDER' --evidence-ref 'private/LICENCE-REF' \
  --evidence-sha256 SHA256_OF_EVIDENCE --uses linear_radio,online_simulcast \
  --territories IN --valid-from 2026-12-01T00:00:00+05:30 \
  --valid-until 2027-12-31T23:59:59+05:30 --reviewer REVIEWER_ID --status approved
```

Register a source and create/approve news only after source, reuse basis, evidence, Malayalam editor and separate audio reviewer checks. The CLI subcommands are `register-source`, `create-news`, `approve-news`, `withdraw-news`, and `set-rights-status`. Use `--help` on each subcommand for the full argument list. Never store the private licence document itself in the repository; `evidence-ref` and its hash are operator-maintained references.

## Release preflight

Before launch, run the Part 5 catalogue audit against the same persistent database and media root used by Part 4:

```sh
python3 ops/content_governance_preflight.py \
  --database /var/lib/rf983/automation.sqlite3 \
  --media-root /var/lib/rf983/media \
  --territory IN
```

Exit code 0 means every enabled catalogue item passed the recorded Part 5 checks. Exit code 1 means the catalogue is not cleared or the audit could not run. The preflight is a release check; the runtime per-decision gate remains the final protection at actual decoder handoff. Run the existing `ops/media_rights.py` audit and `ops/runtime_rights_acceptance.py` as separate required checks too.

## Trust and legal boundaries

- A recorded permission reference and SHA-256 prove only that an operator recorded a reference and digest; they do not independently prove that a licence is authentic, legally sufficient or grants the recorded rights.
- Source identity verification and reuse basis are explicit human-reviewed inputs, not automatic truth detection.
- Malayalam Unicode checks verify script characters, not language meaning, factual accuracy, pronunciation or spoken audio. Human editorial and listening review remain mandatory.
- Source publication timestamp is required for news eligibility; if the source does not provide one, do not air it as verified.
- The module does not scrape sources, fetch articles, generate news, transcribe audio, or claim any news source is pre-approved.
- API callers must enforce authentication, role separation and audit policy before allowing rights or editorial status changes. This module is a domain layer, not an HTTP server.

## Running tests

```sh
python -m compileall -q engine
python -m unittest discover -s engine/tests -v
```

Tests use synthetic fixtures only and do not require licensed music or real news audio.
