# Live Playout Operator Commands

Operator Studio now provides a real authenticated **Skip current track** action.

## Command lifecycle

1. `POST /api/v2/playout/commands` accepts only `{"action":"skip"}`.
2. The API reads fresh local playout status and binds the command to that exact `item_id`.
3. The command is atomically published to `RF983_PLAYOUT_COMMAND_FILE` (default: next to runtime status), with mode 0600 and a 30-second expiry.
4. The active playout loop polls between decoded audio chunks. It accepts only a command targeting the item still playing, terminates that item's decoder, and continues the existing persistent Icecast encoder with the next scheduler decision.
5. The playout process writes a credential-free acknowledgement to `RF983_PLAYOUT_COMMAND_RESULT_FILE` (default: next to runtime status). Read it through authenticated `GET /api/v2/playout/commands/latest`.

A second pending command is rejected rather than overwritten. Commands for a track that has changed and expired commands are rejected. The operator UI asks for confirmation and reports the outcome.

## Security and limitations

All command endpoints use existing bearer-token authentication. Command and result files are private (0600) and contain no stream URL, credentials or filesystem paths. Keep the API loopback-only or behind a properly secured TLS reverse proxy.

Only `skip` is implemented. Pause/resume and remote service restart are not exposed until their audio semantics and service-manager integration can be tested. If the playout process stops, no process consumes a queued command; the API refuses new commands unless runtime status is fresh and playing.
