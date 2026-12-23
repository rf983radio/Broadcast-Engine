# Playlist rotation rehearsal

## Purpose

`engine/playlist_rehearsal.py` performs a deterministic, read-only rehearsal of
one existing RF983 playlist. It uses the current main-branch track cooldown
policy: exclude the most recently played N distinct track IDs while alternatives
exist, then relax the cooldown if the whole playlist is exhausted.

The rehearsal measures language shares, track and artist repetition, artist
repeat spacing, and how often the track cooldown had to be relaxed. It does not
enforce an artist cooldown; that policy is proposed separately and must not be
assumed active until its code is merged and deployed.

## Run

From the repository root:

```powershell
python engine/playlist_rehearsal.py --database "C:\RF983\state\automation.sqlite3" --playlist-id "<PLAYLIST_ID>" --plays 500 --cooldown-tracks 5 --seed 983 --format markdown
```

Use `--format json` for machine-readable output. Re-run with the same
catalogue and seed to reproduce the simulated sequence; the report includes a
canonical catalogue SHA-256 to identify the exact metadata input.

## Safety and interpretation

- SQLite is opened with `mode=ro`; no schema creation, history writes, or
  catalogue edits occur.
- The tool reads metadata only. It does not open, decode, rename, transcode,
  delete, approve, or broadcast audio.
- An empty or unknown playlist fails closed.
- Supported inventory codes are Malayalam (`ml`), Tamil (`ta`), Hindi
  (`hi`), English (`en`), and Telugu (`te`). Missing inventory is reported.
- Language shares are observations, not quotas. No language percentages have
  been approved, so the tool does not invent targets or mark a distribution
  as compliant.
- Artist repetition is measured, not blocked by the current main-branch
  simulation. The artist-aware cooldown remains a separate unmerged change.
- This simulation does not test Malayalam news at :00/:30 IST, station intro
  timing, media decoding, rights clearance, public endpoints, stream
  continuity, or production capacity. Those require separate evidence.
- A passing rehearsal is not a launch approval and cannot change the
  production release gate.

## Acceptance interpretation

A useful rehearsal should be run against the actual production catalogue
snapshot in a controlled read-only copy, with the intended playlist ID and
planned play duration. Review zero-language inventory, repeated-artist
spacing, and cooldown-relaxation counts before human sign-off. Do not use
synthetic fixtures as evidence of production catalogue readiness.
