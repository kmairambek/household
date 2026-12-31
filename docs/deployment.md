# Deploy Household

This recipe starts from a clone and a Linux host with Docker Engine/Compose, persistent disk,
and a public hostname pointed at the host. Allow inbound TCP 80/443; keep the API, database,
metrics, antivirus, and speech services on the private Compose network. Start with 8 GB RAM
when enabling speech and antivirus together; measure actual load before sizing a shared host.

## First installation

1. Check out the release tag and run `python3 scripts/configure.py`. It writes a private
   `.env` and refuses to replace an existing one. Keep that file outside Git and backups
   accessible only to the operator.
2. Edit `.env` (replace `family.example.com` with your real hostname):

   ```dotenv
   HOUSEHOLD_VERSION=0.3.0
   HOUSEHOLD_AUTO_MIGRATE=true
   DJANGO_DEBUG=false
   SITE_ADDRESS=family.example.com
   DJANGO_ALLOWED_HOSTS=family.example.com,localhost,127.0.0.1
   CSRF_TRUSTED_ORIGINS=https://family.example.com
   WEBAUTHN_RP_ID=family.example.com
   WEBAUTHN_ORIGINS=https://family.example.com
   BIND_ADDRESS=0.0.0.0
   HTTP_PORT=80
   HTTPS_PORT=443
   HOUSEHOLD_REGISTRATION=false
   HOUSEHOLD_ALLOW_SIMULATOR=false
   TELEGRAM_MODE=off
   ```

3. Build and start the release, including scheduled backups:

   ```sh
   docker compose --profile production up --build -d
   docker compose ps
   docker compose exec api python manage.py check --deploy --fail-level WARNING
   docker compose exec api python manage.py bootstrap_household \
     --username owner --name "Your name" --household "Our household"
   ```

4. Enter a strong password at the bootstrap prompt, then sign in
   over HTTPS. The owner has a password; public registration stays closed. Do not run
   `seed_demo` or `scripts/local.py` on a public installation.
5. Select an allowed AI provider and model in Connections and run its connection check.
   An external provider needs both the installation allowlist/`AI_ALLOW_CLOUD` and household
   consent. The simulator is for local/CI acceptance only. Ollama on a Linux host is reached
   using the `host.docker.internal` mapping; ensure its bind/firewall settings admit only the
   intended container network.
6. Enable optional services below. Follow [Telegram setup](telegram.md) to create/connect
   the bot. Complete the restore drill in [the runbook](runbook.md) before inviting real users.

The release workflow builds backend, web, speech and backup images for amd64/arm64 after
verification and e2e succeed on a `v*` tag. If the repository is hosted on GitHub and GHCR
publishing is configured, set `HOUSEHOLD_IMAGE_PREFIX=ghcr.io/owner/repository` (lowercase),
then `docker compose --profile production pull` and `up -d --no-build`. A local tag does not
publish images or deploy a server. Source builds remain fully supported.

## Optional services

For audio, set `SPEECH_BASE_URL=http://speech:8091` and `SPEECH_MODEL=base`; start with
`docker compose --profile production --profile voice up --build -d`. The first speech start
downloads the selected model. Cached models work offline. `SPEECH_LANGUAGE_HINT=auto`
automatically detects language; `locale` forces the resolved language, `off` omits the hint.
Allowed models: `tiny`, `base`, `small`, and their `.en` variants. Recording on phones requires
HTTPS; audio upload remains available where microphone access is unavailable.

For photos, videos and files, set `ATTACHMENTS_ENABLED=true` and add `--profile attachments`.

| Setting | Default | Meaning |
| --- | --- | --- |
| `FILE_MAX_MB` | 500 | Largest single file |
| `FILE_QUOTA_GB` | 20 | Room for all files of one household, removed ones included |
| `FILE_SCANNER` | `clamav` | `off` accepts unchecked files and says so beside each one |
| `BACKUP_EXCLUDE_FILES` | empty | Kinds the backup leaves out: `image`, `video`, `audio`, `pdf`, `text` |

