# RF983 media-backup recovery drill

The media archive creator already verifies each archive before publishing it.
This drill adds a repeatable restore rehearsal so operators can prove that a
stored media archive can be unpacked and checked without touching the live
library.

Run on an RF983-controlled host:

```sh
python3 ops/media_backup_recovery_drill.py /var/backups/rf983/media/rf983-media-YYYYMMDD.tar --json
```

The command verifies the archive manifest and SHA-256 values, restores it into
a newly created temporary directory, checks the exact restored file inventory,
re-hashes every restored file, checks restrictive POSIX permissions, and
removes the temporary tree automatically.

## Safety boundary

- The command accepts no production restore destination.
- The only restore target is created beneath a private temporary directory.
- It does not overwrite or modify the source archive or live media library.
- It does not upload data or contact any hosted service.
- The JSON report intentionally omits archive paths and file names.

A passing drill proves that this particular archive can be restored in an
isolated local rehearsal. It does not prove that the live host has sufficient
disk capacity, that the media files are playable, or that an off-host disaster
recovery copy exists. Run it periodically against the newest retained archive.
