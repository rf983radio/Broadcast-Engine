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

## Additional ingest and editorial acceptance controls

Asset metadata is treated as operator-supplied evidence, never inferred. Supplied metadata keys are restricted to the documented catalogue vocabulary; text fields must be non-empty, language tags must use BCP-47-style subtags, numeric duration/codec properties must be positive integers, and explicit/clean-edit flags must be booleans. Unknown fields and malformed values are rejected before the asset is registered. Unknown metadata may remain absent; the system does not invent titles, artists, genres or language values.

News candidate creation now requires an explicit timezone-aware source publication timestamp. Candidate source URLs must use HTTPS and contain neither embedded credentials nor fragments, and their host must match the reviewed source domain. Editorial approval requires two distinct named people: a Malayalam editor and a separate audio reviewer. A single operator cannot satisfy both review roles. The script check remains a Unicode-script check only; it does not prove spoken Malayalam, factual accuracy, pronunciation, legal reuse rights or source authenticity.

### Acceptance tests

- Approved current rights matching both requested territory and use permit eligibility; pending, rejected, expired, revoked, out-of-scope and malformed rights evidence do not.
- Any media byte change, missing file, empty file, unsafe path or missing registry evidence blocks eligibility.
- Invalid/unknown metadata fields, malformed language tags, non-positive media properties and incorrectly typed content flags are rejected.
- News requires Malayalam-script headline and script, an enabled identity-reviewed source, an explicit reuse basis, a source publication timestamp, retained evidence references, current source review and current asset rights.
- Duplicate source URLs and normalized headlines are rejected for human review; corrections remain linked to the original and invalidate the original bulletin only after the replacement is approved.
- Editorial and audio review must be performed by distinct named people; pending, withdrawn, corrected, expired or unreviewed news cannot be selected.
- Every approval, rights status change, correction and withdrawal is retained in the governance audit history.
- A passing repository test or preflight does not establish the legal validity of source/licence evidence. Human rights, editorial and listening decisions remain required.


## Launch hardening: duplicate media and audit history

New asset registration serialises its duplicate check and insertion in a SQLite `BEGIN IMMEDIATE` transaction. A SHA-256 digest already registered to another asset is rejected with `duplicate_media_sha256`; operators should attach additional rights grants to the existing asset rather than create another catalogue identity for identical bytes. The release catalogue audit also detects repeated digests already present in legacy databases and blocks affected enabled items.

News-source duplicate detection now compares a canonical HTTPS URL identity: hostname case, the default HTTPS port and trailing path slash do not create a second identity. Non-default ports remain part of the identity; malformed ports are rejected. Query strings remain significant because they can identify distinct source resources.

SQLite triggers reject ordinary UPDATE and DELETE operations against `governance_audit`. This protects against accidental or routine application-level alteration, but it is not cryptographic tamper-proof storage: a database administrator can alter the database file or drop triggers. Protect the database with host filesystem permissions, encrypted/off-host backups under RF983 control, and independent backup verification.

### Additional release acceptance

- Two asset registrations with identical SHA-256 bytes must not create two asset IDs.
- Legacy duplicate SHA-256 values in the enabled catalogue must make the release audit fail.
- URL case, default port and trailing slash variants of the same HTTPS news URL must be flagged as duplicates.
- Invalid URL ports must be rejected; query strings are preserved as identity-bearing URL data.
- Governance audit UPDATE and DELETE statements must fail through the normal SQLite connection.
- A privileged database administrator remains outside the protection boundary of SQLite triggers; independent backup and access controls are still required.


## Catalogue and rights input validation

Music metadata validation also checks mood/codec/container text values, a numeric 0–100 energy score, unique language tags, and consistency between the primary `language` and `languages` list. Rights records reject non-string or non-iterable use/territory scopes and non-string or oversized restrictions before they reach SQLite. These are structural checks only: a syntactically valid scope is not proof that the underlying agreement grants it.

