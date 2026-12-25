# RF983 MCP Gateway — Local Read-only Milestone

## Status

This milestone implements a local, read-only MCP stdio adapter for the existing RF983 control API. It does not create a public MCP endpoint, configure ChatGPT, provision a host, or add management/write tools.

## Requirements

- Python 3.10+; standard library only.
- Existing RF983 control API available on loopback.
- A strong operator token supplied through the process environment.
- No token or endpoint credentials in source files, browser bundles, logs, or tool output.

## Run on Windows

Use a local Python installation or WSL2. Start the RF983 control API in one terminal, then run the gateway in the MCP client's configured stdio process:

```powershell
$env:RF983_MCP_CONTROL_API_URL = "http://127.0.0.1:8783"
$env:RF983_OPERATOR_TOKEN = "<strong-local-operator-token>"
python ops/rf983_mcp_gateway.py
```

The gateway communicates over stdin/stdout using newline-delimited JSON-RPC MCP messages. Stdout is reserved for protocol messages. Do not run this in a terminal session that echoes or prefixes output.

## Available tools

- `rf983.system.health`
- `rf983.server.diagnostics`
- `rf983.server.inventory` (sanitized operator-maintained node/service inventory; not live discovery)
- `rf983.monitor.status`
- `rf983.watchdog.status`
- `rf983.backups.status`
- `rf983.listeners.summary` (hours 1–720)

All tools are read-only. The gateway uses fixed API paths, requires a strong operator token, only accepts a loopback API origin, applies a five-second timeout and 64 KiB response cap, and redacts secret-like fields and credential-bearing URLs.

## Security boundaries

- No arbitrary shell, command execution, filesystem browsing, URL fetch, proxy, tunnel, or dynamic API path.
- No mutating MCP tools.
- No access to Icecast source credentials or broadcast controls.
- No remote HTTP MCP transport in this milestone.
- No public listener or internet-facing API is created.
- The existing RF983 operator API remains the authorization boundary.

## ChatGPT compatibility

This stdio implementation is suitable for local MCP clients that support stdio servers. It is not itself a remote ChatGPT connection. A remote ChatGPT connection would require a supported client/account, a reviewed HTTPS transport, public reachability and stronger remote authentication. Do not expose this stdio process or the operator API directly to the internet.

## Validation

Run:

```sh
python -m unittest discover -s ops/tests -v
```

The gateway tests cover protocol initialization, tool allowlisting, notification handling, loopback-only API targeting, token requirements, bounded arguments, and redaction.
