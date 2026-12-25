# Part 1 — Master Development Coordination

## Purpose

This document defines the coordination contract for the eight RF983 RADIO workstreams. It is the project-level index, not a replacement for each part's engineering documentation or the independent production release gate.

**Target:** 26 December 2026, night.  
**Station timezone:** `Asia/Kolkata`.  
**Architecture:** one station, one continuous public stream, one website player.  
**Runtime infrastructure:** owned or directly controlled by RF983.

## Eight workstreams and ownership

| Part | Workstream | Primary responsibility |
|---|---|---|
| 1 | Master Architecture & Development Coordination | Cross-part contracts, dependency tracking, change coordination and evidence index |
| 2 | Server & Infrastructure | Host, storage, service supervision, backups and recovery |
| 3 | Cloud Platform & Operations | Self-hosted cloud operations, deployment, monitoring and rollback |
| 4 | Website & Listener Experience | One public player, one stream, accessible playback and honest status |
| 5 | Broadcast Engine | Continuous playout, scheduler, intro/news priority and recovery |
| 6 | Music Library & Broadcasting | Licensed multilingual assets, metadata, decode and rotation |
| 7 | Malayalam News Desk | Source provenance, original Malayalam scripts, editorial controls and speech assets |
| 8 | Integration, Security, Testing & Launch | End-to-end evidence, security, reliability rehearsals and final recommendation |

A workstream owner is responsible for implementation and truthful reporting. Part 1 coordinates dependencies; it does not substitute for the specialist owner or independently approve their production operation.

## Cross-part interface contracts

1. **Part 2 → Parts 3 and 5:** host operating system, persistent paths, service identity, local networking, time synchronization, storage and backup contracts must be documented before deployment integration.
2. **Part 3 → Parts 2, 4 and 5:** deployment configuration must use real RF983-controlled host values. Secrets remain in protected host configuration, never in Git.
3. **Part 5 ↔ Parts 6 and 7:** scheduler consumes only validated/licensed music and editorially approved Malayalam news assets. Missing safe content must fail closed to the approved continuity behaviour, never fabricate content.
4. **Part 5 → Part 4:** the website receives one public continuous audio stream and the documented public status contract. The website does not become a second broadcast scheduler or a separate programme/news player.
5. **Parts 2–7 → Part 8:** every deliverable needs reproducible test instructions, observed results, known limitations and evidence references.
6. **Part 8 → Part 1 / release owner:** blockers, risk severity, selected commit SHAs, test results and GO/NO-GO recommendation are reported. Only the release owner authorizes production launch.

## Broadcast contract

- Music languages: Malayalam (primary), Tamil, Hindi, English and Telugu.
- News: Malayalam only, scheduled every half-hour at station-local :00 and :30; target bulletin duration 600 seconds.
- Station intro: fixed 15-minute clock slots at :00, :15, :30 and :45.
- News wins when news and intro are due together. An intro delayed by news plays after the bulletin; missed intro slots coalesce rather than queueing repeated intros.
- News does not interrupt a song; the scheduler waits for the current song to finish.
- Time calculations use `Asia/Kolkata`.
- The public website exposes one stream player, one Play/Pause control and one volume control. No autoplay.

Any proposed change to these contracts requires explicit project-owner approval and coordinated updates to the affected parts and tests.

## Git and change-control protocol

- Use short-lived feature branches; do not commit directly to `main`.
- Open a pull request for every meaningful change. Include purpose, affected interfaces, tests, CI result, risk, rollback notes and production impact.
- Confirm the current base SHA and inspect open PRs before editing overlapping files.
- Avoid parallel edits to the same scheduler, release-gate, listener-load, website player or deployment files.
- A green CI run proves only the checks that ran. Record skipped, queued and unavailable checks honestly.
- Do not merge, close, force-push, deploy, start playout, change DNS/firewall, or modify production settings without explicit authorization.
- Never place credentials, private listener URLs, raw production reports or personal data in public GitHub content.

## Launch-critical dependency order

