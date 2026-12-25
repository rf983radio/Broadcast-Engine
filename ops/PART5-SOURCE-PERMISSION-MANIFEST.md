# Part 5 source-permission evidence manifest (schema version 2)

This file belongs inside the protected RF983 content-evidence directory. It is an operator-maintained index of real permission evidence; it is not itself a licence, grant, editorial approval, or legal opinion.

## Required shape

The filename defaults to `source-permissions.json`. The top-level object must contain exactly `schema_version` and `sources`. Each enabled news source must appear exactly once. Each entry must contain exactly these fields:

- `source_id`: exact source ID from the governance registry.
- `publisher`: exact registered publisher name.
- `canonical_domain`: exact registered domain, normalized to lowercase without a trailing dot.
- `official_url`: exact registered official URL.
- `reuse_basis`: exact registered reuse-basis description. This is descriptive metadata, not proof that the basis is legally sufficient.
- `evidence_ref`: relative path, beneath the evidence root, to the actual permission document or captured evidence.
- `evidence_sha256`: SHA-256 digest of the exact evidence bytes.
- `reviewer`: exact named reviewer recorded against the registered source.
- `reviewed_at`: timezone-aware timestamp matching the governance registry.
- `valid_until`: timezone-aware expiry matching the governance registry.

Example structure only — replace every placeholder with real registry values and real evidence. Do not use this example as an approval:

```json
{
  "schema_version": 2,
  "sources": [
    {
      "source_id": "<registered-source-id>",
      "publisher": "<exact-registered-publisher>",
      "canonical_domain": "<lowercase-registered-domain>",
      "official_url": "https://<registered-official-host>/<official-path>",
      "reuse_basis": "<exact-registered-reuse-basis>",
      "evidence_ref": "source-permissions/<source-id>-permission.pdf",
      "evidence_sha256": "<64-character-sha256-of-real-evidence>",
      "reviewer": "<exact-registered-reviewer>",
      "reviewed_at": "<timezone-aware-review-timestamp>",
      "valid_until": "<timezone-aware-expiry-timestamp>"
    }
  ]
}
```

## Fail-closed checks

The preflight rejects missing or extra enabled-source entries, duplicate source IDs, malformed/duplicate rights, asset, news and source record identifiers, identity-field drift, reviewer drift, mismatched review/expiry timestamps, expired permissions, malformed digests, evidence tampering, unsafe paths, symlinks, hardlinks, non-regular files, unsafe ownership/permissions, and evidence modified while being hashed. Every news item's source ID must resolve to an enabled, reviewed source, and its HTTPS URL host must be the registered canonical domain or one of its subdomains. The registered official URL must itself be HTTPS and use the exact canonical domain.

The manifest must be schema version 2. Schema version 1 is intentionally rejected because it does not bind the permission evidence to the complete registered source identity.

## Human responsibilities and limitations

- A SHA-256 match proves only that the checked bytes match the recorded digest. It does not prove authenticity, legal sufficiency, or permission for a particular broadcast use.
- A human must inspect the actual permission document and confirm that its scope covers the intended use, territory, language/translation, excerpts, attribution and dates.
- The source identity, permission scope, reviewer identity and editorial accuracy remain human decisions. Never infer or fabricate them to make a preflight pass.
- Keep this manifest and all underlying evidence on the RF983-controlled host, owner-only, with independent protected backups. Do not commit actual licences, private correspondence or source permissions to Git.
- This read-only preflight does not edit governance records, approve news, start playout or authorise broadcasting.


## Launch-readiness catalogue population gate

The Part 5 launch-readiness gate requires a non-empty enabled station catalogue and
requires the rights audit to report a rights record for every enabled asset. An
empty catalogue is not treated as a successful rights audit for launch purposes,
even though there may be no individual asset with a failing rights record. The
check is read-only and does not enable assets, add rights records, or authorise
broadcasting. A station must populate the catalogue with real media and have
human-verified rights before this gate can pass.
