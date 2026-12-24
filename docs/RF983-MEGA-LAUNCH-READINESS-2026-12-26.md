# RF983 RADIO — Mega Development Launch Readiness Report

**Target:** 26 December 2026, night (Asia/Kolkata)  
**Snapshot:** 24 December 2026 — refreshed after PR #425 workflow #1692, PR #434 workflow #1712, PR #435 workflow #1713 and security-hardened PR #436 workflow #1717 each passed all eight jobs; website PR #49 workflow #161 passed  
**Repositories:** `rf983radio/Broadcast-Engine`, `rf983radio/RF983-Radio`  
**Scope:** all project parts, repository integration, security, CI evidence and launch decision.

## Executive decision

**Status: NO-GO for a live public launch at this snapshot.**

Substantial engineering is merged or under review, including scheduler recovery, stream-evidence gates, the single-player listener experience, rights governance, newsroom acceptance, media integrity, backup handling and final authorization controls. Green pull-request workflows prove only the tests run for those exact commits. They do not prove that the full system is deployed, connected to a public stream, operated for 24 hours, or authorized to broadcast.

The only confirmed project infrastructure is GitHub. No RF983-controlled production host, public stream endpoint, production DNS/TLS, deployed media store or independent production backup destination has been confirmed. This report therefore makes no claim of live service, public listener reachability, actual audio decoding, production backup/restore, or 24-hour uptime.

## Confirmed integration on the default branches

### Broadcast Engine
- PR #416 is merged: scheduler recovery and extended stream launch-gate integration.
- PR #417 is merged: strict full-duration audio decode evidence.
- PRs #418 and #419 have successful checked CI runs for listener-probe DNS boundaries and HTTPS downgrade rejection.
- PRs #421–#424 and #426–#433 have successful checked CI runs on their listed heads, covering human authorization, multilingual rehearsal, operational evidence, endpoint binding, media symlink rejection, listener decode, media mutation detection, stable backup snapshots, artifact validation, newsroom rehearsal, release-audit schema correction and Part 7 evidence-based launch gating.
- PR #435 contains this documentation-only report. Its own CI status is tracked separately and is not evidence of station readiness.
- PR #420 has now been rebased/updated onto `main`; its current head workflow #1718 passed all eight Python/Cloud matrix jobs. It overlaps PRs #431/#432 on `ops/newsroom_release_report.py`, so review the combined diff and merge order carefully rather than assuming independent changes. PRs #431/#432/#433 also have green eight-job main-based candidate workflows.
- PR #425's newest head passed all eight CI jobs after the rights-evidence fixture and release-runner test corrections.
- PR #434's current HMAC evidence-sealing head passed all eight CI jobs after earlier test failures were corrected; it remains open and unmerged.
- PR #436 is the cross-Part-7/Part-8 integration candidate, targeting main. It combines the Part 7 evidence gate, Part 8 launch-report contract, HMAC-SHA256 bundle verification, and exact sealed-report/evidence binding. Earlier integration runs #1696–#1701 exposed synthetic GO-path test-fixture issues; these were corrected. A further security review found that resolving paths before symlink checks could allow symlinked seal/evidence locations. The latest branch now validates absolute path components without following symlinks, requires the evidence root to remain inside the seal root, opens sealed reports with no-follow semantics, enforces regular bounded files, and detects file mutation during reads. Four regression tests cover symlinked seal root, key, evidence root and sealed report. The latest head workflow #1717 passed all eight Python/Cloud matrix jobs. PR #436 remains open and unmerged, so this is candidate-branch validation, not default-branch integration.

### Listener website
- PRs #44, #45, #46 and #47 are merged into `RF983-Radio`. This includes the unified single-player shell, feed-runtime cleanup and browser-facing compatibility contracts.
- PR #49 adds bounded jitter to browser reconnect retries. Its website workflow #161 passed; the PR remains open.
- The website still has no verified production stream URL or deployment. Browser-contract tests are not real Chromium, Firefox, WebKit or mobile-device playback tests.

The green CI list above is a set of independent PR-head runs, not one combined end-to-end test on a single merged release commit. The latest checked heads passed eight-job matrices: #425 workflow #1692, #434 workflow #1712, #435 workflow #1713 and security-hardened #436 workflow #1717. Website PR #49 passed workflow #161. These independent results do not substitute for a single merged-release end-to-end run.

## Programming contract

- One station and one continuous stream.
- Music languages: Malayalam primary, plus Tamil, Hindi, English and Telugu.
- Malayalam news bulletins every 30 minutes at :00 and :30, planned duration 10 minutes.
- Station intro is scheduled at fixed quarter-hour boundaries :00, :15, :30 and :45.
- News takes priority. An intro coinciding with news waits until the bulletin completes; missed intro slots coalesce to the latest quarter-hour boundary rather than building an unbounded backlog.
- Songs play between news and intro items.

The current `engine/tests/test_clock_intro.py` explicitly tests all four quarter-hour intro slots. The earlier claim of an unresolved :15/:45 versus :00/:15/:30/:45 discrepancy is withdrawn; it is not supported by the current default-branch tests. This verifies scheduler decision logic, not actual audio handoff or audible output.

News-source acquisition, editorial review, bulletin production, source permissions and reuse rights for actual content remain separate operational requirements. Synthetic rehearsal fixtures do not establish those approvals.


## All-parts engineering coverage

