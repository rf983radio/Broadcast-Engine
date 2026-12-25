# RF983 RADIO — 26 December 2026 night-launch control room

**Purpose:** one operator-facing, fail-closed runbook for the proposed 26 December 2026 night launch. This is a procedure and evidence checklist, not proof that the station is deployed or ready.

**Decision rule:** the launch remains **NO-GO** until every mandatory gate below has fresh evidence from the actual RF983-controlled host, deployed website and public listener, plus explicit human approval. Green CI, a successful local preflight, or a populated checklist is not production evidence.

## 1. Launch scope lock

The initial public service is exactly:

- One RF983 RADIO station and one continuous public audio stream.
- One public player with one play/pause control and one volume control.
- Multilingual songs: Malayalam primary, with Tamil, Hindi, English and Telugu.
- Malayalam news bulletins every 30 minutes, on the station clock in `Asia/Kolkata`; music plays between bulletins.
- No separate website news player, alternate channel, unrelated programme category, autoplay requirement or second stream.

Any scope change after the release freeze requires an explicit owner decision and a fresh regression run. Do not improvise a second stream or silently change the bulletin cadence to meet the date.

## 2. Roles and authority

Record the real person taking each role in the private operator worksheet; do not invent names in this repository.

| Role | Responsibility | Required authority |
|---|---|---|
| Release owner | Final GO/NO-GO and launch/abort decision | Explicit human approval |
| Host operator | Host, firewall, DNS/TLS, Nginx, Icecast, systemd | Production host access |
| Broadcast operator | Playout, playlist, news clock, fallback audio | Broadcast control access |
| Editorial/rights approver | India rights and Malayalam bulletin approval | Actual source agreements and editorial sign-off |
| Independent verifier | Public website/API/audio, decode, listener and recovery checks | Separate client/network where possible |

No single CI result or automated agent may substitute for the release owner's decision. Do not put credentials, private URLs, internal addresses or raw evidence reports in this document or public PR comments.

## 3. Hard NO-GO gates

All rows are mandatory. A blank, unknown, stale, failed or unverifiable result means NO-GO.

| Gate | Pass evidence required | Automatic NO-GO examples |
|---|---|---|
| RF983-controlled host | Host acceptance, service state, storage headroom, power/network continuity plan | No reachable host; unverified hardware or network |
| Clock | Fresh host clock audit; systemd NTP sync or chrony within configured threshold | Unsynchronized clock; timezone mismatch |
| Website | Actual deployed site passes `website_deployment_audit.py`; public HTTPS page loads from an independent client | Missing assets, placeholder config, third-party runtime assets, invalid endpoints |
| Public API | Actual HTTPS `/api/live` returns bounded, valid, allowlisted JSON | Wrong origin, redirect, stale status, private/unknown fields |
| Public stream | Actual public HTTPS listener returns valid audio and independently decodes | Empty URL, HTML/JSON response, silence, failed decode, redirect downgrade |
| Schedule/news | Public feeds satisfy the agreed schedule and Malayalam-only half-hour bulletin contract | Missing/duplicate/off-grid bulletin, wrong language/timezone/duration, overlap |
| Media integrity | Full catalogue reconciliation and successful decode of every enabled item | Missing, corrupt, orphaned, mismatched or undecodable enabled media |
| India rights | Rights registry audit and per-asset content-governance approval, both fresh | Missing/expired/revoked/unreviewed rights or either production enforcement flag disabled |
| Listener/reliability | Concurrent listener smoke test, stream soak, reconnect and independent watchdog evidence | Listener failure, transport break, stale watchdog, excessive silence |
| Recovery | Successful isolated restore of state and media backups; verified checksums | Backup absent, restore untested, restore mismatch |
| Security | Host secret/permission audit, Icecast audit, effective Nginx security audit, operator API protection | Public control port, weak/misplaced secret, TLS/header/CORS boundary failure |
| Human acceptance | Named operator/editorial/rights/release owner approvals recorded privately | Any approval missing or conditional |

A GO from the software release gate means only that the submitted evidence met its configured checks at evaluation time. It does not prove legal validity of agreements, long-term capacity, 24/7 uptime or successful human editorial review.

## 4. Time-boxed execution plan (IST)

