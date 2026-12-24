# RF983 RADIO — Mega Development Launch Readiness Report

**Target:** 26 December 2026, night (Asia/Kolkata)  
**Snapshot:** 24 December 2026 — refreshed after the latest report revision passed all eight Python/Cloud jobs in workflow #51559329333; PR #436 passed all eight jobs in #51558639900; PR #437 passed its eight-job matrix in #51529930265; PR #438 passed all eight jobs in #51558546277; PR #439's intermediate head failed because a stale test patched the removed `shutil.copyfileobj` symbol; the latest head `22e94eb578ec6d97f2156cb77df0b7eef6b18a0e` passed all eight Python/Cloud jobs in workflow #51584859266 after the obsolete test was removed; website PR #50 passed #51558554490 and PR #51 passed #51559117860  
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
- PR #435 contains this documentation-only report. Its latest checked commit `627373d637cd7098e7211f8c3238bb525eac97f2` passed all eight Python/Cloud jobs in workflow #51559329333. Documentation CI is not station-readiness evidence.
- PR #420's current head `e1456e2c13fec3a0eae43048bd30417f1187e2da` passed workflow #51530150264 across all eight Python/Cloud jobs after its synthetic approval-expiry fixture was corrected. It overlaps PRs #431/#432 on `ops/newsroom_release_report.py`, so review the combined diff and merge order carefully rather than assuming independent changes. PR #431's current head passed all eight jobs in #51558531140; PR #432 and #433 also have green eight-job candidate workflows.
- PR #425's newest head passed all eight CI jobs after the rights-evidence fixture and release-runner test corrections.
- PR #434's current HMAC evidence-sealing head passed all eight CI jobs after earlier test failures were corrected; it remains open and unmerged. PR #439's earlier head `462cfa9fa009b40c372649b63c1a6fa817c90f6d` passed all eight jobs in workflow #51558759855. A later revision failed because a regression test still patched the removed `restore_bundle.shutil.copyfileobj` symbol after the implementation had moved to descriptor-based copying. The subsequent commit `22e94eb578ec6d97f2156cb77df0b7eef6b18a0e` removed that obsolete test, and the current head passed all eight Python/Cloud jobs in workflow #51584859266. This clears the stale-test failure but leaves the source-mutation-during-copy scenario without a dedicated regression test in the current suite. The PR hardens backup restoration with bounded streaming extraction, archive member limits, no-follow/non-blocking archive opens, exclusive output creation, and symlink/FIFO regression tests.
- PR #436 is the cross-Part-7/Part-8 integration candidate, targeting main. Its latest head `3f1dd7bbadb5c96828bf1543a98720ca233c53f9` passed workflow #51558639900 across all eight Python/Cloud jobs. It remains open and unmerged. PR #437 adds descriptor-pinned no-follow reads for evidence, sealed reports and HMAC key paths, with file type/size and stable-identity checks; its head `caa60811e7d83eb4746643a543d3f04f2c0cdf01` passed workflow #51529930265 across all eight jobs. PR #438 builds on the #437 hardening and adds non-blocking FIFO rejection for evidence artifacts, seal manifests and HMAC key paths; its head `8acbfe8ca08e8645d154954c20e79cc8e47efe6e` passed workflow #51558546277 across all eight jobs. These branches overlap and diverge from the latest #436 head. Do not merge them independently or blindly; select one consolidated integration path after comparing exact revisions. All remain open and unmerged.

### Listener website
- PRs #44, #45, #46 and #47 are merged into `RF983-Radio`. This includes the unified single-player shell, feed-runtime cleanup and browser-facing compatibility contracts.
- PR #49 adds bounded jitter to browser reconnect retries. Its website workflow #161 passed; the PR remains open. PR #50 adds release asset, offline precache and CI test-inventory integrity contracts; its head `e401d417015f16d8c2531cc99b39e8ae8c0eeb6f` passed workflow #51558554490. PR #51 independently checks freshness of playout and listener-probe timestamps before displaying ON AIR; its head `e1cae49d1b9081d510b5ffc554cddac822f5dda6` passed static-contract workflow #51559117860. Neither PR proves real production audio or availability.
- The website still has no verified production stream URL or deployment. Browser-contract tests are not real Chromium, Firefox, WebKit or mobile-device playback tests.

