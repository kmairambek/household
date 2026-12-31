# Household operations runbook

**More → This installation** in the app shows how the services and the last backup are doing. Commands run
from the repository root with its private `.env`. Keep the release tag, image
versions and `.env` in a separate encrypted operator backup. Never post logs or dumps publicly.

## Daily backups and a restore drill

`docker compose --profile production up -d backup` runs a snapshot backup immediately and
every 24 hours. Each backup directory contains `database.dump`, `objects/` with the files, and
`manifest.json` with snapshot table counts and file hashes. People can keep working and uploading
meanwhile. Backup files are mode 0600 inside a mode 0700 volume.

A file that did not change since the last backup is linked, not copied. Twenty backups of a 20 GB
photo library take about 20 GB, not 400. Linked copies are read again about once a month to notice
a failing disk. With 250 MB of video, the first backup took 2 seconds and the next one 1 second;
the first encrypted off-host copy took 6 and the next one 2.

`BACKUP_EXCLUDE_FILES=video` leaves videos out, for example because they are also on a home server.
The manifest lists what was left out and what an owner deleted while the backup ran. **A restore
does not bring those files back**: entries still list them by name, but they cannot be opened.

Backups made before version 1.0 contain `objects.tar.gz` instead. They stay valid, count for
retention, and `restore_check.py` accepts both.

Retention keeps 14 daily recovery points and 8 weekly recovery points. These may overlap.
Only validated complete timestamp directories participate in retention and off-host copy; failed partial backups are
removed. Backup files and directory entries are fsynced before old snapshots are pruned, and health markers are replaced atomically. Account/household deletion does not erase historical backup snapshots before their
retention expires. Choose off-host storage appropriate to your family's data.

An explicit `--once --pin` checkpoint adds a durable `KEEP` marker before retention runs.
Pinned checkpoints are retained in addition to the normal daily/weekly selection, including
when a newer backup is taken on the same day. Scheduled backups never pin automatically.
Pins remain until explicitly removed and therefore use disk space beyond normal retention.

Create a backup now, list completed backups, and verify one:

```sh
docker compose --profile production run --rm --no-deps backup python3 /app/backup.py --once
docker compose --profile production run --rm --no-deps backup ls /backups
# Replace BACKUP_DIRECTORY with the timestamp directory returned above.
docker compose --profile production run --rm --no-deps backup \
  python3 /app/restore_check.py /backups/BACKUP_DIRECTORY
```

The drill creates a random `household_restore_<uuid>` scratch DB, runs `pg_restore`, verifies
all table counts and attachment checksums, and deletes only its scratch DB/files. It never
replaces the live database. A pass is reported as JSON with `status: passed`. Run the drill
monthly and before upgrades. A failed command emits a generic failure to avoid leaking secrets;
inspect service connectivity, disk space and backup checksums before retrying.

Optional encrypted off-host backups use restic. Initialize the destination repository once
using the provider's supported credentials, then set `BACKUP_RESTIC_REPOSITORY` and
`BACKUP_RESTIC_PASSWORD` in `.env`; restart backup. Both must be set. Restic snapshots use
14 daily/8 weekly retention. A failed off-host copy does not update backup health. Keep the
restic password separately; losing it makes those snapshots unrecoverable. The bundled path
supports local/network repositories configured with these settings; extra cloud credentials
must be explicitly passed only to the backup service when required by your provider.
Every off-host copy includes all retained local checkpoints, including pinned ones, so later
restic snapshots continue to contain those recovery points.

## Restore after a host/database loss

1. Preserve the damaged volume for investigation. Stop `api`, `worker`, `web` and `backup`.
2. Provision a **separate recovery Compose project/host** at the matching release with a fresh
   PostgreSQL volume and the runtime role created by `deploy/init-db.sh`. Restore the protected
   `.env` or deliberately rotate secrets using the section below. Do not run migrations yet.
3. Copy the selected backup to the recovery host and pass `restore_check.py` there first.
4. Restore `database.dump` with the administrative role using `pg_restore --exit-on-error
   --no-owner --no-acl --dbname=household`. The target application DB must be empty. This is
   an intentional replacement operation; never point it at the running source installation.
5. Copy the contents of `objects/` into the recovery project's **file_objects** volume, owned by
   UID 10001 with directory 0700 and files 0600. Copy, do not move: the files are shared with other
   backups. For an older backup, extract `objects.tar.gz` there; the drill has rejected unsafe members.
   Restore only UUID object files; do not place them in the web image or public directory.
6. Apply the selected release's migrations via `docker compose run --rm migrate`; check role
   grants, forced RLS, login, a private attachment download, history and an undo in a QA household.
7. Bring up the recovery stack, verify health/metrics, then switch DNS. Re-register the Telegram
   webhook, check pending deliveries and run a reminder smoke. Revoke old device sessions when
   restoring an older snapshot could revive a session revoked after that snapshot.

Do not restore `.env` or certificate material from an untrusted source. Caddy can issue fresh
certificates when DNS/80/443 are correct; its volume contains private keys if you back it up.

## Upgrade and rollback

