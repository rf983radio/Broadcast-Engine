# RF983 Station ID audio asset

The approved RF983 station introduction is stored here:

- File: `rf983-intro.mp3`
- Path: `media/station-id/rf983-intro.mp3`
- Format: MP3
- Current asset is committed to the Broadcast-Engine `main` branch.

This directory is an asset location only. The file is **not automatically inserted into the live broadcast** and uploading it does not start or alter the radio stream. Scheduling and insertion into the single continuous broadcast require a separate, tested playout feature and explicit operator configuration.

The same approved introduction is also published as the visitor-controlled website preview at `media/rf983-intro.mp3` in the RF983-Radio repository. Keep the two files identical when replacing the master.

Before any replacement, retain the original master and confirm RF983 has the rights required for the intended broadcast and website preview.

## Adding or replacing the asset

1. Start a new feature branch from the latest `main` branch.
2. Add or replace `media/station-id/rf983-intro.mp3` on that feature branch.
3. Open a pull request targeting the Broadcast-Engine `main` branch.
4. Confirm the asset and relevant checks before merging.
5. If the website preview is also replaced, submit the matching asset change separately to the RF983-Radio repository and keep both files identical.

Do not overwrite either production asset directly on `main`.
