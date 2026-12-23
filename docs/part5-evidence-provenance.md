# Part 5 — Local evidence provenance preflight

ops/content_evidence_preflight.py verifies that the evidence bytes recorded by the Part 5 governance database are actually present in a private RF983-controlled evidence directory and match their recorded SHA-256 digests.

## Required evidence layout

The evidence root and every nested evidence directory must be owned by the RF983 service/operator account and have owner-only permissions (no group/world access). The verifier walks directories using descriptor-relative no-follow opens; it rejects symlinked path components, hard-linked evidence files, non-regular files, group/world-accessible files, empty files and files larger than 50 MiB. Every evidence_ref in content_rights and news_items is a relative path beneath that root. Absolute paths and traversal are rejected.

The root must also contain source-permissions.json (or the explicitly configured manifest name). Its schema is:

```json
{
  "schema_version": 1,
  "sources": [
    {
      "source_id": "SOURCE_ID_FROM_GOVERNANCE_DB",
      "evidence_ref": "source-permissions/SOURCE_ID.pdf",
      "evidence_sha256": "64-character SHA-256 digest",
      "reviewer": "HUMAN_REVIEWER_ID",
      "reviewed_at": "2026-12-20T10:00:00+00:00",
      "valid_until": "2027-01-01T00:00:00+00:00"
    }
  ]
}
```

The manifest must contain exactly one entry for every enabled news source and no unknown source IDs. Each enabled source must already have identity_verified=1; the manifest expiry must match the source registry review expiry and remain current. The evidence document bytes must match the supplied digest. These values must be entered by an authorised human after reviewing the actual permission; this tool does not create or infer permissions.

## Run

```sh
python3 ops/content_evidence_preflight.py \
  --database /var/lib/rf983/automation.sqlite3 \
  --evidence-root /var/lib/rf983/content-evidence \
  --source-permissions-manifest source-permissions.json
```

Exit code 0 means all recorded rights/news evidence references and all enabled-source permission records passed the byte-integrity and completeness checks at that instant. Exit code 1 means NO_GO. The check is read-only and uses SQLite read-only mode. It does not change rights status, editorial approvals, media or source permissions.

SHA-256 proves byte equality with the recorded digest, not authenticity, legal sufficiency, licence scope, source truthfulness or the right to broadcast. A human must verify those matters. Keep the evidence root mode 0700 and its files mode 0600, owner-controlled and independently backed up. Never commit licence documents, private correspondence or source agreements to Git.

This check never starts playout and always reports broadcast_authorized=false. It is an additional Part 5 release gate, not whole-project launch approval.
