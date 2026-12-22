# RF983 full operational acceptance

Run this command on the RF983 host after the control, playout, monitor, watchdog and backup timers have been configured:

```sh
sudo -u rf983 sh -c '. /etc/rf983/rf983.env; export STREAM_URL; python3 /opt/rf983/Broadcast-Engine/ops/full_operational_acceptance.py'
```

For a longer public-stream acceptance window:

```sh
sudo -u rf983 sh -c '. /etc/rf983/rf983.env; export STREAM_URL; python3 /opt/rf983/Broadcast-Engine/ops/full_operational_acceptance.py --soak-seconds 3600 --listeners 10 --audio-seconds 60'
```

The command combines eight fail-closed local and live gates; its final release gate now requires eight independent evidence checks, including the Part 5 full-catalogue content-governance audit:

1. Local deployment and active systemd runtime readiness (`readiness_report.py --require-running`).
2. Runtime broadcast-rights enforcement: the playout unit must reference the configured private environment file, the gate must be explicitly enabled, and every enabled catalogue asset must have current broadcast permission for the configured territory.
3. Freshness of exactly one engine-state and one media-library backup class; duplicate, unknown, missing or stale classes fail closed.
4. Full isolated restore of the newest state/SQLite bundle into disposable temporary storage, followed by JSON structure, SQLite quick-check and owner-only permission verification.
5. Full media archive verification plus isolated temporary restore and restored-content checksum checks.
6. Authenticated local operator audit-chain verification.
7. Availability of all three local incident timeline sources: engine health, independent monitor and public-audio watchdog.
8. The independent public-stream release gate: host acceptance, monitor, stream soak, concurrent listener smoke test, media audit, broadcast-rights clearance, full-catalogue Part 5 content-governance clearance and FFmpeg decode/silence probe.

The live public-stream checks run only after all seven local prerequisite gates pass. The final report is GO only when every gate passes. Disabled runtime rights enforcement or content governance, missing or unsafe rights inputs, incomplete catalogue rights or Part 5 approvals, missing backups, unavailable incident sources, a corrupt archive, failed state or media restore, invalid audit chain or public audio NO-GO always produce NO_GO.

## Security and side effects

- The control API check is restricted to a loopback HTTP endpoint. The operator token is read from `RF983_OPERATOR_TOKEN`, sent only in the Authorization header and never copied into reports.
- The command never creates, deletes or restores production backups; both the state/SQLite recovery drill and media recovery drill restore only into disposable temporary directories.
- Reports and SHA-256 evidence manifests are written beneath `RF983_ACCEPTANCE_DIR` (default `/var/lib/rf983/acceptance`) with owner-only directory/file permissions.
- No report includes the listener URL, operator token, absolute backup paths or backup contents.
- The runtime rights check reads the configured environment file and static playout unit; it does not inspect systemd drop-in overrides or authenticate licence documents.
- No service is started, stopped, enabled or restarted; no schedule or media catalogue is modified; no evidence is sent to a hosted service.

## What GO means

GO is a point-in-time acceptance result for the configured host, current local recovery artifacts and the selected public listener checks. It is not a 24/7 uptime certificate, a capacity benchmark beyond the selected listener smoke test, off-host disaster recovery proof, or protection against a privileged host/database administrator rewriting local evidence. Keep separate offline or independently administered RF983-controlled recovery copies.

A NO_GO report includes per-gate reasons suitable for an operator to diagnose. Exit code 0 means GO, 1 means one or more acceptance gates failed, and 2 means the run could not safely start.
