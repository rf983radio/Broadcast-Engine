# RF983 RADIO — Part 5.5 Daily Operations Control

## Purpose

`ops/daily_operations_report.py` combines the existing Part 5 launch-readiness checks with a read-only audit of enabled programme windows and scheduled Malayalam-news media. It produces one private JSON handover artifact for the operator.

The report is deliberately not a playout controller. It never starts, stops, restarts, schedules or authorises broadcast. Its `broadcast_authorized` field is always false.

## Run on the RF983-controlled host

Run as the restricted RF983 service/operator account after the production environment is installed:

```sh
sudo -u rf983 python3 /opt/rf983/Broadcast-Engine/ops/daily_operations_report.py \
  --database /var/lib/rf983/automation.sqlite3 \
  --media-root /var/lib/rf983/media \
  --rights-registry /etc/rf983/media-rights.json \
  --territory IN --within-days 14 \
  --report /var/lib/rf983/reports/daily-operations.json
```

The runtime environment must contain the same three required gates and path settings used by the Part 5 launch-readiness command:

- `RF983_REQUIRE_MEDIA_RIGHTS=1`
- `RF983_REQUIRE_CONTENT_GOVERNANCE=1`
- `RF983_REQUIRE_MEDIA_PROBE=1`
- `RF983_MEDIA_RIGHTS_REGISTRY=/etc/rf983/media-rights.json`
- `RF983_MEDIA_ROOT=/var/lib/rf983/media`
- `RF983_MEDIA_RIGHTS_TERRITORY=IN`

A non-zero exit status means the daily check is blocked or the report could not be safely written. The report directory is created with mode 0700 and the report with mode 0600. Existing report paths must not traverse symlinks.

## What it checks

- The complete Part 5 rights, runtime-gate, catalogue, and expiry-watch result.
- Enabled programme timestamps must be timezone-aware, end after start, and use a valid IANA timezone.
- Enabled programme overlaps are release-blocking failures for this single-station playout. Each overlap is retained as structured evidence with both programme IDs; the operator must correct the schedule and rerun the report before daily readiness can pass.
- Enabled news must carry the `ml` language code, have a timezone-aware start, a positive duration, and resolve to a non-empty file inside the configured media root.
- Missing database/schema, malformed schedule rows and unsafe news paths fail closed.

The schedule audit uses SQLite `mode=ro`; it does not initialise schema or mutate the database. It validates file presence and basic metadata only. It does not decode audio, prove spoken Malayalam, establish rights, verify news facts or replace editorial/audio approval.

## Daily operator sequence

1. Run the report before the shift and retain its private output.
2. Resolve every failed check, including all programme overlaps; an overlap prevents daily readiness from passing.
3. Independently confirm the engine/control health and public listener audio; a local process heartbeat is not proof of listener audio.
4. Review rights expiry, source review and queued-news expiry warnings with the authorised editor.
5. Confirm human Malayalam editorial and audio approval, schedule revision and continuity media.
6. Record operator, reviewer, exceptions and handover in [the daily operations record](../docs/part5-daily-operations-template.md).
7. Re-run after any schedule/content correction. Do not bypass a failed rights, governance or media gate to fill airtime.

## Scheduling

The script is suitable for a host-local systemd timer, but installation and timer activation must be a deliberate host change after reviewing the unit's identity, environment file, paths and permissions. Do not enable it from a development workstation. The repository change does not install units on a server.

## Release boundary

A passing daily report is not whole-project launch approval, not proof of a running Icecast source, and not proof of decoded public audio. Parts 1–6 integration, target-host security review, independent listener verification and explicit project approval remain mandatory. Live broadcasting must remain disabled until those release gates are complete.


## News schedule-to-approval binding (26 December release control)

The daily operations audit now cross-checks every enabled operational news row against its Part 5 news_items, content_assets, news_sources, and governance_audit records. It requires the actual human approval audit event, matching editor identity, audio reviewer identity, and reviewed UTC schedule details. It is a release blocker if the operational start or duration differs from the exact approved UTC window, if the public title or media path differs from the reviewed headline/asset, or if the record lacks editorial approval, a timestamped editorial review completed before the slot, an independent human audio reviewer, or the corresponding human approval audit event, a verified enabled source, a current source review, source publication/retrieval chronology, or an approval expiry covering the scheduled slot.

This check is deliberately read-only. It does not change a news slot, approve content, or choose a replacement. Operators must correct the schedule or return the item to human review and approval. A mismatch is NO_GO, not an automatic adjustment.

The check verifies that the operational slot matches the governance record; it does not itself prove the legal sufficiency of source permissions or the accuracy of Malayalam reporting. The separate Part 5 evidence-provenance, rights, editorial, audio and whole-project launch gates remain mandatory.
