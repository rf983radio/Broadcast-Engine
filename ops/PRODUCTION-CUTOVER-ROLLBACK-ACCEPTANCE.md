# RF983 RADIO — production cutover and rollback acceptance

**Target window:** 26 December 2026 night launch  
**Mode:** controlled, operator-approved cutover only  
**Default decision:** NO_GO until every mandatory gate below has current evidence.

This runbook is an acceptance contract. It does not provision infrastructure, populate endpoints, start services, activate playout or authorize a broadcast. Execute only on an RF983-controlled host during an approved maintenance window. Keep the personal Windows computer out of the 24/7 service path.

## 1. Evidence rules

For every gate, record: gate ID, result (PASS/FAIL/NOT_RUN), UTC timestamp, reviewed commit SHA, operator, evidence location and a short redacted summary.

- NOT_RUN, missing, stale, contradictory, skipped or unverifiable evidence is NO_GO.
- Evidence must come from the target host or an independent test vantage point as appropriate.
- Keep raw logs, hostnames, private IPs, paths, credentials, tokens, certificates, licence records and editorial source material in RF983-controlled private storage.
- Public GitHub may receive only reviewed commit identifiers, workflow links and redacted non-sensitive summaries.
- A green CI run proves the tested code checks passed; it does not prove the deployed host or stream works.

## 2. Gate sequence

### G0 — release identity

- Freeze the candidate website and engine commit SHAs.
- Confirm all required pull requests are reviewed and intentionally merged by an authorized owner; do not deploy an unreviewed branch head.
- Run the complete required CI matrix against the exact candidate commits.
- Record dependency versions and the deployment package checksums.
- Confirm the deployment artifact contains no development fixtures, secrets or private evidence.

**Fail closed:** any unreviewed commit, dirty working tree, failing/pending required check or artifact/commit mismatch.

### G1 — host and ownership

- Identify the RF983-controlled always-available Linux host and named operator.
- Verify OS support, CPU/RAM/disk capacity, storage health, clock synchronization and reboot persistence.
- Verify firewall policy and that administrative access is restricted.
- Confirm the website, API, Icecast, playout, scheduler, monitoring and backup components run within the approved RF983-controlled boundary.
- Confirm production does not depend on GitHub or a third-party hosted radio, CDN, tunnel, database, backup, analytics or monitoring service to continue broadcasting.
- Verify a separately administered RF983-controlled recovery copy exists; same-host backups alone are insufficient.

**Fail closed:** no host, no named operator, insufficient capacity, unreviewed network exposure or no independent recovery copy.

### G2 — configuration and secrets

- Populate the production environment only on the target host using the approved root-owned configuration process.
- Keep the production approval switch disabled until all pre-cutover gates have passed and the owner explicitly authorizes the release.
- Verify restrictive ownership and permissions for the environment file and private key material.
- Verify the operator token is locally generated and not present in source, shell history, process arguments, logs or public artifacts.
- Confirm the public website stream URL and API base URL exactly match the deployed website configuration and allowed web origins.
- Confirm no example hostname, placeholder endpoint or test credential remains.
- Do not paste populated configuration or credential-bearing URLs into chat or GitHub.

**Fail closed:** any placeholder, mismatch, exposed secret, permissive file mode or unapproved production switch.

### G3 — network, TLS and service boundaries

- Validate Nginx configuration before reload.
- Verify the public DNS answer and TLS certificate chain from an independent network.
- Verify only intended public routes are exposed.
- Confirm the control API and Icecast source/admin interfaces bind privately.
- Confirm operator-only routes are not publicly proxied.
- Verify firewall rules, rate limits and security headers against the approved design.
- Verify the public stream route proxies to the intended private mount without exposing source credentials.

**Fail closed:** DNS/TLS mismatch, public operator endpoint, exposed source/admin interface, unexpected open port or failed external reachability test.

### G4 — data, media and recovery

- Create a fresh state/database backup and a separate media archive.
- Verify each archive and its manifest before rehearsal.
- Run the isolated combined state/database/media recovery drill.
- Verify a separate RF983-controlled recovery copy can be read and integrity-checked.
- Reconcile media file paths and catalogue references after the isolated restore.
- Confirm the populated environment, TLS keys and other required configuration have a separately protected recovery procedure.
- Record restore duration and operator actions; do not claim a tested RTO/RPO unless measured.

