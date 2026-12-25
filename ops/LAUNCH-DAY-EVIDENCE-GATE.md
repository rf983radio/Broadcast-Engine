# RF983 RADIO — launch-day evidence freshness gate

Run this after a successful `ops/launch_acceptance.py` rehearsal and immediately before the December 26, 2026 launch decision.

## Validate the report

Save the launch acceptance JSON in a private, RF983-controlled directory. Then run:

```sh
python3 /opt/rf983/Broadcast-Engine/ops/launch_day_gate.py \
  /var/lib/rf983/acceptance/launch-acceptance.json \
  --max-age-seconds 7200
```

The default maximum evidence age is two hours. The report timestamp must include a timezone and cannot be more than 60 seconds in the future. The age policy can be set between 60 seconds and 24 hours; keep the two-hour default for the launch cutover.

## What is checked

- Supported launch-acceptance schema version.
- Fresh, timezone-aware report timestamp.
- Exactly five expected top-level checks: static deployed website, live public website reachability, public live API contract, public schedule/Malayalam-news feed contract and full operational acceptance.
- Recomputed summary counts and GO/NO_GO consistency.
- Detailed static website, live website, public API, public content-feed and operational report summaries agree with the top-level checks.
- The operational evidence manifest contains exactly the ten required artifacts (clock sync, host readiness, runtime rights, backup freshness, state recovery, media recovery, audit integrity, incident sources, public audio watchdog and public stream acceptance), each with a unique name, positive byte count and well-formed SHA-256 digest.
- A skipped static website, live website, public API, public content-feed or operational check can never produce GO.

The output is deliberately redacted. It contains the decision, evidence age and one summary check, not private paths, URLs, credentials or raw operational reports. Exit status `0` is GO, `1` is NO_GO or invalid evidence.


The final verifier rechecks the operational artifact manifest as well as the ten operational check identities. It rejects missing or unexpected artifact names, duplicates, zero-byte entries and malformed digests. This verifies manifest completeness and structure; it does not independently hash private artifact files or prove their authenticity. The upstream operational producer must generate and validate the actual evidence files, and the protected evidence archive must retain them.

## Safety and limitations

This command reads one existing report. It does not rerun website, host, backup, rights, listener or audio probes; start/restart/configure services; modify files; or contact external services. A GO means only that the supplied acceptance report is fresh and internally consistent. It does not establish report authenticity, ongoing health after the report timestamp, or a successful launch. Run the full launch acceptance against the actual deployed site, actual RF983-controlled host, cleared media and public listener first. Never manufacture or edit a report to obtain GO.


## Five-gate report contract

The launch runner emits five top-level decisions. The freshness verifier requires
all five names exactly once and cross-checks each one against its corresponding
detailed evidence section. Each top-level check must contain exactly `name`,
`ok` and a non-empty `detail`; the top-level summary must contain exactly
`passed`, `failed` and `total`. Unknown, missing or wrongly typed fields are
rejected rather than silently ignored. The verifier rejects old three-check
reports, missing/unknown/duplicate names, contradictory summaries, malformed
detailed reports and any skipped prerequisite. Public API and schedule/news feed
contracts are first-class launch prerequisites, not implied by the website
reachability check.