1. Confirm a continuously powered RF983-controlled host exists and is available independently of the user's Windows computer.
2. Confirm host bootstrap, storage layout, clock synchronization, local Icecast and service supervision.
3. Confirm protected environment configuration and private control API.
4. Populate and validate the music catalogue; independently verify broadcast rights for every enabled asset.
5. Establish authorized news sources, original Malayalam scripts, human editorial review and approved speech assets.
6. Validate scheduler and stream publisher on the target host.
7. Configure actual RF983-controlled DNS, TLS, public website, public API and one public listener endpoint.
8. Run host, rights, content-governance, public website/API/feed, audio decode, silence, listener, soak, recovery and backup-restore acceptance.
9. Review the complete evidence bundle and record a human GO/NO-GO decision.
10. Launch only after explicit approval; keep the rollback operator and monitoring active.

The sequence is dependency guidance, not a claim that any prerequisite is currently satisfied.

## Current repository scope and known coordination risks

The connected GitHub workspace currently exposes these two project repositories:

- `rf983radio/Broadcast-Engine`
- `rf983radio/RF983-Radio`

Do not represent these as all eight independent repositories. If a part uses another repository, the owner must provide its repository URL, branch, commit SHA and evidence references for inclusion in the master report.

Website PRs #44 and #46 implement the one-player direction and removal of dormant feed assets; PR #45 independently restores browser-side schedule/news feed validation. These branches need an explicit compatibility decision and must not be merged as if they were automatically compatible. The authoritative news/schedule validation can remain in the Broadcast Engine if the approved website experience has no schedule/news feed UI or runtime fetches.

Open PRs are not approved releases. Refresh PR state, head SHA, mergeability and CI immediately before review.

## Eight-part status snapshot format

Part owners should maintain a private JSON status snapshot matching schema version 1 consumed by `ops/project_coordination.py`. Each part must list its exact approved upstream dependencies: Part 3 depends on Part 2; Part 4 depends on Parts 3 and 5; Parts 5, 6 and 7 depend on Part 2; Part 8 depends on Parts 2–7; Parts 1 and 2 have no declared prerequisites. It requires exactly eight unique part reports, timezone-aware timestamps, explicit status, blockers, the approved cross-part dependency map, PR head SHAs/CI state, acceptance state and evidence references.

Example shape (illustrative metadata only; not actual project status):

```json
{
  "schema_version": 1,
  "generated_at": "2026-12-23T12:00:00+05:30",
  "project": {
    "name": "RF983 RADIO",
    "timezone": "Asia/Kolkata",
    "launch_target": "2026-12-26-night"
  },
  "parts": [
    {
      "part_id": "part-1",
      "title": "Master Architecture & Development Coordination",
      "owner": "ChatGPT",
      "status": "in_progress",
      "updated_at": "2026-12-23T11:55:00+05:30",
      "summary": "Master coordination contract under development.",
      "blockers": [],
      "dependencies": [],
      "pull_requests": [],
      "acceptance": {
        "status": "pending",
        "evidence": []
      }
    }
  ]
}
```

The actual snapshot must contain all eight parts. Keep it private because evidence references may identify internal operational artifacts.

Validate and create a redacted summary:

```sh
python3 ops/project_coordination.py \\
  --input /absolute/private/path/part-status.json \\
  --output /absolute/private/path/coordination-summary.json
```

The tool rejects duplicate JSON keys, unknown/missing fields, stale or future timestamps, incomplete workstream lists, incorrect dependency maps, unready prerequisites, malformed PR URLs/SHAs and unsupported states. It does not contact GitHub or authenticate the evidence. A part can report `ready` only with a passed acceptance state, at least one evidence reference, no blockers and successful CI for every listed PR.

**Important:** the summary always sets `launch_decision=NOT_AUTHORIZED`. It is a coordination aid, not the production release gate, rights approval, editorial sign-off or launch authorization.

## Required weekly/daily report from each part

Each owner reports:

- Work completed (with commit/PR links).
- Tests run and exact CI result (passed/failed/queued/not run).
- Interface changes and parts affected.
- Current blockers and severity.
- Production dependencies still missing.
- Acceptance evidence references and timestamp.
- Next concrete engineering task.

## Release-owner decision

The release owner must review the actual target-host evidence and all legal, editorial, security, reliability and operational prerequisites. A calendar deadline, successful unit tests, merged PRs or a green coordination summary never override a failed or missing production gate.

**Default on uncertainty: NO-GO.**