The green CI list above is a set of independent PR-head runs, not one combined end-to-end test on a single merged release commit. Current checked heads #420 (#51530150264), #431 (#51558531140), #436 (#51558639900), #437 (#51529930265), #438 (#51558546277) and #435 (#51559329333) passed their configured matrices. PR #439's earlier head passed #51558759855; a later head failed #51559329847 on the stale test patch, and current head `22e94eb578ec6d97f2156cb77df0b7eef6b18a0e` passed all eight jobs in workflow #51584859266 after removing that test. Website PR #50 passed its static-contract job in #51558554490, and PR #51 passed its static-contract job in #51559117860. These independent results do not substitute for a single merged-release end-to-end run.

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
| 4 — Website and listener experience | Merged #44–#47; #49 reconnect jitter; #50 release asset/offline precache/CI inventory integrity tests; #51 browser-side live-evidence freshness gate | One-player contract is integrated; no verified deployment, real stream URL or real-device acceptance. |
| 5 — Rights, source permissions and newsroom governance | #425 rights-evidence integrity checks; Part 5 readiness and source-permission manifests | Fail-closed tests exist; actual legal grants, territories, source permissions and human editorial approval remain unverified. |
| 6 — Music library and media operations | #422 multilingual rehearsal; #426 symlink rejection; #428 mutation detection; #429 stable backup snapshot; #439 bounded streaming restore extraction with symlink/FIFO defenses | Catalogue/media safety checks exist; actual licensed production library and independent production restore are unverified. |
| 7 — Newsroom release and evidence | #420/#431 rehearsal acceptance, #432 release-audit schema correction, #433 evidence-based gate; included in #437 | Synthetic end-to-end rehearsal passes candidate CI; real news sources, bulletin assets and editorial sign-off remain outstanding. |
| 8 — Operations, recovery and final release | #421 human authorization; #423/#430 operational evidence; #434 HMAC seal; #437 Part 7/8 combined gate and descriptor-pinned evidence reads; #438 FIFO hardening | Candidate integration #437 passed 8/8 and FIFO hardening #438 passed 8/8. No production host rehearsal, verified production backup restore, human GO or broadcast authorization. |

This matrix describes repository implementation and test evidence. It does not claim every Part is deployed or production-accepted.

## Engineering and security coverage

### Scheduler and newsroom
- UTC-normalized overdue bulletin handling and retry/completion lifecycle have dedicated tests.
- News remains higher priority than intro and music.
- Part 7 rehearsal and evidence gates use synthetic fixtures; they do not fetch external news, synthesize real bulletins, or approve editorial content.
- PR #437 combines Part 7 evidence validation, Part 8 operational acceptance and HMAC-sealed evidence, with descriptor-pinned no-follow reads to prevent symlink/replacement races. PR #438 adds non-blocking FIFO rejection on top of #437; its full eight-job CI matrix passed. The selected candidate still requires owner review and merge authorization.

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
2. PR #420, #425, #431, #434, #435, #436, #437 and #438 have green checked eight-job CI on their latest verified heads. PR #439's previous head passed; its current revision is awaiting workflow #51584821124 after correcting its test harness. Website PR #50 has a passing static-contract workflow. PR #438 includes FIFO hardening on top of #437. PR #420 overlaps #431/#432 on newsroom release audit; #436 diverges from the #437/#438 chain. Review overlaps and select one coherent merge path. All require owner review and explicit merge authorization.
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


## 24 December follow-up — latest integration checks

- PR #440 consolidates the Part 7 newsroom rehearsal/release-report changes overlapping PRs #420 and #431. Its current head `637d983bcf97e9416b64e0de6d6900b319eb3c38` passed all eight Python/Cloud jobs in workflow #51584852305. It remains open and unmerged; compare the full diff against the Part 8 candidate before selecting a merge order.
- PR #438 remains the strongest checked Part 7/Part 8 candidate among the overlapping unified-gate branches. Its current head passed all eight jobs in workflow #51558546277. PRs #436–#438 touch the same integration surface and must not be merged independently.
- PR #439's latest head `202c6d8adf831a05bfd81687012114a2f0a0c14d` has workflow #51584937685 queued. The preceding failed run exposed a redundant test that patched a removed module attribute; that duplicate test was removed, while the pre-existing descriptor-based source-mutation regression test remains. Do not call the latest head green until its run completes.
- Website PR #51 passed static-contract workflow #51559117860. PRs #49–#51 remain separate candidate changes; verify their current merge state before treating them as integrated.

These are PR-head CI results only. No production host, public stream endpoint, licensed media catalogue, real newsroom permissions, actual listener-side decode, 24-hour live soak, independent production restore, or human launch GO has been verified. The production decision remains **NO-GO**.
