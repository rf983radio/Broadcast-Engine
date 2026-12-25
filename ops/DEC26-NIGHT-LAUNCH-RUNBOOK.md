# RF983 RADIO — 26 December Night Launch Runbook

## Purpose and release rule

This runbook is the operator sequence for the 26 December 2026 night-launch candidate. It is deliberately conservative: a green GitHub workflow is a code-quality signal, not evidence that the RF983-controlled production host, public website, stream, API, schedule, Malayalam news feed, rights catalogue or recovery path is live.

**Release decision:** launch only when the deployed host and every required acceptance report return GO using fresh evidence. Any missing, skipped, stale, contradictory or unverifiable check means NO-GO. Do not convert a failed check into a manual pass.

This runbook does not provision infrastructure, install packages, alter DNS, create credentials, change firewall rules, restart services, start playout or authorise broadcasting.

## 1. Change-control freeze

1. Review the open RF983 Broadcast Engine and RF983 Radio pull requests; confirm the exact head SHA and full CI matrix for every change selected for release.
2. Require review and explicit maintainer approval before merging. Do not merge merely to meet the calendar deadline.
3. Record the selected Engine and Website commit SHAs in the release record.
4. Do not deploy a GitHub Pages preview as the production station. Production must be served from the RF983-controlled host and its configured domain.
5. Keep a known-good rollback revision and verified backup before any production cutover.

## 2. Host ownership and prerequisites

The production host must be continuously powered and reachable without depending on an operator's personal computer. It must be controlled by RF983 and must have:

- A supported Linux installation and a dedicated least-privilege RF983 service account.
- Persistent data, media, database, backup and media-backup filesystems with tested read/write/execute access.
- Python 3.10+, FFmpeg with `libmp3lame`, ffprobe, systemd and the host-owned Icecast service.
- A private loopback control API, a strong operator token stored outside source control, and a private/local Icecast source URL.
- A populated default playlist, approved media, documented rights for every enabled asset, and a reviewed Malayalam-news source/editorial workflow.
- Verified backups and a demonstrated restore procedure.
- RF983-controlled DNS and valid HTTPS/TLS for the public website and API, with the public stream and API sharing the intended same-origin topology required by the website client.

Do not paste secrets into terminals that record history, tickets, chat, GitHub issues or CI logs. Do not place tokens or credential-bearing Icecast URLs in acceptance reports.

## 3. Read-only host preflight

Run from the deployed release checkout on the production host, using the same service account and environment that the radio services will use:

```sh
python3 ops/self_hosted_preflight.py --json
```

Require exit status 0 and every check to pass. The preflight is read-only. It verifies the local software prerequisites, private control bind, secret presence/length without printing it, private Icecast source shape, playlist configuration, persistent directory access, free-byte and free-inode reserves, and that Icecast is both active now and enabled to start at boot, while timedatectl confirms NTP synchronization.

The default reserve is 1 GiB free per persistent destination and 4,096 free inodes per destination. Change thresholds only through reviewed host configuration based on measured media growth and backup requirements; never lower them just to force a pass. The inode check must use `statvfs.f_favail`, which reports inodes available to an unprivileged service account; if that metric is unavailable, the check fails closed rather than substituting `f_ffree`, which may include reserved inodes.

A successful local preflight is not a public listener test and is not proof of audio output.

## 4. Production website and public endpoint cutover

Before configuring the website's `config.js`:

1. Confirm the RF983-controlled production hostname resolves to the intended host.
2. Confirm HTTPS certificate chain, hostname and renewal ownership.
3. Confirm the deployed website document root is the actual production build, not a repository checkout or preview.
4. Confirm the actual public stream URL and API base URL from the deployed RF983 services.
5. Confirm the stream URL and API base URL use HTTPS and the same origin, as required by the website client.
6. Confirm the API exposes only the documented public live-status fields. Do not expose operator credentials, internal paths, private source URLs, host details or database identifiers.
7. Confirm browser playback works from a clean browser session and that the page reports offline honestly when the stream is unavailable.

Never invent endpoint values or use placeholder URLs as production configuration. Keep public endpoint configuration empty until the real host, DNS, TLS, stream and API have been independently verified.

## 5. Ordered launch acceptance

Run the launch acceptance tool only against the actual deployed website root and production host environment. Set the required public website, stream and API variables in the protected service environment; do not put credentials on the command line.

