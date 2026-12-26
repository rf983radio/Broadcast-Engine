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
| 1 | Cloudflare & Infrastructure | Inspect and configure owner-approved Cloudflare resources, hosting interfaces, storage, deployment integration and infrastructure contracts |
| 2 | Website & Listener Experience | Preserve the approved website design; maintain one accessible listener player and integrate the real stream/status interfaces |
| 3 | Music Library & Playlist Engine | Catalogue metadata, multilingual rotation, playlist selection, media integrity and music-library acceptance |
| 4 | Broadcast Engine & Continuous Audio Playout | Decode programme media, maintain one persistent encoder/publisher, recover playout and expose the stream interface |
| 5 | Malayalam Newsroom & Content Governance | Source evidence, original Malayalam scripts, editorial/audio review, rights eligibility and bulletin release |
| 6 | Station Scheduling & Broadcast Automation | Asia/Kolkata fixed-clock rules, news/intro priority, song-safe boundaries and scheduler integration |
| 7 | Security & State Hardening | Cross-cutting secure file/state handling, access controls, secrets/log hygiene and security regression tests |
| 8 | Integration, Operational Release Gates & Launch | Integrate Parts 1–7, verify full-system evidence, conduct release rehearsals and make the final GO/NO-GO recommendation |

A workstream owner is responsible for implementation and truthful reporting. Part 1 coordinates dependencies; it does not substitute for the specialist owner or independently approve their production operation.

## Cross-part interface contracts

1. **Part 1 → Parts 2–8:** publish only verified hosting, storage, deployment, network and resource interfaces; no part may invent hostnames, endpoints or credentials.
2. **Parts 1 and 5 → Part 3:** the music library uses the approved media-storage interface and records the rights/provenance fields required by governance.
3. **Parts 1, 3, 5 and 6 → Part 4:** the broadcast engine consumes the approved catalogue, governance decisions and schedule decisions through one continuous playout/encoder path.
4. **Parts 1 and 4 → Part 2:** the listener website consumes the real public stream/status interfaces while preserving one player and never creating a second scheduler.
5. **Parts 3 and 5 → Part 6:** scheduling selects only eligible catalogue items and approved Malayalam bulletins; news waits for songs and may pre-empt only an intro.
6. **Parts 1–6 → Part 7:** security review covers every workstream's filesystem, secrets, network, API, media and release boundaries.
7. **Parts 1–7 → Part 8 / release owner:** integrate exact revisions, verify evidence, resolve conflicts and report blockers. Only the release owner authorizes production launch.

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

1. **Part 1 — Infrastructure:** inspect the owner-approved Cloudflare account/resources and establish the actual hosting, storage, deployment, network and DNS/TLS interfaces. Do not assume a resource exists or enable a paid service without approval.
2. **Part 3 — Music library:** define the catalogue and rotation, then populate the actual media root only with independently rights-cleared assets; record inventory, hashes and full-decode results.
3. **Part 5 — Malayalam newsroom:** verify source permissions and claim evidence, prepare original Malayalam scripts, obtain editorial and independent audio review, and register approved ten-minute bulletin assets.
4. **Part 6 — Scheduling:** validate the :00/:30 news and :00/:15/:30/:45 intro clock, news priority, missed-slot coalescing and song-safe transition rules.
5. **Part 4 — Broadcast engine:** integrate the approved catalogue, newsroom decisions and scheduler into one continuous decoder/encoder/publisher process; test recovery and actual audio handoff.
6. **Part 7 — Security:** review all workstreams for filesystem, state, API, secrets, logging, network, backup and release-gate risks; close high-severity findings without weakening controls.
7. **Part 2 — Website:** connect the single listener player only to verified public stream/status endpoints; preserve the approved design and complete real-browser/device acceptance.
8. **Part 8 — Integration/release:** run the complete combined CI and target-host rehearsal, independent listener decode, sustained soak, reboot/recovery and independent backup/restore; bind evidence to exact revisions.
9. The release owner reviews the full evidence bundle, rights/editorial approvals, operational coverage and risks, then records a human GO/NO-GO decision.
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

Part owners should maintain a private JSON status snapshot matching schema version 2 consumed by `ops/project_coordination.py`. Each part must list its exact approved upstream dependencies: Part 1 has none; Part 2 depends on Parts 1 and 4; Part 3 depends on Parts 1 and 5; Part 4 depends on Parts 1, 3, 5 and 6; Part 5 depends on Part 1; Part 6 depends on Parts 3 and 5; Part 7 depends on Parts 1–6; Part 8 depends on Parts 1–7. It requires exactly eight unique part reports, timezone-aware timestamps, explicit status, blockers, the approved cross-part dependency map, PR head SHAs/CI state, acceptance state and evidence references.

Example shape (illustrative metadata only; not actual project status):

```json
{
  "schema_version": 2,
  "generated_at": "2026-12-23T12:00:00+05:30",
  "project": {
    "name": "RF983 RADIO",
    "timezone": "Asia/Kolkata",
    "launch_target": "2026-12-26-night"
  },
  "parts": [
    {
      "part_id": "part-1",
      "title": "Cloudflare & Infrastructure",
      "owner": "ChatGPT",
      "status": "in_progress",
      "updated_at": "2026-12-23T11:55:00+05:30",
      "summary": "Cloudflare and infrastructure interfaces under inspection; production resources not yet confirmed.",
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

The actual snapshot must contain all eight parts. The current owner-assigned dependency map is: Part 1 has no prerequisites; Part 2 depends on Parts 1 and 4; Part 3 depends on Parts 1 and 5; Part 4 depends on Parts 1, 3, 5 and 6; Part 5 depends on Part 1; Part 6 depends on Parts 3 and 5; Part 7 depends on Parts 1–6; and Part 8 depends on Parts 1–7. This map is acyclic and describes integration prerequisites, not a requirement to delay parallel development. Keep the snapshot private because evidence references may identify internal operational artifacts.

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
