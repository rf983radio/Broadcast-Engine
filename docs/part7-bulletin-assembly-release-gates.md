# Part 7 — Editorial bulletin assembly and release gates

This document describes the second Part 7 implementation milestone. It builds on
`engine/newsroom.py` and the existing Part 5 `ContentGovernanceStore`.

## What this milestone adds

`engine/newsroom_pipeline.py` validates a complete, already-produced bulletin
package against the Part 5 source/story registry. It requires:

- Unique story IDs that are already Part 5 eligible (current source identity,
  reuse basis, source review, rights, editorial approval and separate audio
  review).
- Original Malayalam-only bulletin script.
- A distinct editor and audio reviewer.
- An exact 10-minute audio asset verified through local FFprobe.
- A schedule beginning at :00 or :30 Asia/Kolkata and a 10-minute window.
- Per-story freshness classification: emergency (30 minutes), urgent (2 hours),
  standard (24 hours), background (7 days). The editor must choose the strict
 est class appropriate to the story; the class does not infer story urgency.
- A claim ledger: every factual claim must be marked verified, identify the
  included source story IDs, name its checker and provide a timezone-aware check
  timestamp.
- An explicit editor attestation that every name, place, number and date in the
  script has been checked, plus per-entity verification records mapped to sources.
  This is a human completeness attestation, not automatic entity recognition.
- Name/place/number/date verification can be recorded as claim ledger entries
  with `subject_key` and `value`. Conflicting values for the same subject key
  block the entire package.
- High-risk claims require a third, independent reviewer distinct from editor,
  audio reviewer and fact checker.
- Source attributions are generated from the reviewed Part 5 source records.
- Script and audio SHA-256 digests are included in the validation result.

The validator does not generate facts, perform entity recognition, independently
prove the claims, synthesise speech, or approve a bulletin. A passing package is
a structured preflight result, not a replacement for human editorial judgment.

## Package format

The caller supplies a JSON object with these fields:

```json
{
  "bulletin_id": "RF983-YYYYMMDD-HHMM",
  "story_ids": ["PART5_APPROVED_NEWS_ID"],
  "script_ml": "ORIGINAL MALAYALAM SCRIPT",
  "audio_path": "news/bulletin.mp3",
  "scheduled_start": "2026-12-26T18:00:00+05:30",
  "scheduled_end": "2026-12-26T18:10:00+05:30",
  "editor": "EDITOR_ID",
  "audio_reviewer": "AUDIO_REVIEWER_ID",
  "freshness_classes": {
    "PART5_APPROVED_NEWS_ID": "standard"
  },
  "entity_check_complete": true,
  "entity_checks": [
    {
      "kind": "place",
      "value": "VERIFIED PLACE NAME",
      "source_story_ids": ["PART5_APPROVED_NEWS_ID"],
      "checked_by": "FACT_CHECKER_ID",
      "checked_at": "2026-12-26T17:30:00+05:30",
      "verified": true
    }
  ],
  "claim_checks": [
    {
      "claim_id": "C1",
      "summary_ml": "MALAYALAM SUMMARY OF FACTUAL CLAIM",
      "source_story_ids": ["PART5_APPROVED_NEWS_ID"],
      "checked_by": "FACT_CHECKER_ID",
      "checked_at": "2026-12-26T17:30:00+05:30",
      "verified": true,
      "subject_key": "DISTRICT/FIGURE/DATE/ENTITY",
      "value": "VALUE AS VERIFIED AGAINST SOURCE",
      "high_risk": false
    }
  ]
}
```

All names, values, IDs, timestamps and evidence references are operator-supplied.
The example is a schema illustration only and contains no actual news.

## Freshness and conflicting information

Freshness is evaluated at the later of validation time and scheduled playout
start, using the source publication timestamp already recorded in Part 5, not
retrieval time alone. This allows advance preparation while still checking
freshness at the actual broadcast slot. Emergency items expire quickly.
Warnings must be rechecked at playout; this validator does not subscribe to live
alerts or know whether an issuing authority has updated a warning. Conflicting
claim values for the same `subject_key` are blocked. Editors must resolve
conflicts against primary evidence before rebuilding the package.

## Safe scheduler hand-off

The validated package reports its exact slot, story IDs, source attribution and
audio digest. It does not itself enqueue audio or change the live scheduler.
The operator must register the final audio as a Part 5-governed news asset and
approve it with the Part 5 CLI. Use the exact returned Part 5 `news_id` as the
`news_id` field when creating the Part 4 `/api/v2/news` schedule record; this
keeps the scheduler decision ID bound to the approved Part 5 record. The API
accepts the existing internal route and does not create a news-source feed. Run
the local CLI with
`python ops/validate_newsroom_bulletin.py --database PATH --media-root PATH
--package bulletin.json` after preparing the JSON package and audio file. Part 4 scheduling now accepts only 600-second Malayalam bulletins at :00 or
:30 Asia/Kolkata, and rejects duplicate items in the same half-hour slot.
Legacy non-compliant rows are excluded from due-item selection. Part 5 content
eligibility is mandatory for every news item even if the optional station-wide
governance flag is disabled. An ineligible bulletin is suppressed for its due
window and the scheduler resumes music; it does not hold the station in a retry
loop. The playout runtime also enforces the song boundary: its one-second schedule poll does not
interrupt an active music item or an already-running bulletin.
When that item finishes, the next scheduler decision selects due news ahead of
the station intro and normal rotation. Due news may interrupt an intro or
non-song fallback. This behaviour has unit coverage; real-host playout and
encoder acceptance are still required before production.

## Testing

```sh
python -m unittest discover -s engine/tests -p 'test_newsroom_pipeline.py' -v
python -m unittest discover -s engine/tests -v
python -m compileall -q engine ops
```

Tests use synthetic database records and a mocked FFprobe report. Production
acceptance still requires real 10-minute Malayalam audio, a successful local
FFprobe run and a separate human listening sign-off.
