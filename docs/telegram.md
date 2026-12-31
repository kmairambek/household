# Connect your Telegram bot

One bot serves this installation and all its households. The Mini App uses the same React
app and trusted executor as the web UI. Bot text and confirmed transcripts use the same AI
provider, current membership permissions, idempotency checks and undo ledger.

## 1. Create the bot and Mini App

1. Open the verified **@BotFather** account in Telegram and send `/newbot`. Choose a display
   name and a unique username ending in `bot`. Keep its token private; never put it in source
   code, a screenshot, a frontend environment variable or a chat message to another person.
2. Create a direct-link Mini App with `/newapp`, selecting your bot. Set its Web App URL to
   `https://YOUR_HOST/tg`, and choose a short name such as `household`. Record that short name
   as `TELEGRAM_APP_NAME`. BotFather's app icon/description fields can be completed there.
   A configured main Mini App can also open from the bot profile.
3. Keep **group privacy mode enabled** (`/setprivacy`). The bot does not need to receive every
   family conversation or be a group administrator. Give it permission to send messages in
   the family group; `/bind` is its explicit opt-in for that group.
4. Configure the menu button with `/setmenubutton` and the same `/tg` URL, or let the setup
   command below set it. The setup command also installs English/Russian command descriptions.

Telegram's [Mini Apps documentation](https://core.telegram.org/bots/webapps) describes SDK
launch data and direct links. The [Bot API](https://core.telegram.org/bots/api) documents
webhook secrets, commands and private-chat `web_app` buttons. Group messages use ordinary
Mini App links because native `web_app` buttons are limited to private bot chats.

## 2. Configure the installation

Follow [deployment.md](deployment.md) for your real HTTPS hostname first. Edit the private
`.env` on that server:

```dotenv
DJANGO_DEBUG=false
SITE_ADDRESS=YOUR_HOST
DJANGO_ALLOWED_HOSTS=YOUR_HOST,localhost,127.0.0.1
CSRF_TRUSTED_ORIGINS=https://YOUR_HOST
WEBAUTHN_RP_ID=YOUR_HOST
WEBAUTHN_ORIGINS=https://YOUR_HOST
TELEGRAM_MODE=webhook
TELEGRAM_BOT_TOKEN=YOUR_BOTFATHER_TOKEN
TELEGRAM_BOT_USERNAME=YOUR_BOT_USERNAME_WITHOUT_AT
TELEGRAM_APP_NAME=household
TELEGRAM_WEBHOOK_SECRET=KEEP_THE_RANDOM_VALUE_GENERATED_BY_CONFIGURE
TELEGRAM_INITDATA_MAX_AGE=600
TELEGRAM_FRAME_ANCESTORS=https://web.telegram.org https://webk.telegram.org https://webz.telegram.org
```

`scripts/configure.py` generates the secret on fresh installs. The existing local installation
has also been given a generated secret without changing its passwords. Copy secrets privately
when migrating that installation; don't paste token values into command arguments or Git.
Only API/worker receive the bot token; the web image does not.

Start the services and register the webhook:

```sh
docker compose --profile production up --build -d
docker compose exec api python manage.py check --deploy --fail-level WARNING
docker compose exec api python manage.py telegram_setup
docker compose exec api python manage.py telegram_setup --check
```

Add `--profile voice` and `--profile attachments` to Compose when those features are enabled.
Set `SPEECH_BASE_URL=http://speech:8091` for bot voice transcription. Registering a webhook
contacts Telegram and configures the bot; it is a setup action the owner runs after creation.
The command checks that the token matches the configured username and group privacy is on.
It installs the default, English and Russian command menus. Pending updates are preserved;
use `telegram_setup --drop-pending` only when deliberately discarding an old/test queue.
`--check` reads status without changing the bot and redacts Telegram's raw error messages.
Do not run two deployments polling the same token. Keep production registration closed and
invite family members from Household settings.

## 3. Connect the owner and invite the family

1. Sign in on the web. In **Account → Telegram**, enter the current password and choose
   **Connect Telegram**. Open its one-use link and press Start in the bot. A link expires
   after ten minutes. Confirm the connected status in Account.
2. Press **Open Household** or the bot menu button. The Mini App shows the same household
   and records. Its session appears in Account's device list and can be revoked there.
3. Create an invitation in Household settings with the intended role. Send the Telegram
   invitation link to that person. They can link an existing web account or join with a new
   Telegram account. Invitation acceptance is validated on the server and is single-use.
4. An invited member can join without a password. The app keeps a **Set a password** prompt
   visible for web access. Sensitive operations use a fresh confirmation in their linked bot
   chat. Creating a brand-new household requires a password so its owner retains web access.
5. Each person must **Start the bot in a private chat** before receiving personal reminders or
   recovery codes. Opening a Mini App alone does not guarantee that a bot may send DMs.
6. In **Connections → Telegram**, generate a bind code. Add the bot to the family group, then
   send `/bind CODE` there from the linked owner's Telegram account. Adjust digest time, quiet
   hours and optional activity posts in Connections. A group can have only one live binding.

Group digests are visible to the group, including viewers. They name only household-visible
records whose type/title may be shared. Private/adults-only items are counted without names;
activity posts contain counts/version metadata, not AI summaries or record values. The owner
is responsible for choosing the intended family group and its participants.

## 4. Commands and voice

| Command or input | Result |
| --- | --- |
| `/start` | Welcome and Open Household; establishes the bot DM |
| `/households` | Choose a household through its Mini App link |
| `/help` | English/Russian help |
| `/mute`, `/unmute` | Personal reminder delivery preference |
| `/bind CODE` in a group | Bind using a code issued to that household's linked owner |
| `/unbind` in a bound group | Remove the binding; owner only |
| Text in the bot DM | Assistant turn for the active household, then a summary and Open link |
| Voice/audio in the bot DM | Transcription preview with **Run / Cancel**; never executes on receipt |

Voice files are limited to 8 MB and use the configured isolated speech service. Run consumes
a one-use confirmation bound to the sender and household. Cancel or expiration discards the
pending command. The Mini App continues to support microphone capture/upload; if the WebView
blocks recording, send the voice message to the bot instead. Group free text/voice is ignored.

Photos and videos show inside the Mini App. Downloads and PDF files open in the phone's browser,
because Telegram cannot save files itself. Files sent to the bot chat are not saved yet.

A reminder that repeats has a **Done** button. It writes the date into the entry, exactly like the button
in the app, and answers with the date of the next reminder. It works only for the person who got the message,
and only while they may change the entry.

Reminders with a chosen time of day, such as every 8 hours or daily at 21:00, arrive at that time, also
during quiet hours. All others wait until quiet hours end.

Personal reminders use the recipient's current permissions and language. A bound group gets
one digest per household-local day, by default at 08:00. Default quiet hours are 22:00–08:00.
Delivery rechecks permissions and current linkage before dispatch, retries transient failures
with backoff, honors Telegram rate limits, and cancels on unlink/removal/blocking.

## 5. Password recovery

On the web login screen choose Telegram recovery and enter the username. The endpoint gives
the same acknowledgement for unknown accounts. If a linked bot DM exists, it receives an
8-digit code valid for ten minutes and at most three attempts. Enter the code and a new
password; previous device sessions are revoked and the bot confirms the change.

Keep at least one working sign-in/recovery method. Disconnecting a password-less account is
refused until a password is set. Telegram linking and security confirmations require proof
of control; knowing a Telegram username or account username never grants access.

## 6. Local testing and launch checks

The normal local app remains at `http://localhost:8088` with Telegram off. The automated e2e
suite signs synthetic `initData` using an isolated fixture token and tests the actual `/tg`
entry, bearer API requests, linking and navigation. There is no test-authentication bypass in
production code. The backend suite uses a fake Bot API transport; it does not contact a real bot.

After creating a **separate test bot**, put its token/username in a local `.env`. Remove any
existing webhook with a one-shot container configured for polling before starting the worker:

```sh
docker compose run --rm --no-deps -e TELEGRAM_MODE=polling api \
  python manage.py telegram_setup --delete
python3 scripts/local.py up --telegram-polling --skip-pull
docker compose exec api python manage.py telegram_setup
docker compose exec api python manage.py telegram_setup --check
```

Polling feeds the same durable inbox as webhooks. Local HTTP supports bot command testing;
Mini App buttons require public HTTPS, so they are omitted for loopback/local HTTP sites.
Use your deployed HTTPS site for a real Telegram Mini App test. Keep real/test bot tokens
separate when production is running.

Before inviting real users, complete these owner checks:

- `telegram_setup --check` reports the intended bot and webhook; no pending error persists.
- Open `/tg` in Telegram desktop, Telegram web and a physical phone. Try dark/light mode,
  keyboard, Back/Save/Send, audio upload and a record deep link.
- Join with a new invitation, create/edit/archive a QA row and undo it. Revoke the Mini App
  device from a web session and verify it loses access. The same signed launch stays revoked;
  close and reopen Telegram for a new launch. Reordering the launch URL fields cannot bypass
  revocation. Unlinking the account revokes all Telegram sessions.
- Send text and a voice message. Confirm voice changes data only after **Run**.
- Receive a personal reminder and one family digest. Include a private QA record and verify
  its name never appears in the group. Check mute, quiet hours and group unbinding.
- Recover a QA password, export its account ZIP, and test deletion/restoration in a disposable
  household. Run the backup restore drill from [the runbook](runbook.md).

These live Telegram/phone/hostname checks happen after BotFather and DNS configuration.
Automated tests do not cover them.
