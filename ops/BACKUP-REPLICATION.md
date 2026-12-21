# RF983 self-hosted off-site backup replication

This utility copies already-created RF983 state ZIP and media TAR archives to a
second Linux machine controlled by the RF983 project. It uses the system
OpenSSH client and rsync; it adds no Python package or hosted storage
dependency.

## Safety model

- Dry-run is the default. No network connection is attempted without
  `--apply`.
- Every recognized local archive is verified first using the existing
  unified disaster-recovery audit. Missing, stale, corrupt or unsafe local
  backup sets block replication.
- SSH uses batch mode, strict host-key checking and a bounded connection
  timeout. Password prompts and automatic host-key acceptance are disabled.
- The destination directory is created with mode 0700. Replicated files are
  written with mode 0600.
- Source archives must remain regular, non-symlink, owner-only files; a pre-transfer digest and file identity are checked again after transfer to detect mutation.
- Rsync uses `--ignore-existing`, so an existing remote recovery point is never overwritten; the existing remote bytes are still checked against the expected SHA-256 digest.
- Each completed transfer is checked against a locally calculated SHA-256 digest using `sha256sum` on the destination.
- Remote archives are append-only. The tool never deletes or prunes remote
  files, and it never changes local archives.
- A failed transfer, changed source archive, or remote checksum mismatch produces a non-zero result. A partial remote file may need operator inspection before retrying.

The second host should use a separately administered account, have a
dedicated backup directory, and be in a genuinely independent power,
network, storage and physical failure domain. Two VMs on the same physical
host or two directories on one host are not off-site disaster recovery.

## Prerequisites on both RF983-controlled Linux machines

Install OpenSSH client and rsync on the sending host. The receiving host must
run an SSH server, rsync, GNU `install`, and `sha256sum`. Configure a
dedicated SSH account with write access only to the backup destination.
Provision its public key on the destination and verify the destination host
key out of band before using the tool. Keep the private key owner-only.

Do not disable host-key checking, use password automation, or put private
keys, passwords or host secrets in the repository.

## Dry-run

From the Broadcast-Engine checkout on the sending host:

```sh
python3 ops/backup_replication.py \
  --host backup@rf983-dr \
  --remote-directory /srv/rf983-backups \
  --json
```

The command first checks local state and media archives. Review the selected
archive count and byte total before applying.

## Apply

```sh
python3 ops/backup_replication.py \
  --host backup@rf983-dr \
  --remote-directory /srv/rf983-backups \
  --identity-file /etc/rf983/backup-replication_ed25519 \
  --apply --json
```

Use `--port` if the destination SSH server uses a non-default port. The
destination must already be present in the sender's trusted SSH known-hosts
database. The optional identity file must be a regular file with owner-only
permissions.

## Operational limits

This is an operator-invoked replication command, not an installed timer or
background daemon. Schedule it only after validating the destination,
credential rotation, monitoring and restore procedure for the actual
infrastructure. Remote retention is intentionally not automated: deletion
policy must be designed and tested separately so a sender-side compromise
cannot silently erase all recovery points.

The report verifies bytes at transfer time. It does not authenticate archive
provenance, prove the remote host's physical independence, perform a restore
drill, measure end-to-end RPO/RTO, or certify recovery of the live radio
service. After replication, periodically perform an isolated restore drill
on the destination host and record the evidence separately.