**Fail closed:** stale/corrupt backup, failed restore drill, missing media, missing configuration recovery or recovery copy on the same failure domain only.

### G5 — content and rights

- Verify every scheduled music item has documented rights for the intended service, territories, platforms and period.
- Confirm rights records are current and privately retained.
- Verify Malayalam news material has editorial approval, source verification, audio approval and a documented correction/escalation path.
- Confirm no unapproved media or test audio can enter the production playlist.
- Keep rights and editorial records private; publish only a redacted acceptance result.

**Fail closed:** any unverified rights, expired/unclear territory permission, unapproved news item or unresolved content complaint.

### G6 — controlled technical rehearsal

- Run local service health checks without enabling public broadcast.
- Verify API health and website configuration consistency.
- Verify Icecast listener and playout behavior using authorized test media in a non-public rehearsal.
- Decode the actual candidate audio output with an independent FFmpeg/ffprobe client.
- Exercise schedule transitions, empty-playlist behavior, watchdog detection and bounded recovery.
- Test process restart and host reboot recovery in a maintenance window.
- Run sustained playback and conservative concurrent-listener tests from independent networks.
- Verify monitoring detects silence, stale metadata, stream failure and recovery.
- Capture start/end times, interruptions, decode errors, resource utilization and recovery durations.

**Fail closed:** no independent audio decode, unexplained silence, invalid media, uncontrolled restart loop, failed reboot recovery or unmeasured sustained test.

### G7 — final authorization

The owner/operator must review the evidence for G0–G6 and explicitly record GO. A technical contributor or CI workflow cannot self-authorize the public broadcast.

Before authorization:
- Production approval remains disabled.
- No live playlist is started.
- No public listener endpoint is advertised as operational.

At cutover, follow the approved change window and verify public website playback from an independent network. Keep the operator available throughout the observation period.

## 3. Rollback decision and sequence

Trigger rollback immediately if public playback fails, audio is silent/corrupt, the wrong media is emitted, a rights/editorial concern appears, an operator route is exposed, secrets are exposed, or service recovery is unstable.

1. Stop the cutover and prevent further release steps.
2. If unauthorized or unlicensed content is on air, stop public playout immediately; do not continue broadcasting while investigating.
3. Disable public stream exposure at the approved edge boundary if required, without exposing Icecast source/admin interfaces.
4. Preserve private logs and incident evidence; do not publish raw diagnostics.
5. Restore the last known-good reviewed application/configuration release using the documented maintenance procedure.
6. Restore state/database/media only from verified compatible backups, with services stopped as required by the restore guide.
7. Verify file integrity, database health, media references, configuration permissions and service health before any restart.
8. Re-run independent listener decode and public website checks.
9. Keep the service offline if any verification fails. Record the incident, root cause, actions and owner approval before another cutover.

Do not improvise database/media restores on a running service. The existing two-file state/database restore is rollback-safe for handled process failures but is not crash-atomic across sudden power/kernel failure; retain verified recovery copies and keep services stopped during restore.

## 4. Launch decision record template

Record privately:

- Candidate engine SHA:
- Candidate website SHA:
- Host identity (private record reference only):
- Operator:
- G0 release identity:
- G1 host/ownership:
- G2 configuration/secrets:
- G3 network/TLS:
- G4 recovery:
- G5 rights/editorial:
- G6 rehearsal:
- G7 owner authorization:
- Decision: NO_GO / GO
- Decision timestamp (UTC):
- Evidence bundle reference:
- Rollback owner and contact procedure:

Do not fill unknown values with assumptions. Leave the decision NO_GO until all mandatory evidence is independently checked.

## 5. What this runbook does not prove

A completed document, successful unit test, green CI workflow or isolated restore drill does not prove that RF983 has an available host, correct DNS/TLS, authorized media, approved Malayalam news, a working public stream, listener capacity or 24/7 reliability. Those require live evidence from the actual controlled deployment and explicit owner approval.
