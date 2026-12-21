# RF983 media rights and broadcast eligibility

The rights audit is a fail-closed metadata gate for enabled tracks and Malayalam
news assets. It complements media decoding and catalogue integrity checks:
a decodable file is not automatically licensed for broadcast.

## Registry

Create an operator-maintained UTF-8 JSON file outside the Git repository and
protect it with the same access controls as other operational records. Each
enabled asset must have one entry keyed by its exact catalogue-relative path:

```json
{
  "schema_version": 1,
  "assets": [
    {
      "path": "music/example.mp3",
      "rights_holder": "Rights holder name",
      "licence_id": "RF983-LIC-0001",
      "evidence_ref": "internal-records/RF983-LIC-0001.pdf",
      "status": "active",
      "valid_from": "2026-01-01",
      "valid_until": "2027-12-31",
      "permitted_uses": ["broadcast"],
      "territories": ["IN"]
    }
  ]
}
```

Use actual verified agreement details; the example is not a licence. Do not
commit agreements, private evidence, personal data or credentials to Git.

## Run the audit

```sh
python3 ops/media_rights.py \
  --database /var/lib/rf983/automation.sqlite3 \
  --registry /etc/rf983/media-rights.json \
  --territory IN --json-out /var/tmp/rf983-rights-audit.json
```

Exit codes: 0 = no detected policy errors, 1 = one or more assets failed the
rights gate, 2 = audit could not be executed. The optional `--as-of YYYY-MM-DD`
supports deterministic reviews and testing; omit it for the current system
date. The audit is read-only and does not modify the catalogue, media or
registry.

## Fail-closed rules

Every enabled track and news asset must have exactly one registry record.
The record must identify a rights holder, licence, evidence reference, active
status, valid date range, explicit `broadcast` use and the requested territory.
Missing, expired, future-dated, duplicate, malformed or out-of-territory
records fail the audit. Entries not linked to enabled assets are warnings.

## Important limitations

This tool checks operator-supplied metadata only. It does not inspect the
underlying agreement, determine copyright ownership, validate collecting
society permissions, assess performer/master rights, check neighbouring
rights, establish royalty payments, or provide legal advice. Operators must
obtain qualified rights review before broadcast. News/editorial approval,
defamation review, source verification and Malayalam language verification
remain separate controls. Passing this audit is not legal clearance and does
not itself prevent playout; deployment policy must make a failed audit a
release blocker.
