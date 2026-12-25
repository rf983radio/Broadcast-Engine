# RF983 Server & Cloud — ChatGPT Control-Plane Architecture

## Status

Architecture baseline for Part 1 (RF983 Server & Infrastructure Software) and Part 2 (RF983 Cloud Platform & Management). This document records the implementation direction; it does not claim that a server, cloud host, MCP endpoint, ChatGPT connection, or production deployment exists.

## Mission

Build RF983-owned server and cloud management software that can be operated through an RF983-branded web console and, where the ChatGPT client/account supports custom MCP connections, through ChatGPT.

The software, source code, configuration, data model, policies, and branding belong to RF983. The runtime must execute on hardware RF983 owns or directly administers. No third-party hosted platform is a required production dependency. GitHub is source-code collaboration only, never part of the live service path.

## Selected software foundations

- **Coolify** is the candidate deployment/control-plane foundation. It is open-source software to install on an RF983-controlled Linux host; it is not compute infrastructure and does not provide a server by itself.
- **Nextcloud** is the candidate private-cloud/file platform. It is also software to install on an RF983-controlled host; it is not a storage service unless backed by actual persistent storage.
- **RF983 Control Plane** is our own adapter, policy layer, API, audit log, and branded dashboard. It must not expose vendor dashboards as the only RF983 interface.
- **RF983 MCP Gateway** is an optional adapter that exposes a small, explicitly allowlisted set of RF983 operations to compatible AI clients. It is not a bypass around RF983 authentication or authorization.

Coolify and Nextcloud are candidates, not yet installed, configured, security-reviewed, or accepted as production dependencies. Their versions and compatibility must be pinned and tested before deployment.

## Target logical architecture

```text
ChatGPT (only when custom MCP is supported and connected)
                |
       HTTPS + authenticated MCP
                |
       RF983 MCP Gateway
                |
   RF983 authorization / policy layer
                |
       RF983 Control API
          /          \
 Coolify adapter   Nextcloud adapter
          \          /
     RF983 audit + event records
                |
   RF983-controlled Linux host(s)
                |
 CPU / RAM / persistent storage / network
```

The RF983 web console uses the same Control API and authorization policy. The MCP Gateway and web console must not have separate, weaker privileged paths.

## Operating modes

1. **Development mode:** build and test source on Windows using WSL2/Docker Desktop if desired. Local development is not production hosting and requires the computer to be on while local services run.
2. **Self-hosted production mode:** install the stack on Linux hardware RF983 owns or directly administers. This is the target operating model.
3. **No-host mode:** continue building and testing source, schemas, policy checks, and CI without claiming that an always-on cloud or radio service exists.

Do not silently switch to a third-party hosted server or create external service accounts. Any change to the infrastructure-ownership rule requires explicit project-owner approval.

## MCP security contract

### Initial read-only tools

- `rf983.system.health`: return sanitized component health and version state.
- `rf983.server.inventory`: return validated operator-maintained node capacity and service inventory; omit secrets and private network identifiers. This is not live host discovery.
- `rf983.deployments.list`: list deployment identifiers, status, timestamps, and sanitized log summaries.
- `rf983.cloud.storage.summary`: return aggregate storage capacity and usage, not file contents.
- `rf983.backups.status`: report backup freshness and verification status.
- `rf983.audit.recent`: return redacted audit events.

### Mutating tools — later phase only

Potential operations such as deploy, restart, backup, restore, user/permission changes, and storage lifecycle changes must be implemented only after read-only acceptance. Every mutating call must:
- require an authenticated RF983 operator identity and explicit authorization;
- validate a typed, bounded request against a server-side allowlist;
- use an idempotency key where retry ambiguity exists;
- require explicit per-action confirmation for disruptive or destructive operations;
- record actor, action, target, outcome, timestamp, and correlation ID in an append-only local audit trail;
- return sanitized results without credentials, tokens, private keys, environment contents, or secret-bearing URLs.

### Prohibited capabilities

- No arbitrary shell, terminal, command execution, code evaluation, or unrestricted file read/write tool.
- No secret retrieval, credential display, private-key export, or environment-file read tool.
- No arbitrary network fetch, URL proxy, port-forward, tunnel, or public exposure tool.
- No direct access to Icecast source/admin credentials or the broadcast publisher's privileged controls.
- No delete/restore/reboot/firewall/DNS/TLS/permission mutation in the initial release.
- No tool may bypass the same authorization checks used by the RF983 operator API.

### Transport and deployment requirements

- Bind locally during development; do not expose an unauthenticated MCP endpoint.
- For remote ChatGPT connectivity, require a supported ChatGPT custom MCP connection, a publicly reachable HTTPS endpoint, valid TLS, strong authentication, strict tool allowlisting, rate limits, request-size limits, and origin/client validation supported by the protocol/client.
- Keep operator credentials and MCP tokens out of Git, browser bundles, logs, and tool responses.
- If the current ChatGPT plan/client cannot add custom MCP servers, keep the gateway compatible and test it with a supported local MCP client; do not claim ChatGPT is connected until the connection is actually established.
- ChatGPT access is optional management access. The website, cloud, and broadcast must continue operating if ChatGPT or GitHub is unavailable.

## Windows development

Windows remains the developer workstation. WSL2 Ubuntu and Docker Desktop may be used for local Linux/container compatibility tests. Production deployment is Linux-based. No instruction in this document requires the user's Windows PC to stay powered on for production; however, without an RF983-controlled always-on host, the production cloud cannot run.

## Delivery phases and acceptance gates

### Phase A — contracts and threat model
- Freeze tool names, request/response schemas, permissions, error model, audit fields, and prohibited operations.
- Document trust boundaries between MCP, control API, Coolify, Nextcloud, and the host.
- Confirm the no-third-party-runtime-dependency rule.

### Phase B — read-only local gateway
- Implement the MCP protocol adapter and typed read-only tools.
- Reuse RF983 authentication, authorization, redaction, rate limiting, and audit primitives.
- Add unit and integration tests for malformed requests, unauthorized access, secret redaction, oversized inputs, and adapter failures.
- Verify no arbitrary command or file access is possible.

### Phase C — RF983 web console
- Build a branded console for server inventory, service health, deployment status, storage summaries, backups, and audit history.
- Apply role-based access and CSRF/session protections; do not expose operator bearer tokens in frontend code.

### Phase D — controlled write operations
- Add one operation at a time after threat-model review and test coverage.
- Require confirmation for disruptive/destructive actions and prove auditability and rollback/recovery paths.

### Phase E — host installation and ChatGPT connection
- Install on an RF983-controlled Linux host after infrastructure exists.
- Validate HTTPS, authentication, firewall boundaries, backups, and recovery.
- Connect ChatGPT only if the user's ChatGPT account/client supports custom MCP servers; verify an actual tool call before marking connected.

## Release blockers and non-claims

- No production host, public IP, DNS name, TLS endpoint, persistent storage allocation, or hardware capacity has been supplied or verified.
- No Coolify or Nextcloud installation has been performed.
- No MCP server or ChatGPT custom connection has been deployed or tested by this architecture document.
- A software-only repository cannot create physical compute, storage, electricity, or public network connectivity.
- Do not claim 24/7 availability, zero cost, independent cloud ownership, or production readiness until measured on the actual RF983-controlled infrastructure.

## Relationship to the Broadcast Engine

The existing Broadcast Engine remains a separate radio runtime. The server/cloud control plane may report its health through narrowly scoped read-only status interfaces, but must not change playback or expose source credentials. Existing radio launch gates and self-hosted infrastructure policy remain authoritative.
