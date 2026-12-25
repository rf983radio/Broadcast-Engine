# RF983 full operational acceptance

Run this command on the RF983 host after the control, playout, monitor, watchdog and backup timers have been configured:

```sh
sudo -u rf983 sh -c '. /etc/rf983/rf983.env; export STREAM_URL; python3 /opt/rf983/Broadcast-Engine/ops/full_operational_acceptance.py'
```

For a longer public-stream acceptance window:

```sh
sudo -u rf983 sh -c '. /etc/rf983/rf983.env; export STREAM_URL; python3 /opt/rf983/Broadcast-Engine/ops/full_operational_acceptance.py --soak-seconds 3600 --listeners 10 --audio-seconds 60'
```

Before running it, configure `RF983_CONTENT_EVIDENCE_ROOT` in the protected RF983 environment file to an absolute, owner-only directory containing the SHA-256-referenced rights/news source documents and the `source-permissions.json` manifest. The optional `RF983_SOURCE_PERMISSIONS_MANIFEST` selects a different manifest filename (relative to that evidence root); the default is `source-permissions.json`. The runtime `RF983_REQUIRE_MEDIA_PROBE=1` gate must also be enabled. Missing roots, missing manifest coverage, expired source permissions or evidence hash mismatches are NO_GO.

The command combines ten fail-closed local and live gates. The host-clock check runs first; the public-stream release gate runs last and includes independent evidence checks, including the Part 5 full-catalogue content-governance and source-evidence provenance audits:

1. Host clock synchronization (`host_clock_sync_audit.py`): systemd must report `NTPSynchronized=yes`, or chrony must report a normal leap status and an absolute measured offset within 0.5 seconds by default. Missing, malformed or unsynchronized evidence fails closed. This check is read-only and never configures NTP or changes the clock.
2. Local deployment, active systemd runtime readiness, persistent-storage headroom, and strict state/media backup recovery audit. Launch acceptance explicitly enables the read-only storage and disaster-recovery audits and requires source and backup paths to be on separate filesystem devices. Missing directories, insufficient free space, invalid/stale archives, or an unverified/same-device backup layout fail closed.
3. Runtime broadcast-rights enforcement: the playout unit must reference the configured private environment file, the gate must be explicitly enabled, and every enabled catalogue asset must have current broadcast permission for the configured territory.
4. Freshness of exactly one engine-state and one media-library backup class; duplicate, unknown, missing or stale classes fail closed.
5. Full isolated restore of the newest state/SQLite bundle into disposable temporary storage, followed by JSON structure, SQLite quick-check and owner-only permission verification.
6. Full media archive verification plus isolated temporary restore and restored-content checksum checks.
7. Authenticated local operator audit-chain verification.
8. Availability of all three local incident timeline sources: engine health, independent monitor and public-audio watchdog.
9. Fresh public-audio watchdog evidence: exactly one current `rf983-stream-watchdog` status snapshot must be healthy, have completed checks, and prove the latest sample decoded audio and ran the silence check.
10. The independent public-stream release gate: host acceptance, monitor, stream soak, concurrent listener smoke test, media audit, broadcast-rights clearance, full-catalogue Part 5 content-governance clearance, complete Part 5 readiness (including SHA-256 verification of local rights/news evidence and current source-permission manifest coverage) and FFmpeg decode/silence probe.

The live public-stream checks run only after all nine local prerequisite gates pass. The final report is GO only when every gate passes. Unsynchronized host time, disabled runtime rights enforcement, content governance or media probing, missing or unsafe rights inputs, absent/unsafe content-evidence roots, hash mismatches, expired/missing source-permission proof, incomplete catalogue rights or Part 5 approvals, missing or stale backups, unavailable incident sources, stale or unhealthy public-audio watchdog evidence, a corrupt archive, failed state or media restore, invalid audit chain or public audio NO-GO always produce NO_GO.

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


## Descriptor-pinned release evidence verification

The release evidence verifier opens the absolute evidence directory by walking
from the filesystem root with directory descriptors and no-follow flags. It
then opens the manifest and every report relative to that pinned directory
descriptor, without resolving artifact paths again. The evidence directory
and files must be owned by the verifier account and have owner-only permissions;
hard-linked files are rejected. Each file is checked for mutation while being
read, and the selected directory path must still identify the pinned directory
when verification completes. Platforms without the required descriptor-relative
no-follow primitives fail closed. These controls reduce symlink and path-swap
risks; they do not defend against a privileged host administrator or prove the
authenticity of the underlying rights/news source documents.