The target is the night of **26 December 2026**. The exact public start time is intentionally not invented here; the release owner must choose and record it privately.

### 23 December — engineering and inventory freeze

- Review open pull requests, resolve conflicts and rerun the full relevant CI matrix.
- Inventory the actual RF983-controlled host, OS, public address, DNS owner, domain, TLS renewal method, storage and bandwidth.
- Confirm the six project workstreams have implementation owners and evidence locations. Part 6 integration must be tracked in its designated repository when access is available.
- Confirm that the website's public stream/API values are real deployed endpoints, not placeholders. Never guess or commit them merely to make a check green.
- Freeze launch scope and publish the defect list with severity, owner and acceptance evidence.

### 24 December — installation and integration rehearsal

- On the target host, install/review the documented software and service units; verify permissions and secret handling.
- Configure Icecast, Nginx, the control API, playout, watchdog, backups and public routes under operator control.
- Populate the catalogue only with assets whose source, territory, term, permitted use and approvals have been checked.
- Enable production rights and content-governance enforcement only after the registry and every enabled asset have been reviewed.
- Deploy the website to the RF983-controlled document root and configure the exact public HTTPS endpoints.
- Run local host, Icecast, Nginx, website deployment, catalogue and clock audits. Fix failures; do not waive gates.

### 25 December — end-to-end rehearsal and recovery

- Run the ordered launch acceptance sequence against the actual deployed site, host, API, public feed and stream.
- Run concurrent listener, sustained stream soak, independent FFmpeg decode/silence, reconnect and watchdog checks.
- Verify the actual clocked schedule: Malayalam news at every :00 and :30 station slot, with music between bulletins. Confirm the actual bulletin audio is intelligible and editorially approved.
- Perform isolated state and media restore drills and verify restored checksums and service-readable permissions.
- Rehearse operator handover, incident escalation, stream failure response and rollback. Keep the public station stopped unless the release owner explicitly authorizes a rehearsal broadcast.
- Re-run all failed or stale evidence-producing checks after fixes; do not edit old reports to appear fresh.

### 26 December — release day

- Freeze application, configuration, media catalogue, schedule and rights registry changes before final evidence collection. Any subsequent change invalidates affected evidence and requires reruns.
- Collect a new complete evidence bundle from the final deployed revisions and actual public endpoints.
- Have an independent verifier check the public website, live API, schedule/news feed and decoded stream from outside the host network.
- Confirm the backup restore drill, monitoring/watchdog freshness, clock sync, disk headroom and operator availability.
- The release owner reviews every mandatory gate and signs GO or NO-GO. If any gate is unknown or fails, do not launch.
- Only after explicit approval may the authorized operator start public playout. Observe the initial operation continuously and record actual results privately.

## 5. Final evidence commands

Run on the target host as the dedicated `rf983` account with the protected runtime environment loaded. Use actual deployment paths and the actual public listener URL; do not paste secrets into shell history.

### Ordered acceptance

```sh
python3 ops/launch_acceptance.py \
  --site-root /var/www/rf983 \
  --media-root /var/lib/rf983/media \
  --output-dir /var/lib/rf983/acceptance \
  --soak-seconds 360 --listeners 5 --audio-seconds 30
```

Use the repository's current documented command and options if they have changed; do not bypass a required gate to preserve this example.

### Regression suite

```sh
python -m unittest discover -s ops/tests -v
```

Run the website repository's complete documented static-contract test suite as well. CI must be green on the exact candidate revisions.

### Evidence handling

- Keep raw reports in the owner-only evidence directory on RF983-controlled storage.
- Preserve the redacted combined decision and private SHA-256 manifest.
- Record candidate commit SHAs, deployed revision, evidence timestamps, test exit codes and operator sign-offs.
- Do not upload raw host reports, credentials, stream URLs, private file paths or personal data to public issues/PRs.
- Re-run checks when evidence exceeds the configured freshness window or when the host, website, endpoints, catalogue, schedule, rights registry or runtime configuration changes.

## 6. Launch-hour operating checklist

Immediately before authorized start:

