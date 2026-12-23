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

## Restore principle
A valid restore requires a consistent database snapshot and matching Nextcloud data/config version. Enter maintenance mode, stop writes, snapshot database and files, restore to a clean test environment, run database integrity checks and compare hashes. Never test restore over the only production copy.

## Acceptance evidence
Record non-secret host resource totals, Compose validation, container health, TLS/reverse-proxy checks, upload/download, user isolation/sharing, quota enforcement, audit records, backup age, restore result, SHA-256 verification and measured load. Every item requires actual-host evidence.


## Immutable container image policy

The Compose file intentionally has no mutable image defaults. Set `MARIADB_IMAGE`, `REDIS_IMAGE` and `NEXTCLOUD_IMAGE` in the private `cloud/.env` to reviewed references in the form `repository:tag@sha256:<64 lowercase hex characters>`. Obtain the digest from the upstream registry's multi-platform manifest (for example, inspect the exact tag with `docker buildx imagetools inspect`), review the publisher and release notes, and record the chosen references in the private deployment change record. Do not paste credentials or registry tokens into command arguments or CI. The same `NEXTCLOUD_IMAGE` variable is used for both web and cron so they cannot drift to different application versions.

Before any `up -d`, run `python3 cloud/ops/preflight.py`. This now invokes the image-pin audit after Compose config validation. You can also run `python3 cloud/ops/compose_image_pin_audit.py --env-file cloud/.env` directly for a focused report. It asks Docker Compose to resolve the exact configured images, rejects missing or mutable tag-only references, and prints a non-secret JSON report. This is a configuration gate, not proof that the image publisher is trustworthy or that the image has been vulnerability-scanned. Pull and test the exact digests in a staging environment before production activation.