| Part | Repository evidence | Current assessment |
|---|---|---|
| 1 — Infrastructure and deployment foundation | Host bootstrap, self-hosted preflight, firewall, DNS/TLS, systemd and secret-permission audits | Tooling exists; no owned production host or deployment has been confirmed. |
| 2 — Automation and playout scheduling | UTC overdue-news recovery, retry/completion tests, fixed-clock intro/news priority tests | Scheduler logic is covered by CI; real playout and audible handoff are unverified. |
| 3 — Cloud/runtime and stream reliability | Cloud readiness, endpoint/DNS boundaries, HTTPS downgrade rejection, stream soak, listener load and audio decode evidence gates | Security and evidence tooling exists; no live public endpoint or 24-hour production evidence. |
| 4 — Website and listener experience | Merged #44–#47; #49 reconnect jitter passed CI | One-player contract is integrated; no verified deployment, real stream URL or real-device acceptance. |
| 5 — Rights, source permissions and newsroom governance | #425 rights-evidence integrity checks; Part 5 readiness and source-permission manifests | Fail-closed tests exist; actual legal grants, territories, source permissions and human editorial approval remain unverified. |
| 6 — Music library and media operations | #422 multilingual rehearsal; #426 symlink rejection; #428 mutation detection; #429 stable backup snapshot; Part 5/6 content preflight | Catalogue/media safety checks exist; actual licensed production library and independent restore are unverified. |
| 7 — Newsroom release and evidence | #431 rehearsal acceptance, #432 release-audit schema correction, #433 evidence-based gate; included in #436 | Synthetic end-to-end rehearsal passes candidate CI; real news sources, bulletin assets and editorial sign-off remain outstanding. |
| 8 — Operations, recovery and final release | #421 human authorization; #423/#430 operational evidence; #434 HMAC seal; #436 Part 7/8 combined gate | Candidate integration passed 8/8; no production host rehearsal, backup restore, human GO or broadcast authorization. |

This matrix describes repository implementation and test evidence. It does not claim every Part is deployed or production-accepted.

## Engineering and security coverage

### Scheduler and newsroom
- UTC-normalized overdue bulletin handling and retry/completion lifecycle have dedicated tests.
- News remains higher priority than intro and music.
- Part 7 rehearsal and evidence gates use synthetic fixtures; they do not fetch external news, synthesize real bulletins, or approve editorial content.
- PR #436 now combines Part 7 evidence validation, Part 8 operational acceptance, and HMAC-sealed evidence. The latest symlink-hardened main-based candidate workflow #1717 passed all eight jobs; owner review and merge remain outstanding.

### Rights and content governance
- Rights registry and private evidence-file integrity checks are designed to fail closed.
- SHA-256 file integrity proves the bytes match a recorded digest; it does not prove a licence is legally valid or grants the necessary territories, media, term or rights.
- Real agreements, source permissions, attribution, editorial sign-off and audio review must be supplied and independently checked.

### Media and backup
- Catalogue audits reject unsafe symlinks and detect media changes during integrity checks.
- Backup creation hardening checks stable source-file identity and archive integrity.
- CI fixtures are not a backup of the real production media library. No production restore to a separate destination has been demonstrated.

### Stream and cloud
- Extended stream evidence, endpoint binding, listener audio decode and 24-hour rehearsal gates exist in repository work.
- A listener smoke test is not capacity certification. A synthetic or local report is not evidence of a public endpoint.
- No actual public listener decode, continuous 24-hour public stream soak, reboot/recovery rehearsal or production host installation has been verified.

### Final authorization
- The human launch gate requires separate approvals bound to exact Engine and Website revisions and fresh machine evidence.
- The verifier does not authenticate human identities; the responsible owner must verify each approver and the scope of their approval.
- No final human GO authorization has been granted.

## Required integration and release sequence

1. Review current PR heads and merge bases; resolve conflicts without weakening fail-closed checks.
2. PR #425, #434 and #436 have green eight-job candidate-branch CI on their latest checked heads, but still need review and explicit merge authorization. PR #420 is still stacked on a non-default base and overlaps the main-based rehearsal/fix in #431/#432; it has no current-head CI and should be reconciled rather than blindly retargeted or merged.
3. Run the complete repository test matrix on the exact combined candidate commit, not merely separate green PR branches.
4. Review the combined Part 5/7/8 evidence schemas, endpoint/revision binding, freshness rules and private evidence handling.
5. Provision and verify an RF983-controlled host, protected configuration, pinned images, firewall, DNS/TLS, public stream/API endpoint and persistent media storage.
6. Populate and audit real music/news media and actual rights/source-permission records.
7. Run an approved non-production rehearsal, public listener audio decode, the required 24-hour soak and reboot/recovery checks.
8. Create a real backup and restore it to an independent destination; verify the restored media and database.
9. Complete desktop/mobile real-browser acceptance using the actual verified RF983 stream.
10. Obtain all required human approvals and explicit owner GO authorization only after every machine and live operational gate passes.

## Launch blockers

- No confirmed RF983-controlled production host or hosting arrangement.
- No verified public stream/API endpoint, production DNS or deployed TLS.
- No live listener decode, capacity or uptime evidence.
- No completed production 24-hour stream soak or reboot/recovery rehearsal.
- No verified production media library, independent backup destination or restore result.
- Real music/news rights and newsroom source/editorial approvals remain unverified.
- Real browser/device playback acceptance remains outstanding.
- Current launch PRs are not yet one fully validated, merged release candidate. PR #420 now has green main-based CI but overlaps #431/#432; PRs #420–#436 remain open pending review/integration, and the refreshed documentation PR needs CI on its latest commit.
- Final human launch authorization has not been granted.

## Meaning of this report

This is a repository and CI readiness snapshot, not a production acceptance certificate. A successful CI run proves only that the configured checks passed for that exact commit. It does not prove production availability, legal rights, live audio quality, public reachability, resilience, or permission to launch.

**Recommendation:** continue engineering toward the 26 December night target, but retain NO-GO until the infrastructure, real content, live tests, integrated release and human authorization are all evidenced.