For a family server, the short way is enough: take a pinned backup with the commands below, check out the new
tag, set `HOUSEHOLD_VERSION` in `.env` to it, and run `docker compose up -d`. Migrations run by themselves.
From 0.3.0, also set `HOUSEHOLD_IMAGE_PREFIX=ghcr.io/kmairambek/household` and
`COMPOSE_PROFILES=production,voice,attachments` (only the services you use). The careful way:

1. Note the current tag/image version. Set `HOUSEHOLD_AUTO_MIGRATE=false`.
2. Stop the worker/API for a schema upgrade. Take a fresh **pinned** backup and pass the
   restore drill with the commands below. Record its timestamp as the rollback checkpoint.
3. Check out the new tag; build images (`docker compose build`) or pull the versioned GHCR
   images. Run `docker compose run --rm -e HOUSEHOLD_AUTO_MIGRATE=true migrate` explicitly.
4. Run `docker compose --profile production up -d --no-build`, plus enabled optional profiles.
   Check migration exit, `check --deploy`, API/worker/backup health, login, a QA change/undo,
   and Telegram setup/check. Keep automatic migration disabled for controlled later upgrades.
5. On failure, stop writers. A code rollback is safe only if the old code supports the new
   schema. Otherwise restore the pre-upgrade snapshot into a recovery project and validate
   it before switching over. Image rollback alone does not undo database migrations.

Before changing the release, create and verify the checkpoint:

```sh
docker compose stop worker api
docker compose --profile production run --rm --no-deps backup \
  python3 /app/backup.py --once --pin
# Replace PRE_UPGRADE_BACKUP with the timestamp in backup_complete's backup field.
docker compose --profile production run --rm --no-deps backup \
  python3 /app/restore_check.py /backups/PRE_UPGRADE_BACKUP
```

Keep that checkpoint pinned through deployment validation and the chosen rollback window.
A post-upgrade backup can be taken with ordinary `--once`; it will not remove the pinned
pre-upgrade checkpoint. Once the rollback checkpoint is no longer needed, unpin it explicitly:

```sh
docker compose --profile production run --rm --no-deps backup \
  python3 /app/backup.py --unpin PRE_UPGRADE_BACKUP
```

Unpinning takes the backup lock and durably removes only `KEEP`; it does not delete the
snapshot immediately. Subsequent backups may prune it under normal daily/weekly retention.
Off-host copies expire according to the configured restic retention after the local checkpoint
is pruned and stops being included in new copies.

## Secret rotation

- **Django key:** pause writers, back up, generate a new random value (at least 50 characters),
  update `.env` privately and restart API/worker/migrate. Existing Django sessions and signed
  values may become invalid; revoke device sessions deliberately. Reissue outbound webhook
  secrets and reconnect recipients. Pending encrypted Telegram recovery payloads tied to the
  old key must be cancelled and requested again. Do not log either key.
- **DB roles:** use an interactive administrative `psql` session and `\password household_app`
  (and `\password household` for the admin). Update matching `.env` values privately and
  recreate dependent services. The init script does not rerun on an existing volume.
- **Bot token:** rotate in BotFather, update `.env`, recreate API/worker, then run
  `telegram_setup` and `telegram_setup --check`. Old signed launches fail with the old key;
  revoke Telegram device sessions if the old token was exposed.
- **Webhook secret:** generate a fresh URL-safe value, update `.env`, recreate API/worker,
  and run `telegram_setup`. Old webhook requests are rejected. Keep the value out of URLs.
- **Restic password:** use restic key management and update the backup service deliberately;
  changing an environment value alone does not rekey an existing repository.

## Incidents

**Unhealthy worker or no reminders:** check `docker compose ps` and JSON worker logs. Compare
`/api/metrics` worker age/outbox depth, confirm household timezone and recipient membership,
then check Telegram linked/DM/mute state and delivery log. Repair the cause before restarting;
a restart alone is not delivery proof. Inbox/outbox leases recover interrupted work.

**Disk full:** stop incoming writes; inspect `docker system df`, volume usage, and backup
retention. Do not run `docker compose down -v`, delete `postgres`, or prune private object
files. Logs rotate automatically. Remove only verified expendable caches/old images or move
verified backups off-host; retain a tested recovery point before cleanup.

**Certificate failure:** verify DNS A/AAAA records point to this host, port 80/443 reach Caddy,
the configured hostname matches and the system clock is correct. Inspect Caddy's operational
logs. Keep `DJANGO_DEBUG=false`; disabling HTTPS is not a production repair.

**Telegram webhook failure:** run `docker compose exec api python manage.py telegram_setup
--check`. Verify public HTTPS, configured bot identity, secret and `/tg` response headers.
Run `telegram_setup` again after fixing DNS/token/secret. For intentional local polling use
`telegram_setup --delete` before starting the polling worker. Never run competing polling
installations with one bot token.

**Unknown API error:** correlate the response's `X-Request-ID` with the JSON log's `request_id`.
Logs include only safe operational metadata, never records, prompts, transcripts or credentials.
Optional Sentry contains sanitized event categories rather than raw exception messages.