Initial acceptance command:

```sh
python3 ops/launch_acceptance.py \
  --site-root /ABSOLUTE/PATH/TO/DEPLOYED/WEBSITE \
  --media-root /ABSOLUTE/PATH/TO/APPROVED/MEDIA \
  --output-dir /ABSOLUTE/PATH/TO/PROTECTED/ACCEPTANCE-DIRECTORY \
  --soak-seconds 300 \
  --listeners 5 \
  --audio-seconds 30
```

Replace every absolute-path placeholder with the verified production path. Do not run the command against a developer workstation or an unpopulated staging directory and call it production acceptance.

The ordered gate must establish:

1. Static audit of the deployed website and its configured production endpoints.
2. Public HTTPS website reachability.
3. Public live API schema and freshness contract.
4. Public programme schedule and Malayalam-news feed contracts.
5. Full operational acceptance, including host checks, recovery evidence, rights coverage, public stream reachability, multiple listener connections and decoded audio.

The initial five-listener/30-second audio rehearsal is a smoke acceptance only. It does not replace the longer continuous-stream soak, higher expected-concurrency test, restart/recovery rehearsal, backup restore rehearsal, or editorial and rights sign-off. Run those as separate recorded acceptance exercises before authorising a full public launch.

The acceptance command must return exit status 0 and a GO report. A skipped stage, missing public endpoint, absent live listener verification, unapproved media, incomplete rights coverage or failed recovery check is NO-GO.

## 6. Extended reliability rehearsal

Before opening the station to the public, record and review:

- A continuous stream soak sized to the intended operating window (target 24 hours where the available schedule permits).
- Concurrent listener tests at the expected launch load, with a safety margin.
- Independent audio decoding and audible-content checks throughout the stream, not merely an HTTP 200 response.
- Stream continuity across scheduled programme boundaries and playlist transitions.
- Controlled service-recovery rehearsal, including evidence that the watchdog detects failure and restores service without duplicate playout.
- Backup integrity and a restore into an isolated test location.
- Clock synchronization and schedule-boundary checks.
- Operator authentication, authorization, audit logging and emergency stop procedures.
- A manual editorial review of the Malayalam news output and proof that all music/media scheduled for broadcast has valid rights and permissions.

Do not claim a rehearsal passed unless its timestamped evidence, observed result and responsible operator are recorded.

## 7. Final go/no-go authority

The release owner must review the actual evidence bundle and verify:

- All mandatory launch acceptance sections are present, fresh and internally consistent.
- The final release verifier accepts the evidence bundle.
- The public stream is independently decoded and audible.
- The public website, live API, schedule and Malayalam news are served by RF983-controlled infrastructure.
- Rights, editorial approval, incident response and rollback are signed off.
- No unresolved critical/high-severity security or reliability issue remains.

A GO report is point-in-time evidence, not a guarantee of future uptime. Continue monitoring and keep the incident/rollback operator available during launch.

## 8. Rollback and stop conditions

Stop the cutover and declare NO-GO if the stream is silent, malformed or unstable; the public status lies about listener/audio health; schedule or news data is stale or incorrect; a rights or editorial approval is missing; the operator surface is exposed; TLS or DNS is invalid; storage/inode reserves are below threshold; backups cannot be restored; or service recovery fails.

Rollback to the last known-good RF983 release using the documented host procedure. Preserve logs and acceptance artifacts for diagnosis. Do not delete the failed release evidence or conceal a failed gate. Re-run the full acceptance sequence after remediation.

## 9. Release evidence record

Store the following in the protected RF983 acceptance directory, not in a public repository:

- Release timestamp and timezone.
- Engine and Website commit SHAs.
- Host preflight JSON report.
- Website deployment audit and public probe reports.
- Public API and public content-feed reports.
- Full operational acceptance report and artifact hashes.
- Extended soak, concurrency, decoded-audio, recovery and restore evidence.
- Rights/editorial sign-off and operator identity/approval.
- Final GO/NO-GO decision, rollback revision and incident contact.

Redact secrets, private source URLs, personal data and internal network details before sharing any report outside the production operations team.

---

**Launch principle:** “നിങ്ങളുടെ ലോകം. നിങ്ങളുടെ ശബ്ദം.” — reliable, lawful and verified broadcasting takes priority over meeting a date at any cost.


## 10. 26 December 2026 cutover clock

