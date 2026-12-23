# RF983 CLOUD control API

## Purpose and security boundary

`cloud/control_api.py` is a stdlib-only, read-only WSGI control API for RF983-operated
infrastructure. It does not provision resources, proxy arbitrary requests, expose shell or
Docker controls, or mutate files. Run it as a dedicated unprivileged service account on the
same RF983-controlled host as the Compose stack. Its listener is restricted to loopback;
an RF983-managed reverse proxy may expose selected routes over HTTPS after review.

## Configuration

Provide these environment variables through a protected service environment file or secret
manager. Do not put tokens in source control, command arguments, browser code or logs.

- `RF983_CLOUD_API_OPERATOR_TOKEN`: random, unique token of at least 32 characters.
- `RF983_CLOUD_API_ADMIN_TOKEN`: a different random token of at least 32 characters.
- `RF983_CLOUD_AUDIT_PATH`: absolute path to the audit JSONL file (default
  `/var/lib/rf983-cloud/audit/events.jsonl`).
- `RF983_CLOUD_STATUS_URL`: loopback Nextcloud status URL (default
  `http://127.0.0.1:8088/status.php`).
- `RF983_CLOUD_DATA_PATH`: configured data filesystem path (default
  `/var/lib/rf983-cloud/data`).
- `RF983_CLOUD_API_BIND` and `RF983_CLOUD_API_PORT`: loopback address and port
  (defaults `127.0.0.1:8090`).

The process refuses weak/equal role tokens and non-loopback bind addresses. Protect the
service environment and audit directory with owner-only permissions. The API does not
create credentials or write them to disk.

## Read-only routes

All routes except liveness require `Authorization: Bearer <role-token>`.

| Route | Role | Purpose |
| --- | --- | --- |
| `GET /health/live` | Public | Process liveness only; no dependency claims |
| `GET /health/ready` | Operator | 200 only when diagnostics are healthy; otherwise 503 |
| `GET /v1/inventory` | Operator | Repository-declared service inventory; not cloud-provider discovery |
| `GET /v1/diagnostics` | Operator | Compose service states, local Nextcloud status and data-filesystem capacity |
| `GET /v1/audit?limit=50` | Admin | Most recent 1–100 redacted API access events |

POST/PUT/PATCH/DELETE are not implemented. Inventory is explicitly marked
`repository-declared`; no hostnames, IP addresses, mount paths, credentials or file data
are returned. Health checks fail independently so one unavailable dependency does not hide
the state of other checks.

## Audit guarantees and limits

Each authenticated-route attempt (including denied access) is appended to a JSONL file with
UTC timestamp, fixed route name, role, outcome and HTTP status. Tokens, headers, query strings,
request bodies, source addresses and file contents are never recorded. The file is created
with mode 0600, opened with no-follow semantics where supported, checked as a regular file,
fsynced after each event and bounded to 16 MiB. When the bound or audit write fails, protected
API requests fail closed with 503. Rotate/archive the log under an approved RF983 operator
procedure; this API intentionally does not delete or rotate audit evidence.

This is a local append-only application log, not tamper-proof remote/WORM storage. Host root
can alter it. Restrict host access, include it in protected backup policy and export signed
copies only through a separately reviewed RF983-controlled process.

## Run locally for development

From the repository root, set unique throwaway tokens in the process environment and run:

```sh
python3 -m cloud.control_api
```

The service is not added to Compose startup automatically. Review a dedicated systemd unit,
service account, filesystem permissions and Nginx allowlist before enabling it on a host.
Do not forward admin routes to public clients. The console and optional MCP integration are
not connected to this API yet.

## Verification

```sh
python3 -m unittest cloud.tests.test_control_api -v
```

Tests use mocks and temporary files. They do not establish live Nextcloud authentication,
actual host inventory, reverse-proxy security, log backup, restore, performance or production
readiness.
