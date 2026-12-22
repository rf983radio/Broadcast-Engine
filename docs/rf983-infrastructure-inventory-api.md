# RF983 Infrastructure Inventory API

## Endpoint

`GET /api/v2/infrastructure/inventory`

This is an operator-only endpoint. It uses the existing RF983 operator bearer-token authentication and rate limiter. It must not be exposed as a public website endpoint.

## Configuration

Set `RF983_INFRASTRUCTURE_INVENTORY_FILE` to a root/service-owned JSON file. If unset, the reader looks for `infrastructure-inventory.json` inside `RF983_DATA_DIR`.

Example:

```json
{
  "schema_version": 1,
  "updated_at": "2026-12-22T12:00:00Z",
  "nodes": [
    {
      "id": "primary-node",
      "name": "RF983 Primary",
      "role": "control",
      "status": "planned",
      "cpu_cores": 4,
      "memory_mb": 8192,
      "storage_gb": 100,
      "managed_by": "RF983"
    }
  ],
  "services": [
    {
      "id": "cloud",
      "name": "RF983 Cloud",
      "category": "storage",
      "status": "planned",
      "managed_by": "RF983"
    }
  ]
}
```

## Contract and safety

- Status values: planned, provisioning, online, degraded, offline, maintenance, unknown.
- At most 100 nodes and 100 services.
- IDs are unique and constrained to a short safe character set.
- Capacity values are bounded integers; booleans are rejected as numbers.
- Unknown fields are rejected, including credential-like fields.
- No IP addresses, hostnames, usernames, environment values, tokens, filesystem paths or private identifiers are returned.
- Missing inventory returns `available: false` with `source: not_configured`; it is not represented as an empty, verified fleet.
- This is an operator-maintained inventory, not live hardware discovery. A configured node with status online is an assertion by the inventory maintainer, not independent proof of reachability.

## MCP

The local RF983 MCP gateway exposes this endpoint through the read-only `rf983.server.inventory` tool. It does not provide deployment, restart, shell, or host mutation operations.

## Validation

Run `python -m unittest ops.tests.test_infrastructure_inventory -v` from the repository root.
