# RF983 — 26 December Night Acceptance Addendum

**Snapshot:** 25 December 2026, latest checked GitHub state  
**Target:** 26 December 2026 night (Asia/Kolkata)  
**Purpose:** supersede older candidate-status statements in the main readiness report where they conflict with the exact revisions below.

## 1. Current candidate state

### Broadcast Engine — PR #454

- PR: https://github.com/rf983radio/Broadcast-Engine/pull/454
- Branch: `integrate/full-parts-launch-readiness-20261225`
- Exact current head: `84427c065a2292381f97774e05bdc6075747c7b1`
- Scope: 69 changed files; 4,737 additions; 205 deletions; 156 commits in the PR snapshot.
- GitHub state: open, unmerged, mergeable.
- Exact-head workflow #51745510119 completed successfully. All eight jobs passed: Python and Cloud checks for Python 3.10, 3.11, 3.12 and 3.13.
- The final security update replaces newsroom JSON report direct path writes with the descriptor-pinned atomic private writer, requires an existing operator-owned private output directory, rejects symlinked parent directories, safely replaces a symlink destination rather than following it, and adds regression tests.

**Important branch ancestry warning:** comparing PR #454 to current Engine `main` (`3eb8ade3e6afa945228c1164ce8119cb5f9db546`) reports 156 commits ahead and 5 behind, with a merge base at `290740d2cfb37a0d85cd4b8468aebe407b6ea8cd`. It is therefore diverged, not a zero-behind current-main branch. Do not merge it directly or combine it with another candidate without first refreshing/reconciling against the latest main and rerunning the complete matrix on the synchronized exact head.

### Website — PR #52

- PR: https://github.com/rf983radio/RF983-Radio/pull/52
- Branch: `integrate/rf983-listener-website-release-20261225`
- Exact head: `76c1a1efefc5a7bf8165f03433733a047807c2a5`
- Scope: 9 changed files; 9 commits ahead and zero behind website `main` (`26cabdd68af27102eb8919a2a9daddddee79247b`).
- GitHub state: open, unmerged, mergeable.
- Exact-head static-contract workflow #51742935584 passed.
- Integrates bounded reconnect jitter, release-asset/offline-precache/CI inventory integrity, and independent freshness validation before showing ON AIR.
- This is static/browser-contract CI, not real-device playback or public deployment.

Do not merge website source PRs #49, #50 or #51 independently alongside #52; #52 is their combined review candidate.

### Related Engine candidates

- PR #453 is a narrower predecessor to #454; its checked head `a07f3bd5ff49bbdd8d82726f7f5cb7da0ae07a24` passed workflow #51744186988 (8/8).
- PR #452 bounded audio-decode probe passed workflow #51744030813 (8/8).
- PR #451 newsroom + Part 7/8 candidate passed workflow #51743824847 (8/8).
- PR #454 is the broader candidate, but its five-commit divergence from current main must be resolved before any merge decision.
- The current report PR #435 must receive a fresh documentation CI run after this addendum is committed.

## 2. What the latest Engine candidate contains

The 69-file candidate integrates the newsroom and Part 7/8 release gates, HMAC-sealed evidence, descriptor-pinned/no-follow evidence reads, FIFO/special-file rejection, bounded backup restore, listener DNS checks, bounded FFmpeg sample decode, Cloud HTTPS downgrade protection, media symlink/mutation detection, explicit human authorization, synthetic multilingual 24-hour scheduler rehearsal, operational artifact completeness, endpoint fingerprint correlation, private rights-evidence integrity checks, stable media backup creation and launch-day evidence-manifest validation.

The latest hardening additionally secures newsroom report output paths. The CI result proves the configured repository test jobs passed for the exact head only.

## 3. Required 26 December acceptance sequence

Use this as an operator checklist. Attach evidence to the exact Engine and Website commit SHAs being considered; do not reuse stale evidence after either revision changes.

1. **Freeze and identify candidates.** Record current `main`, candidate branch names, exact full SHAs, PR URLs, workflow run IDs and artifact hashes. Compare each candidate to the latest `main`. Resolve divergence on a new feature branch; do not rewrite or force-push shared branches.
2. **Re-run integrated CI after synchronization.** Require every configured Python/Cloud job on the synchronized Engine head and the website static-contract suite on the synchronized Website head. Record failures and fixes; never infer a green result from source PRs.
3. **Review security-sensitive diffs.** Specifically inspect path handling, no-follow opens, private evidence permissions, HMAC key handling, redirect policy, DNS boundaries, media identity checks, archive extraction limits, output replacement and failure-closed behavior.
4. **Verify production ownership and infrastructure.** Confirm an RF983-controlled host, operator access, DNS ownership, TLS certificate, firewall policy, service supervision, persistent storage, protected secrets and rollback access. No production host has yet been confirmed in the available project evidence.
5. **Verify actual content rights and newsroom approval.** Review the actual signed music licences, territories, term, platforms, attribution and permitted uses. Verify news-source permissions, source provenance, Malayalam bulletin scripts, editorial review and audio approval. Hashes prove file integrity only; they do not prove legal validity or scope.
6. **Verify the actual stream endpoint.** Run the bounded listener decode probe against the operator-confirmed public HTTPS endpoint. Preserve DNS/TLS, HTTP, decoder and timestamp evidence. A short sample decode does not certify the full programme, capacity or uptime.
7. **Complete live operational rehearsal.** Run a real 24-hour stream soak on the controlled environment, including restart/recovery and schedule continuity. The synthetic 24-hour scheduler rehearsal is not a substitute.
8. **Verify backup and restore independently.** Create a backup from the real production media/state and restore it to a separate off-host destination. Verify hashes, expected files, permissions and service recoverability.
9. **Complete real-device listener acceptance.** Test the deployed website and actual stream on supported desktop and mobile browsers, with user-initiated playback, pause/resume, reconnect and status freshness. Static contract tests are not device playback tests.
10. **Verify monitoring and human ownership.** Confirm alert delivery, named operator coverage, escalation and rollback procedure. Independently verify approver identities and authority; role labels or evidence signatures alone do not authenticate a human.
11. **Human GO decision.** Only after all required evidence is fresh, complete and independently reviewed may the responsible owner authorize merge, deployment, schedule activation and broadcast as separate explicit actions.

## 4. Production decision

**NO-GO for live public broadcasting at this snapshot.**

Still unverified: RF983-controlled production host; production DNS/TLS and public stream/API; deployed website; actual rights-cleared music and approved news; public listener decode; real 24-hour production soak; independent off-host restore; real-device playback; monitoring/alert coverage; and final human GO.

The Engine candidate is also five commits behind and diverged from current `main`; synchronize and rerun CI before merge consideration. Green CI and synthetic rehearsal do not waive any external acceptance requirement.

## 5. Authorization boundary

This addendum performs repository documentation and CI work only. It does **not** authorize or perform a merge to `main`, deployment, production service start, schedule activation or broadcast. All candidate PRs remain review-only until the owner explicitly authorizes the relevant action.
