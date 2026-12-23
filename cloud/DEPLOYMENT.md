# RF983 CLOUD deployment checklist

## Before deployment
- [ ] RF983-controlled Linux host and admin access confirmed.
- [ ] Host remains online independently of the Windows development PC.
- [ ] CPU, RAM, disk, filesystem, network and egress capacity measured.
- [ ] Persistent data and separate backup destinations identified.
- [ ] Docker Engine and Compose versions pinned/reviewed.
- [ ] Unique database secrets generated on host; env file access restricted.
- [ ] RF983-controlled DNS and TLS endpoint configured.
- [ ] Nginx reverse proxy uses HTTPS, trusted proxy headers and upload/time limits.
- [ ] Nextcloud trusted domains, overwrite settings, cron background jobs and Redis locking configured.
- [ ] Database and Redis remain private; only reviewed HTTPS routes are public.
- [ ] Admin account created securely, MFA and recovery enabled.
- [ ] User/group policy, quotas, sharing and retention configured.
- [ ] Consistent backup includes database, config, apps/themes and data directory.
- [ ] Restore rehearsed in an isolated environment; database integrity and file hashes verified.
- [ ] Security updates, logs, disk alerts and backup freshness monitoring enabled.

## Start / inspect
```sh
docker compose --env-file cloud/.env -f cloud/compose.yaml config --quiet
docker compose --env-file cloud/.env -f cloud/compose.yaml up -d
docker compose --env-file cloud/.env -f cloud/compose.yaml ps
docker compose --env-file cloud/.env -f cloud/compose.yaml logs --tail=100 nextcloud
```

Use the same protected env file for each command. Never include credentials in command arguments or logs. Do not use `down -v` except for intentional data destruction.

## Boot-time service supervision

The repository includes `cloud/systemd/rf983-cloud-compose.service` to validate the Compose configuration and start the Nextcloud/MariaDB/Redis stack after Docker is available at host boot. It uses the protected `cloud/.env` file, runs the Docker CLI as root because access to the Docker daemon socket is root-equivalent, and does not add the RF983 application account to the Docker group.

After the RF983-controlled Linux host, repository checkout and protected environment file are ready, an administrator may install and enable the unit explicitly:

```sh
sudo install -o root -g root -m 0644 cloud/systemd/rf983-cloud-compose.service /etc/systemd/system/rf983-cloud-compose.service
sudo systemctl daemon-reload
sudo systemctl enable --now rf983-cloud-compose.service
sudo systemctl status rf983-cloud-compose.service
docker compose --env-file cloud/.env -f cloud/compose.yaml ps
```

The unit's stop action uses `docker compose stop`; it does not remove containers, volumes or data. Container restart policies remain responsible for restarting individual containers after Docker daemon restarts. This unit has not been installed or activated on a production host by this repository change.

## Restore principle
A valid restore requires a consistent database snapshot and matching Nextcloud data/config version. Enter maintenance mode, stop writes, snapshot database and files, restore to a clean test environment, run database integrity checks and compare hashes. Never test restore over the only production copy.

## Acceptance evidence
Record non-secret host resource totals, Compose validation, container health, TLS/reverse-proxy checks, upload/download, user isolation/sharing, quota enforcement, audit records, backup age, restore result, SHA-256 verification and measured load. Every item requires actual-host evidence.
