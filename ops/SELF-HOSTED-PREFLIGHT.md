# RF983 self-hosted host preflight

Run this read-only preflight on the RF983-controlled Linux host as the service
account before enabling playout or running the full launch acceptance sequence:

```sh
sudo -u rf983 -H bash -lc '
  set -a
  . /etc/rf983/rf983.env
  set +a
  python3 /opt/rf983/Broadcast-Engine/ops/self_hosted_preflight.py --json
'
```

The check verifies the supported Python version, FFmpeg/ffprobe/systemd/Icecast
binaries, MP3 encoder availability, loopback-only control bind, operator-token
minimum length, private/local Icecast source target, configured playlist,
read/write access to persistent data/media/backup destinations, and available
filesystem capacity.

Both free bytes and free inodes are checked independently for data, media,
backup and media-backup destinations. This matters because a filesystem can
have free bytes but run out of directory entries, preventing new media files,
logs, temporary files or database sidecars from being created. The default
minimum is 1 GiB free space and 4,096 available inodes on each destination.
Override the inode reserve with a positive integer in
`RF983_MIN_FREE_INODES`; override the byte reserve with
`RF983_MIN_FREE_BYTES`. Set thresholds based on the actual media catalogue,
backup rotation and growth forecast before production use.

The command is read-only: it does not create directories, change ownership,
resize filesystems, install packages, restart services or configure Icecast.
A passing result is a point-in-time local host preflight only. It does not prove
public DNS/TLS reachability, stream decoding, concurrent listener capacity,
rights clearance, backup restoration, continuous uptime or launch approval.
