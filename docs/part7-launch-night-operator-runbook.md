# RF983 Radio — Part 7 launch-night operator runbook
**Acceptance target:** 26 December 2026 night | **Public launch target:** 27 December 2026 | **Timezone:** Asia/Kolkata

This is an operational gate, not a claim of production readiness. Green CI proves only that covered automated tests passed. It does not prove the production host, encoder, stream, or real bulletin works.

## 1. Non-negotiable rules
1. Every broadcast claim must trace to current, approved Part 5 evidence. Never invent or embellish facts.
2. Never bypass Part 5 rights, source, editorial, audio, expiry, or approval gates.
3. A passing package is only a preflight result; a human editor and audio reviewer must approve the complete script and final audio.
4. If a bulletin fails any check, do not schedule it. Continue approved music/fallback service.
5. ON AIR requires the independent listener/decoded-audio watchdog to confirm fresh audio. A running process or HTTP 200 is insufficient.
6. Keep credentials, private contacts, personal data, and unredacted logs out of Git and public status messages.

## 2. Roles and separation of duties
Record real names/IDs in the private operations log, not this repository.

| Role | Responsibility |
|---|---|
| News editor | Selects stories, writes original Malayalam script, checks attribution |
| Fact checker | Verifies every claim, name, place, number and date |
| Audio reviewer | Listens to the complete final render and checks pronunciation, edits, levels and timing |
| Independent high-risk reviewer | Reviews high-risk claims; distinct from editor, fact checker and audio reviewer |
| Release operator | Runs validation, confirms Part 5 approval and schedules exact news ID |
| Station operator | Confirms host, encoder, listener decode, monitoring and rollback |

## 3. Bulletin release sequence

### A. Source and story intake
- Use only sources already registered and approved in Part 5.
- Capture exact source URL, registered domain, publication and retrieval timestamps, and evidence digest through the existing Part 5 workflow.
- Check for corrections, withdrawals and newer updates.
- Confirm rights/reuse basis, source-review status and story expiry.
- Reject unattributed claims, unverifiable social posts and stale material. Do not add a weak story to fill airtime.

### B. Script and claim review
- Write an original Malayalam script using the Part 7 template.
- Give each factual claim a stable ID and map it to included Part 5 story IDs.
- Record named fact checker and timezone-aware verification time.
- Check every person, organisation, place, number, date, quote and causal statement.
- Resolve conflicting values against primary evidence; never guess or silently choose.
- Apply freshness conservatively: emergency 30m, urgent 2h, standard 24h, background 7d; recheck at playout time.
- High-risk claims require an independent reviewer. If unavailable, remove the claim or hold the bulletin.

### C. Audio production and review
- Render through the approved station workflow. Final audio must be 600 seconds (validator tolerance ±2s) and inside the configured media root.
- Run local FFprobe and inspect the full output for a valid audio stream, codec and duration.
- Listen to the entire final file. Check pronunciation, names, numbers, pacing, silence, clipping, edits, attribution and closing.
- Any edit after review requires the affected review to be repeated and final hashes regenerated.

### D. Part 7 validation
Prepare the JSON package according to docs/part7-bulletin-assembly-release-gates.md, then run:

    python ops/validate_newsroom_bulletin.py --database PATH_TO_PART5_DATABASE --media-root PATH_TO_CONFIGURED_MEDIA_ROOT --package PATH_TO_BULLETIN_JSON

A non-zero exit or ok=false means STOP. Do not schedule. Preserve validation output in the private release record. Re-run if source, story, script, audio, schedule or approval changes. The validator does not create facts, approve stories, synthesize speech or schedule playback.

### E. Part 5 approval and Part 4 scheduling
- Complete the existing Part 5 governance and approval workflow for the final audio.
- Use the exact Part 5 news_id returned by that workflow; never guess or substitute an ID.
- Register through the existing internal POST /api/v2/news route with that exact news_id, final audio and a 600-second slot beginning at :00 or :30 IST.
- Confirm no duplicate enabled bulletin occupies the half-hour slot.
- Verify the schedule references the same approved Part 5 record. Never schedule draft, expired, withdrawn, rights-blocked or unreviewed material.

