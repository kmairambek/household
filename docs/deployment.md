# Install Household

You need a computer that stays on, with [Docker](https://docs.docker.com/engine/install/) and its Compose
plugin, Git and Python 3.9 or later. Images are published for Intel and ARM, so nothing is built.

| Setup | Memory | What it has |
| --- | --- | --- |
| Full | 8 GB | Everything: voice messages and a virus check of every file |
| Small | 2 GB | **No voice messages. Nobody checks uploaded files for viruses**, and the app says so beside each one |

An assistant is separate. A local model needs its own memory, on this computer or another one.

## First installation

1. Get the release and write its settings:

   ```sh
   git clone --branch v1.0.0 https://github.com/kmairambek/household.git
   cd household
   python3 scripts/configure.py --host family.example.com      # add --small for the small setup
   ```

   This writes a private `.env` with new secrets and never replaces an existing one. Keep a copy of it in a
   safe place outside this folder; a backup cannot be used fully without it.

2. Start it:

   ```sh
   docker compose up -d
   ```

3. Open the address. Nobody has an account yet, so the page asks for a **setup code**. The server wrote it
   into its log:

   ```sh
   docker compose logs api
   ```

4. Choose your language, timezone and currency, and create your account. You are the owner of the first
   household and you run this installation. From now on nobody can sign up without an invitation.

5. Open **More → This installation**. It shows whether backups, files, the assistant, voice messages and
   Telegram work, and names the command that helps when something does not. Voice messages and the virus
   check need a few minutes after the first start to download what they use.

### The address

| Command | Who can open it |
| --- | --- |
| `--host family.example.com` | Everybody with the address. Point the name at your server and allow TCP 80 and 443. The certificate comes by itself |
| `--host home.internal` | People in your own network, if its DNS knows the name. Names ending in `.internal`, `.local` or `.home.arpa` get a certificate of your own server, which each device has to trust once |
| no `--host` | Only this computer, at `https://localhost:8448`. The browser warns about the certificate |

Phones record voice messages and install the app only over HTTPS with a trusted certificate. Keep the API,
database, metrics, antivirus and speech services inside the private Compose network.

### Next steps

- **Assistant.** Install [Ollama](https://ollama.com), run `ollama pull qwen3:4b`, and choose the model under
  **Connections**. On Linux, let Ollama listen on an address the Docker network can reach and keep it closed
  to everyone else. A cloud model needs `AI_ALLOW_CLOUD=true` and the consent of the household's owner.
- **Telegram.** Follow [its guide](telegram.md).
- **Backups.** They run daily on the same computer. Set up an encrypted copy elsewhere and try a restore with
  [the runbook](runbook.md) before you rely on the app.
- **Another person who runs the server**: `docker compose exec api python manage.py operator USERNAME`, and
  `--remove` to take it back. It shows them **This installation**, not the data of any family.

Without a browser, `docker compose exec api python manage.py bootstrap_household --username owner --name
"Your name" --household "Our household"` creates the owner instead. Never run `seed_demo` or `scripts/local.py`
on a server.

### Build the images yourself

Set `HOUSEHOLD_IMAGE_PREFIX=ai-household` and `HOUSEHOLD_VERSION=local` in `.env`, then run
`docker compose up -d --build`. A fork publishes its own images when you push a tag that starts with `v`.

## Optional services

`COMPOSE_PROFILES` in `.env` names the optional services that `docker compose up -d` starts: `production`
(daily backups), `voice` and `attachments` (antivirus).

For audio, add `voice` and set `SPEECH_BASE_URL=http://speech:8091` and `SPEECH_MODEL=base`. The first speech start
downloads the selected model. Cached models work offline. `SPEECH_LANGUAGE_HINT=auto`
automatically detects language; `locale` forces the resolved language, `off` omits the hint.
Allowed models: `tiny`, `base`, `small`, and their `.en` variants. Recording on phones requires
HTTPS; audio upload remains available where microphone access is unavailable.

For photos, videos and files, set `ATTACHMENTS_ENABLED=true`. The virus check needs the profile `attachments`.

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