ClamAV must report healthy; while it does not answer, uploads are refused. Its official image is pinned
and runs on Intel and ARM. It needs about 1 GB of memory and up to 3 GB while it reloads its signatures.
On an ARM test machine it checked a 95 MB file in 7 seconds and a 300 MB video in 10.

Files live in the private `file_objects` volume, never in public static files. A custom proxy must allow
request bodies of 5 MB on `/api/files/uploads/*/parts` and must not add its own `X-Frame-Options` or
content policy to `/api/files/*`; the app sends stricter ones and needs PDF files to open in a frame.

For optional error tracking, set `SENTRY_DSN` and `SENTRY_ENVIRONMENT`. The integration
uses an allowlist that removes user data, request content, headers, breadcrumbs and exception
messages. No Sentry module is imported when the DSN is empty. JSON operational logs remain
available without external services.

## Services, privileges and health

| Service | Function | Database access |
| --- | --- | --- |
| db | PostgreSQL 17, persistent data | Administrative bootstrap |
| migrate | One-shot release migration and runtime role timeout | Administrative; exits |
| api | HTTP auth, typed executor, AI | `household_app`, forced tenant RLS |
| worker | Reminders, Telegram inbox/outbox, webhooks, retention | `household_app`, scoped transactions |
| web | Static React, HTTPS, proxy | None; no bot/provider secrets |
| backup | Daily snapshot dump + private files, retention, optional restic | Administrative, required to dump all tenants |
| speech | Isolated transcription | None |
| clamav | Internal attachment scanning | None |

The API, worker, speech and backup use read-only root filesystems and dropped capabilities.
The API and worker run as UID 10001. Worker AI credentials are needed for bot assistant turns;
the same household provider policy applies there. Every service has resource limits and
rotated logs (5 × 10 MB). API and worker receive 30 seconds to stop. Database statements made
by `household_app` have a 15-second default timeout; kernel writes retain their shorter timeout.

`GET /api/health` checks DB connectivity. The worker heartbeat fails health when stale for
210 seconds. A completed polling, inbox or delivery unit records progress; there is no timer
that can conceal a stuck operation. The threshold allows the bounded 20-second Telegram
download plus 155-second speech request. Backups become unhealthy after 25 hours without a successful backup/off-host copy.
A service healthcheck is distinct from model quality and successful Telegram delivery.

Caddy blocks public `/api/metrics`. Scrape `http://api:8000/api/metrics` from the approved
private network (send `X-Forwarded-Proto: https` in production). Configure
`METRICS_ALLOWED_CIDRS` for actual raw peer addresses. Keep network subnet and
`TRUSTED_PROXY_CIDRS` aligned; Caddy overwrites forwarded client IP and request ID.
The default API process keeps request counters in memory; they reset on restart. Worker
aggregate statistics are stored in PostgreSQL.

## Updates and recovery

Use [the runbook](runbook.md) for backup, restore, upgrade, rollback, secret rotation and
incidents. `HOUSEHOLD_AUTO_MIGRATE=false` lets the operator back up before applying schema
changes. Never remove the data volume to rotate credentials or perform an upgrade.

Limits are deliberate: 200 operations per change, 100,000 saved items per household, 5,000 rows per
imported file, five seconds per database statement, bounded assistant turns and attachment quotas.
See [security](security.md) for the boundaries.

### How much fits

Milliseconds on one laptop with PostgreSQL 17, measured by `scripts/benchmark_years.py` below the web
server. Yours will differ; the last column shows how little ten times the entries costs.

| Action | 10,000 entries | 90,000 entries |
| --- | ---: | ---: |
| Open the app | 6 | 17 |
| First page of a collection | 13 | 74 |
| Last page of a collection | 11 | 107 |
| Filter by words | 18 | 132 |
| Search every collection | 44 | 160 |
| Total by month, all time | 40 | 221 |
| Total by linked entry | 58 | 341 |
| Save one entry | 12 | 25 |
| Export everything to CSV | 344 | 2,422 |
| Import 5,000 rows | 627 | 766 |
| Undo that import | 1,764 | 1,816 |

Check your own bot, hostname and phones after
installing; automated tests cannot do that for you.
