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

## Runtime enforcement in continuous playout

The playout process can enforce this audit before it starts each selected media
item. Configure the private service environment:

```sh
RF983_REQUIRE_MEDIA_RIGHTS=1
RF983_MEDIA_RIGHTS_REGISTRY=/etc/rf983/media-rights.json
RF983_MEDIA_RIGHTS_TERRITORY=IN
```

When enforcement is enabled, the runtime audits **all enabled tracks and
Malayalam news assets** against the registry before decoding the selected
item. Any missing, expired, future-dated, inactive, duplicate, malformed or
out-of-territory permission blocks station playout. An absent registry or
audit error also blocks playout. The runtime keeps the supervisor heartbeat
alive, reports a credential-free policy error in runtime status, and retries
after the normal bounded playout delay. It does not silently skip an
unlicensed item and continue with other catalogue assets.

The default in the example environment remains `0` for backward-compatible
development installations. Set it to `1` on the production host only after
the operator-maintained registry is complete and independently reviewed.
A passing metadata audit is not legal clearance: verify master, publishing,
performer, neighbouring-rights, collecting-society and territory permissions
against the actual agreements. Keep evidence outside the Git repository.

This is a station-wide release/runtime policy: one enabled asset without
current permission blocks all playout, including otherwise cleared assets.
Disable or remove an asset only through the normal audited operator workflow;
do not weaken the registry to bypass a failure.