## 4. 26 December acceptance checklist
Mark an item only after collecting evidence. Blank or unknown means NOT PASSED.

### Code and configuration
- [ ] Part 7 changes are merged into intended release branch.
- [ ] CI is green on the exact release commit.
- [ ] Production API base URL and stream URL are configured.
- [ ] CORS is restricted to intended website origins.
- [ ] No secrets are embedded in website assets, repository files or logs.
- [ ] Database and media paths have appropriate service-account permissions.
- [ ] Host clock and schedule agree on Asia/Kolkata.
- [ ] Backup created and restore test completed.

### News and editorial
- [ ] Every source is registered, reviewed and within review period.
- [ ] Every story has valid reuse basis and current Part 5 approval.
- [ ] Every claim has source mapping and named, timestamped verification.
- [ ] Editor has completed entity/name/place/number/date attestation.
- [ ] Corrections, withdrawals and conflicting values have been checked.
- [ ] High-risk claims have independent review or are excluded.
- [ ] Original Malayalam script is human-reviewed.
- [ ] Final audio passes FFprobe and full human listening review.
- [ ] Part 7 package validator returns ok=true.
- [ ] Part 4 schedule uses exact Part 5 news_id and a valid slot.

### Live stream and website
- [ ] Encoder connects to intended Icecast mount.
- [ ] Independent listener receives and decodes audio.
- [ ] Listener watchdog confirms fresh decoded audio; ON AIR is not inferred from process status.
- [ ] Reconnect and bounded retry behaviour exercised.
- [ ] Music continues if news is absent, expired, suppressed or invalid.
- [ ] Due news waits for active song to finish and does not interrupt another bulletin.
- [ ] Browser playback works after user gesture on supported desktop and mobile browsers.
- [ ] No autoplay assumption is required.
- [ ] PWA static shell works offline; audio/live API are online-only.
- [ ] Public schedule/news endpoints expose no private records.
- [ ] Monitoring, alert destination and named on-call operator are confirmed.

### Final decision
- [ ] GO — every mandatory item is evidenced and signed off.
- [ ] NO-GO — any mandatory item is unknown, failed or ownerless.

Release operator: ____________________
Station operator: ____________________
Editor: ____________________
Acceptance timestamp (IST): ____________________
Release commit SHA: ____________________

## 5. Failure handling and rollback

| Failure | Immediate action | Recovery condition |
|---|---|---|
| Source evidence or Part 5 approval fails | Hold; do not schedule | Evidence and approval corrected and re-reviewed |
| Part 7 validation fails | Hold; preserve error output | New package passes validation |
| FFprobe/listening review fails | Replace or re-render; repeat review | Final exact file passes both checks |
| Wrong news ID or duplicate slot | Do not enable schedule | Exact approved ID and unique slot confirmed |
| News expires or is withdrawn | Suppress/withdraw through Part 5 | Fresh evidence and new approval |
| Stream watchdog fails | Show unverified/offline; use approved fallback | Independent listener confirms decoded audio |
| Website/API integration fails | Disable public ON AIR state; restore known-good config | URLs/CORS corrected and browser tests pass |
| Host/encoder unstable | Stop affected release path; return to known-good service config | Operator verifies stable service and logs |

Preserve audit evidence. Record incident time, affected asset/slot, action and reviewer. Never hot-edit a live bulletin without repeating applicable gates.

## 6. Launch-night cadence
- Before acceptance: freeze code, identify release commit, run full CI and backup/restore check.
- Acceptance window: collect real host and listener evidence; mocks are not production evidence.
- Before first bulletin: validate final package, confirm Part 5 approval and exact Part 4 ID binding, and complete full audio review.
- During launch: monitor encoder, independent listener, watchdog freshness, API health and logs; keep approved music fallback ready.
- After launch: review first bulletin and stream logs, record incidents. One successful slot does not prove 24/7 reliability.

## 7. Known limits
This runbook does not configure external news feeds, source collectors, TTS, production host, Icecast mount, public URLs, alert delivery or off-host backup storage. These require explicit configuration and testing by their owners. No source, bulletin, approval, live stream or production test is implied by this document.