Use these checkpoints relative to the approved public launch time. If a phase overruns, do not compress or skip the next safety gate to preserve the announcement time.

| Checkpoint | Required work | Exit condition |
|---|---|---|
| T-180 min | Change freeze, release-owner assignment, commit/CI/review audit, DNS/TLS and rollback verification | Named owner, approved commits, real production endpoints and tested rollback |
| T-120 min | Host preflight, rights and governance, catalogue decode, backup freshness and restore drills | Every required host/media/rights/recovery check passes |
| T-60 min | Full ordered launch acceptance on the deployed site and production host | Complete fresh acceptance report; no skipped sections |
| T-30 min | Run the final report freshness/consistency verifier and independently listen to the public stream | Final verifier GO and actual decoded/audible audio |
| T-15 min | Release owner reviews evidence, unresolved issues, operator coverage and rollback | Explicit recorded human GO |
| T+0 to T+30 min | Controlled start under the approved host procedure; continuous observation of website, API, schedule/news, stream and watchdog | Stable service with no abort trigger |

### Capture the ordered acceptance report safely

The acceptance runner writes its report to standard output. Capture that exact output in the private acceptance directory; do not reconstruct or edit it:

```sh
umask 077
REPORT=/var/lib/rf983/acceptance/launch-acceptance.json
python3 /opt/rf983/Broadcast-Engine/ops/launch_acceptance.py \
  --site-root /var/www/rf983 \
  --media-root /var/lib/rf983/media \
  --output-dir /var/lib/rf983/acceptance \
  --soak-seconds 360 --listeners 5 --audio-seconds 30 \
  > "$REPORT"
```

Use the actual verified production paths. The example paths are valid only if those are the paths installed on the real RF983 host. Preserve the runner's exit status: 0 is GO, 1 is NO-GO, 2 means the runner could not start. Never continue after exit 1 or 2.

### Final launch-day report gate

Immediately after the ordered acceptance command exits 0, run:

```sh
python3 /opt/rf983/Broadcast-Engine/ops/launch_day_gate.py \
  /var/lib/rf983/acceptance/launch-acceptance.json \
  --max-age-seconds 7200
```

The verifier must exit 0. It checks the report timestamp, all five expected top-level sections, detailed check identities, recomputed summary counts, cross-section consistency and GO/NO-GO agreement. It does not rerun the probes or prove continuing health after the report was generated.

The operational section must carry exactly these ten evidence artifact identities: `host_clock_sync`, `readiness`, `runtime_rights_acceptance`, `backup_freshness`, `state_recovery_drill`, `media_recovery_drill`, `audit_integrity`, `incident_sources`, `public_audio_watchdog`, and `public_stream_acceptance`. The manifest validator rejects missing/unexpected/duplicate names, non-positive byte counts and malformed SHA-256 strings. This validates the manifest's completeness and shape; it does not independently authenticate the producer or recompute the private files' hashes at the final gate. Keep the original operational evidence directory protected and intact.

### Human authorization hold point

A machine-generated GO is necessary but not sufficient. The release owner must independently confirm the deployed website revision, public HTTPS website, API, schedule/Malayalam news, real decoded audio, India rights and catalogue approvals, backup restoration, rollback availability and staffed monitoring. Record approver, UTC time, approved Engine/Website SHAs and the private evidence location. Only that explicit human authorization permits the planned public launch.

If any checkpoint is missed, any evidence is stale or incomplete, or the independent listener cannot decode actual audio, record NO-GO and postpone. Do not shorten the soak, bypass the final verifier or waive a rights/recovery check to fit the clock.


## 11. Final owner authorization hold point

After the ordered machine acceptance and launch-day freshness/consistency gate
pass, complete the separate final human authorization hold point in
[LAUNCH-AUTHORIZATION.md](LAUNCH-AUTHORIZATION.md). Require five distinct
human GO approvals for the release owner, host operator, broadcast operator,
editorial/rights approver and independent verifier. Bind the record to the
exact Engine/Website commit SHAs and the exact acceptance-report timestamp.
The approval record must be private, timezone-aware, fresh and expire within
two hours. Do not create example approvals or reuse an earlier release record.

Run `ops/launch_authorization.py` as the last software gate before the
authorized operator's separately approved start procedure. The tool is
read-only and does not authenticate identities cryptographically or start
broadcasting. Any missing, stale, expired or mismatched approval is NO-GO.