1. Release owner announces GO and records the decision privately.
2. Host operator confirms clock sync, disk space, network reachability, TLS and service health.
3. Broadcast operator confirms the approved playlist, current news bulletin, next :00/:30 slot and safe fallback audio.
4. Rights/editorial approver confirms the enabled catalogue and bulletin are approved for the intended territory and use.
5. Independent verifier confirms public website, API and audio endpoints from an external network.
6. Authorized operator starts playout and verifies actual decoded public audio.
7. Observe at least one complete news boundary and the following music transition; do not infer success from the scheduler state alone.
8. Keep the watchdog and operator incident channel attended. Record deviations and timestamps privately.

## 7. Abort and rollback triggers

Stop or suspend the launch under the approved operational procedure if any of these occurs:

- Public stream is unavailable, is not decodable audio, or exceeds the configured silence threshold.
- The station clock drifts or a Malayalam bulletin misses, duplicates or overlaps its half-hour slot.
- Any enabled asset is found to lack valid rights/editorial approval.
- The public website/API exposes private data, loses TLS, serves a broken player or points to an unintended endpoint.
- Host storage, power, network, Icecast, playout or watchdog health becomes unsafe.
- The operator cannot establish whether the current output is approved and correct.

Rollback means return to the last known reviewed configuration or keep the public stream stopped. Do not substitute unreviewed music/news, bypass rights controls, expose the source mount or disable security checks to keep the station online. Preserve incident evidence privately and require a new GO before resuming.

## 8. Decision record (complete privately)

- Candidate website commit:
- Candidate Broadcast Engine commit:
- Deployed host identity (non-public internal record):
- Public website verified:
- Public API verified:
- Public stream decoded:
- Schedule/news cadence verified:
- Rights and content governance approved:
- Backup restore verified:
- Independent soak/listener/watchdog evidence:
- Outstanding defects:
- Release owner decision and timestamp (IST):
- Operator who executed the approved start:
- Post-start observation and incident notes:

Do not fill unknown values with estimates. Store the completed record and raw evidence in the protected RF983 operational archive, not in a public repository.

## 9. Explicit limitations

This runbook does not provision or purchase hosting, change DNS, issue certificates, configure a firewall, deploy the website, start services, start broadcasting, create rights agreements, approve news, or generate production evidence. Those actions require the actual RF983-controlled environment and authorized human operators. A repository-only change cannot certify the 26 December launch.


## 10. Final human authorization hold point

After the fresh machine acceptance report passes `ops/launch_day_gate.py`, run
`ops/launch_authorization.py` with a private approval record. The final gate
requires five distinct GO approvals: release owner, host operator, broadcast
operator, editorial/rights approver and independent verifier. The record must
reference the exact acceptance-report timestamp and the exact full Engine and
Website commit SHAs, and expires within 30 minutes.

See [LAUNCH-AUTHORIZATION.md](LAUNCH-AUTHORIZATION.md) for the private JSON
schema and exact command. A missing role, NO_GO, stale timestamp, expired
record, repeated approver or commit mismatch is a hard NO-GO. The verifier does
not cryptographically authenticate identities; the release owner must verify
the real approvals. It never deploys or starts broadcasting.

## 11. 25 December 2026 — all-parts integration candidate snapshot

The broad candidate is tracked in pull request
[ #446 — RF983 mega launch work across newsroom, security and recovery ](https://github.com/rf983radio/Broadcast-Engine/pull/446).

At the pre-update candidate head
`3e0316630afbf0341c3100e2afb7fd244ecfca18`, the GitHub comparison against
the current `main` branch reported 69 commits ahead and zero behind. The
candidate covers the 24-hour rehearsal and automation tests, newsroom
acceptance, media-rights and catalogue controls, unified Part 7/8 release
gates, evidence sealing, backup/restore protections, stream probes and
listener reliability checks.

No Actions workflow run was discoverable for that exact pre-update head when
this snapshot was recorded. The documentation update itself changes the
candidate head; require a complete fresh Python/Cloud CI matrix on the new
exact head before treating this candidate as CI-verified. Re-check the
comparison against `main` before merge because the default branch may move.

This is a repository integration checkpoint only. It does not establish a
provisioned RF983 host, deployed website, public stream/API, rights-cleared
media, approved news operation, public listener decode, 24-hour production
soak, independent production restore or human GO. Production remains NO-GO
until the evidence and approvals in this runbook are completed.
