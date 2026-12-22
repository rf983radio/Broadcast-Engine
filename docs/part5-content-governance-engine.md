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

## Critical integration boundary

This module is implemented and unit-tested in isolation, but **the current Part 4 playout loop does not yet call it**. The integration contract is:

```python
from content_governance import ContentGovernanceStore

governance = ContentGovernanceStore(database_path, media_root)
eligibility = governance.decision_eligibility(
    decision, territory="IN", at=current_aware_timestamp.isoformat()
)
if not eligibility.eligible:
    # Do not hand this decision to the decoder.
    # Log reason_codes and request the next eligible decision.
    ...
# Only now hand the single approved decision to the existing output pipeline.
```

The runtime calls this check immediately before decoder/handoff, not only when a playlist is created. It does not spawn a second encoder. When `RF983_REQUIRE_CONTENT_GOVERNANCE` is unset, the adapter remains disabled for backward-compatible development; production acceptance must prove that the setting is enabled and that every enabled/selected item has been migrated and approved.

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
