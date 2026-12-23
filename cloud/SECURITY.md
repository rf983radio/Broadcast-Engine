# RF983 CLOUD security model

## Trust boundaries
- Browser clients are untrusted. Console code must never contain service credentials or bypass authorization.
- Nextcloud is the initial file-content and user-permission authority.
- MariaDB and Redis are private dependencies, not published on host ports.
- RF983 Control API is a future policy/audit adapter. It must validate identity, role, resource ownership and operation scope per request.
- Optional MCP must use the same policy layer as the web console.

## Required controls
1. HTTPS only at the public reverse proxy; enable HSTS after HTTPS is stable.
2. Keep Nextcloud HTTP bound to 127.0.0.1; database/Redis stay on a private Docker network.
3. Use unique random database passwords; never run with example placeholders.
4. Enable administrator MFA, least privilege, quotas and conservative sharing defaults.
5. Protect sessions, CSRF tokens, WebDAV app passwords and recovery codes. Never expose them to MCP.
6. Audit login, file mutations, shares, permission changes, admin actions and restores; redact tokens and file contents.
7. Rate-limit and bound request sizes; validate paths, filenames and archive extraction.
8. Patch Nextcloud, apps, images and host OS on a tested schedule; pin image digests before production.
9. Encrypt backup media and restrict restore authority. A checksum proves integrity, not confidentiality.
10. Run vulnerability/configuration checks before public exposure.

## MCP restrictions
Initial MCP surface should be read-only: sanitized health, aggregate storage use, backup freshness and recent redacted audit summaries. Never expose arbitrary shell, Docker control, SQL, secret retrieval, raw file contents or unrestricted user impersonation. Mutations need review, user confirmation, scoped authorization and durable audit.

## Known gaps
RF983 identity, SSO, role mapping, API gateway, audit aggregation, upload scanning, malware detection, integrity reconciliation, MFA policy enforcement and MCP are not implemented. Nextcloud controls remain authoritative until a tested adapter exists.


## RF983 Control API baseline

The read-only control API in [CONTROL-API.md](CONTROL-API.md) adds separate operator/admin
bearer roles, loopback-only binding, fixed read routes, sanitized dependency diagnostics and
a bounded local audit log. It deliberately has no write endpoints or shell/Docker mutation
surface. The API is not yet integrated with Nextcloud identity, browser sessions, MFA, SSO or
MCP. Tokens are static service credentials; rotate them through the RF983 host's protected
secret procedure. The local audit file is not tamper-proof against host root.


## Backup and recovery isolation

Backup destinations must be owner-only, separate from the source checkout, and inaccessible
to the public web/API account. The backup helper publishes only complete timestamped backup
sets using a same-filesystem atomic rename; failed runs remove unpublished partial sets and
attempt to disable Nextcloud maintenance mode. Operators must treat a failed maintenance
mode cleanup as an incident.

The restore rehearsal utility validates a strict two-file checksum manifest and rejects
unsafe tar members (links, special files, traversal, duplicate paths, unapproved roots and
size-limit violations). Extraction normalizes all staged permissions and never executes SQL,
starts containers or touches production. The full restore remains a separate manual,
isolated operator procedure. A checksum or successful staging run is not proof of
confidentiality, application integrity or recoverability.
