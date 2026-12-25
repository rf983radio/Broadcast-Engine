# RF983 RADIO host bootstrap

This is the controlled first-install helper for a Debian/Ubuntu server at
`/opt/rf983/Broadcast-Engine`. It uses the host's own APT repositories and
installs only local OS packages: Python 3, FFmpeg, Icecast 2 and Nginx.

## Before running

1. Provision or identify a Linux server that RF983 owns or directly administers.
2. Install the Broadcast Engine checkout at `/opt/rf983/Broadcast-Engine`.
3. Review the repository and the systemd units in `ops/`.
4. Confirm that the host's APT sources are the intended operating-system
   repositories. The script does not add repositories or external accounts.
5. Confirm storage, power, network and public-address costs separately. This
   helper does not make a server or internet connectivity free.

## Preview

From the repository root:

```sh
sudo python3 ops/host_bootstrap.py --plan
```

The plan prints the commands without executing them.

## Install packages and prepare host

```sh
sudo python3 ops/host_bootstrap.py --all
```

The package phase installs Nginx locally as the self-hosted website and listener reverse proxy; it does not configure TLS or expose the site. During APT package installation, the helper creates a temporary executable `/usr/sbin/policy-rc.d` guard when no administrator policy already exists. The guard contains a valid shell script that exits 101 to deny package-maintainer service start requests and is removed after APT exits, including on failure. A pre-existing administrator policy is left untouched. This prevents bootstrap from intentionally starting Icecast/Nginx before manual configuration.

Or run the phases separately:

```sh
sudo python3 ops/host_bootstrap.py --install-packages
sudo python3 ops/host_bootstrap.py --prepare-host
```

The helper creates the dedicated `rf983` system account if missing, prepares
persistent state/media/backup/log directories (including a dedicated media-backup directory), copies the example environment
to `/etc/rf983/rf983.env` only if it does not already exist, installs the
existing twelve systemd unit/timer files and runs `systemctl daemon-reload`.

## Mandatory manual configuration

Edit `/etc/rf983/rf983.env` and replace the operator-token placeholder,
configure the local Icecast source URL, set the real default playlist ID,
and set RF983_NETWORK_INTERFACE to the actual outbound Linux interface.
Generate secrets locally on the server. Never commit the populated file.

The bootstrap installs the file as `root:rf983` with mode `0640`: root owns
the file and only the dedicated service group can read it. Preserve those
permissions after editing:

```sh
sudo chown root:rf983 /etc/rf983/rf983.env
sudo chmod 0640 /etc/rf983/rf983.env
```

Do not use `0600 root:root` with the documented `sudo -u rf983` preflight
commands: the service account must be able to read the environment when
running those checks. Do not make the file world-readable or writable.

Install and configure Icecast's local configuration using the distro's
Icecast documentation and a host-reviewed configuration. Set its source
password to match `RF983_ICECAST_SOURCE_URL`; keep admin/source passwords
private. The bootstrap deliberately does not overwrite
`/etc/icecast2/icecast.xml`, guess package-specific defaults, configure TLS,
or expose ports.

## Explicit activation gate

The self-hosted preflight also checks free capacity independently on the
persistent data, media, state-backup and media-backup destinations. The
default minimum is 1 GiB free on each destination. Set
`RF983_MIN_FREE_BYTES` in the protected environment file to a larger
positive byte count when the media library or backup policy needs more
headroom. The check is conservative and does not estimate future media
growth; operators must still monitor disk use and test backup/restore.

The helper does **not** enable or start any RF983 service. After manual
configuration, verify the environment file permissions and run:

```sh
sudo -u rf983 sh -c 'set -a; . /etc/rf983/rf983.env; set +a; python3 /opt/rf983/Broadcast-Engine/ops/self_hosted_preflight.py'
sudo -u rf983 sh -c 'set -a; . /etc/rf983/rf983.env; set +a; python3 /opt/rf983/Broadcast-Engine/ops/deployment_preflight.py'
```

Only proceed after the checks pass and the operator API/streaming security
boundaries have been reviewed. Enable services individually in a maintenance
window; do not expose the loopback control API.

## Safety and idempotency

- Existing `/etc/rf983/rf983.env` is never overwritten.
- Existing `rf983` service account is retained.
- The systemd unit files are refreshed from the checked-out repository.
- A failed command stops the process immediately.
- No firewall rules, router settings, DNS records, Icecast config, TLS
  certificates, credentials, or service enablement are changed.
- This tool does not certify public reachability, decoded audio, listener
  capacity, recovery or 24/7 uptime.
