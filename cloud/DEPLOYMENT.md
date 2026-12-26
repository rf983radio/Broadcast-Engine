# RF983 CLOUD deployment checklist

## Before deployment
- [ ] RF983-controlled Linux host and admin access confirmed.
- [ ] Host remains online independently of the Windows development PC.
- [ ] CPU, RAM, disk, filesystem, network and egress capacity measured.
- [ ] Persistent data and separate backup destinations identified.
- [ ] Docker Engine and Compose versions pinned/reviewed.
- [ ] Every Compose image is pinned to a reviewed immutable `tag@sha256:<64-hex>` digest; web and cron use the exact same Nextcloud image reference.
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
python3 cloud/ops/compose_image_pin_audit.py --env-file cloud/.env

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


## Immutable container image policy

The Compose file intentionally has no mutable image defaults. Set `MARIADB_IMAGE`, `REDIS_IMAGE` and `NEXTCLOUD_IMAGE` in the private `cloud/.env` to reviewed references in the form `repository:tag@sha256:<64 lowercase hex characters>`. Obtain the digest from the upstream registry's multi-platform manifest (for example, inspect the exact tag with `docker buildx imagetools inspect`), review the publisher and release notes, and record the chosen references in the private deployment change record. Do not paste credentials or registry tokens into command arguments or CI. The same `NEXTCLOUD_IMAGE` variable is used for both web and cron so they cannot drift to different application versions.

Before any `up -d`, run `python3 cloud/ops/preflight.py`. This now invokes the image-pin audit after Compose config validation. You can also run `python3 cloud/ops/compose_image_pin_audit.py --env-file cloud/.env` directly for a focused report. It asks Docker Compose to resolve the exact configured images, rejects missing or mutable tag-only references, and prints a non-secret JSON report. This is a configuration gate, not proof that the image publisher is trustworthy or that the image has been vulnerability-scanned. Pull and test the exact digests in a staging environment before production activation.

## Read-only Cloudflare account inventory

Before planning any RF983-controlled edge deployment, inspect the connected account without changing it. Run this snippet in **Bash** (the silent `read -s` option is Bash-specific):

```bash
export RF983_CLOUDFLARE_ACCOUNT_ID="<32-character-account-id>"
read -rsp "Cloudflare read-only API token: " CLOUDFLARE_API_TOKEN
printf '\n'
export CLOUDFLARE_API_TOKEN
python3 cloud/ops/cloudflare_preflight.py
unset CLOUDFLARE_API_TOKEN
```

The token should use the narrow read-only Cloudflare permission groups `Account Settings Read`, `Workers Scripts Read`, `Workers R2 Storage Metadata Read`, `Pages Metadata Read` and `Zone Zone Read`. The command also verifies that account-level two-factor enforcement is enabled. By default it reports resource counts and missing/disabled/security components. Once RF983's exact resource names have been approved, set any of these optional environment variables to make the preflight require those exact resources rather than accepting an unrelated resource of the same class: `RF983_CLOUDFLARE_WORKER`, `RF983_CLOUDFLARE_R2_BUCKET`, `RF983_CLOUDFLARE_PAGES_PROJECT`, and `RF983_CLOUDFLARE_ZONE`. Equivalent CLI flags are `--expected-worker`, `--expected-r2-bucket`, `--expected-pages-project`, and `--expected-zone`. Names are exact matches except DNS zones, which are compared case-insensitively with a trailing dot ignored. Optional requirements are deliberately not guessed or hard-coded before the RF983 resource names exist. The report includes the expected name and match result without exposing tokens. It never creates, updates, deletes, enables or deploys Cloudflare resources. It uses each Cloudflare endpoint's documented pagination model (unpaginated Workers scripts, cursor-paginated R2, Pages at 10 results per page, and Zones at 50). It fails closed on malformed pagination, repeated R2 cursors, page counts above its 100-page safety limit, missing account-security data, or API errors. It refuses HTTP redirects so the bearer token is never forwarded to a redirected destination. Exit status is 0 only when account-level two-factor enforcement is enabled and all four resource classes are present, 1 when a resource is absent, R2 is disabled, or two-factor enforcement is not enabled, and 2 for invalid configuration or API failures.

This inventory is not a production readiness certificate: it does not prove a 24/7 broadcast host exists, validate a public stream, configure DNS/TLS, or authorize paid services. Keep the token in the process environment only; never commit it to `.env`, source control, CI logs or issue comments.
