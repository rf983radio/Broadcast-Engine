# RF983 RADIO — Part 3 operational deployment kit

These files prepare the existing Python control API for a Linux host. They do
not deploy the audio pipeline: the current API health response explicitly says
`audio_pipeline=not_connected`, and no public audio stream is implemented by
this repository baseline.

## Included

- `rf983-control.service`: systemd unit with restart-on-failure and basic
  systemd sandboxing. It binds to localhost by default.
- `rf983.env.example`: environment template. The real token belongs only in
  `/etc/rf983/rf983.env`, never in Git.
- `control_api_check.py`: checks the JSON control API health contract. Add
  `--require-audio` to fail unless the API reports a connected audio pipeline.
- `stream_healthcheck.py`: checks that an actual stream URL returns bytes.
- `backup_state.py`: timestamped, permission-restricted JSON state backups
  with retention.

## Host setup (after a Linux VM has been approved)

The commands below assume a Debian/Ubuntu-like host and that the repository has
been placed at `/opt/rf983/Broadcast-Engine`. Review paths and package versions
for the chosen OS before running them.

1. Create a dedicated service account and directories:

```sh
sudo useradd --system --home /var/lib/rf983 --shell /usr/sbin/nologin rf983
sudo install -d -o root -g rf983 -m 0750 /etc/rf983
sudo install -d -o rf983 -g rf983 -m 0750 /var/lib/rf983
sudo install -d -o root -g root -m 0755 /opt/rf983
```

2. Install the checked-out repository at the documented path and grant the
   service account read access to application files. The service account must
   own only the mutable data directory.

3. Create the private environment file:

```sh
sudo install -o root -g rf983 -m 0640 ops/rf983.env.example /etc/rf983/rf983.env
sudoedit /etc/rf983/rf983.env
```

Generate a strong token locally, for example with
`python3 -c 'import secrets; print(secrets.token_urlsafe(48))'`, and place it
in the environment file. Do not paste it into chat, issues, logs, or Git.

4. Install and start the unit:

```sh
sudo install -o root -g root -m 0644 ops/rf983-control.service /etc/systemd/system/rf983-control.service
sudo systemctl daemon-reload
sudo systemctl enable --now rf983-control.service
sudo systemctl status rf983-control.service
```

5. Check the local API:

```sh
python3 ops/control_api_check.py
```

The current API reports `audio_pipeline=not_connected`. Therefore the default
check may pass while the actual radio is not on air. Do not use
`--require-audio` until Part 1/2 has implemented and verified that health
contract.

## Backups

Run as a user with read access to the state file and write access to the backup
directory:

```sh
sudo install -d -o rf983 -g rf983 -m 0700 /var/backups/rf983
sudo -u rf983 python3 ops/backup_state.py --source /var/lib/rf983/state.json --destination /var/backups/rf983 --keep 14
```

The script creates a timestamped copy with mode 0600 and keeps the newest
requested number of backups. This is not an off-host backup. Copy backups to a
separately secured destination only after a free, reliable storage option has
been confirmed. Test restoration before relying on backups.

## Security notes

- Keep the control API on localhost. Do not change `RF983_HOST` to
  `0.0.0.0` as a shortcut.
- A TLS reverse proxy, firewall policy, authentication review, request rate
  limiting, and operator access design are still required before remote access.
- The current bearer-token API is a prototype control plane, not a complete
  operator identity system.
- Restrict access to the environment file and backup directory.
- Review the systemd unit against the selected OS; sandboxing can reveal
  missing writable paths during testing.

## Verification still required

- Run the unit tests on the target Python versions.
- Install the systemd unit on a disposable VM and test boot/restart behaviour.
- Test backup and restore with representative state.
- Verify actual stream bytes and decode/playback continuity after the audio
  pipeline is integrated.
- Run sustained and concurrent-listener tests and record evidence.

No deployment or 24/7 reliability claim should be made based only on these
configuration files or a passing control API check.
