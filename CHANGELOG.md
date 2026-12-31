# Changelog

## 1.0.0 – 2026-12-31

The first version for any family and any purpose. Everything below is new since 0.3.0.

**Install in ten minutes.** One command writes the settings, one starts the app from published images for Intel
and ARM. The first person opens the page, enters the setup code from the server's log and chooses language,
timezone and currency. A small setup without voice messages and antivirus needs 2 GB of memory. See
docs/deployment.md.

**This installation.** Whoever runs the server sees under More whether backups, storage, models, voice messages,
Telegram and reminders work, and what to do when they do not. After an upgrade with exactly one household, its
owners see it. For anybody else: `manage.py operator USERNAME`.

**A stable contract.** `household.v1` is version 1.0: later versions only add to it. The old words
`current_month`, `date_field`, `group_by_day` and `daily_totals` are gone. The upgrade rewrites saved pages, queries
and history; a program of your own has to send the new words. See docs/contract.md.

**The first backup** of a new installation starts as soon as the app has its tables, instead of failing once.

**Years of entries.** Totals, groups, search and filters now cover everything you saved, not the first 2,000
entries, and a household can hold 100,000. Lists, tables, cards and galleries have **Show more**.

**Large files.** Export a whole collection as CSV, however long. Import up to 5,000 rows at once; one
**Undo** takes the whole file back. The first line of a file holds the names of the fields as you see them.
If something of yours reads these files, note that it held internal keys before.

**Fixed:** two people signing up at the same moment could see an error.

**One sentence, one finished space.** "Track our vaccines and remind us a week before the next dose" becomes
a collection, its page and its reminder in one change and one step to undo. A new space can now use every
kind of field and every kind of block, including charts, a calendar and a gallery.

**The assistant asks when it has to.** If a message does not say what it is about, you get one question. Your
next message answers it, in the app or in Telegram, for ten minutes.

**A model for each job.** A small local model can settle what a message asks for while a larger one plans.
Set `AI_SMALL_MODEL`.

**Templates you can give away.** Save collections, pages and reminders as one file, and add such a file from
another family. Entries, people and files are never in it. You see every word of a file before you save or
add it, it cannot reach what you already have, and adding it is one step to undo. See docs/templates.md.

**Use a template twice**, for example a second budget for a trip, with a name of its own. A template that was
undone can be added again.

**Two new templates**: films to watch, and home movies.

**Charts by month or year** label their bars 2026-03 or 2026 instead of the first day.

**Reminders that repeat.** A reminder can come back every few hours, days, weeks, months or years, at a
chosen time and until a chosen date. **Done**, in the app and in Telegram, writes the date into the entry and
moves the next reminder on; it can be undone. If the server was off, one reminder arrives instead of many. A
diary can remind when nothing new was written. The assistant can set all of this up from a sentence.

**Photos, videos and files.** A collection can have a field for photos, videos, sound recordings, PDF or
text files, up to 500 MB each. iPhone photos work. Large files go in parts and continue after a lost
connection. Pictures open inside the app, videos play before they are fully loaded, and a page can show
everything as a gallery. Pictures shown in the app contain no location; the original keeps it.

**Room for files.** The default is 20 GB per household, set in `.env`. Owners can see how much removed files
take and delete those for good.

**Backups of large libraries.** Unchanged files are linked instead of copied, and people can keep working
during a backup. Older backups stay valid.

**Closing an entry** leads back to the page it was opened from.

**Before upgrading:** the antivirus image changed to the official one for Intel and ARM. New settings:
`FILE_MAX_MB`, `FILE_QUOTA_GB`, `FILE_SCANNER`, `BACKUP_EXCLUDE_FILES`. The routes under
`/api/records/<key>/attachments` that upload and download were replaced by `/api/files`. A custom proxy needs
the two changes named in docs/deployment.md. Voice recordings over 1 MB failed before; they work now.

**Fields that fit real life.** A field can hold a person, an entry from another collection, several tags
or a web address, and a number can have a lowest and highest value. Lists, forms, filters, charts, search,
CSV and the assistant all understand them. The title of an entry somebody may not read is never shown.

**Search looks everywhere you can see**, not only at titles, and says which field matched.

**Garage and Meals** link their entries with fields. Spaces made from the older templates keep working.

**Fixes.** Wide tables no longer stretch the page on a phone. Too many sign-in attempts now say to wait
instead of blaming the connection.

**Connect Claude or ChatGPT.** Outside assistants can read a household and change it through `/mcp`, after
the owner allows it and each person agrees on a page in the app. They propose first, and every change can be
undone. Desktop programs can use `scripts/mcp_bridge.py`. See docs/integrations.md.

**Safer dependencies.** Pillow 13, which opens uploaded pictures, Django 5.2.20 and seven other packages
with published vulnerabilities were updated, along with the frontend packages.

**You decide where your messages go.** Each person can choose no assistant, only this server, the
household's cloud model, or their own ChatGPT plan. The app shows the exact text before a cloud request
leaves and keeps a private list of what was sent for 30 days. Names of people and of the household are no
longer part of it. **After upgrading, cloud requests wait for approval** until a person turns the preview
off, and cloud requests from Telegram are refused while it is on.

New settings: `MCP_ALLOWED_ORIGINS`. Migration 0016 adds the tables. A custom proxy must also send `/mcp`
and `/.well-known/` to the API.

**Several people at once.** A save is refused only when someone changed the same item since you opened
it, and the message says which one. You can undo your own change even after others have worked on
something else. Open forms remember the version they started from, so they no longer overwrite a newer
entry without warning. A change that would stop someone's page or reminder from working is refused.

**My view.** Everyone, including people who may only look, can hide, move and filter the blocks of a
page for themselves. The shared page does not change, and new shared blocks still appear.

**Hidden parts stay.** Saving a shared page or collection keeps the blocks and fields its editor cannot
see. Before this, saving such a page deleted them.

The contract gains `ui.arrange_page`. For integrations, `409 version_conflict` now concerns the items in
your change, not the whole household. New codes: `version_unknown`, `would_break`, `undo_entries`,
`undo_field`, `unseen_limit`, `unknown_block` and `filter_limit`. Back up before upgrading: migration
0015 adds a version to every item.

**Create and change anything.** Collections, fields, pages and reminders can be made and changed on
screen with the assistant off. Rename and reorder fields, add choices, make a field optional or stop
asking for it; saved values stay. Remove a collection, page or reminder and bring it back from Removed
items, along with archived entries. Choose who sees an entry, and give each page an icon. The assistant
can start a new collection with a page and a form from a plain request, and says who can see it.

The contract gains `config.archive`, `config.restore`, `hidden` on fields, `icon` on pages and
`visibility` on `records.update`. The `non_additive_schema` error is replaced by specific codes for
collections. A removed collection's key can no longer be reused; bring the collection back instead.

Dashboard grammar and page editor: periods, grouping, comparisons, charts and swipe strips, all
editable with the assistant off. `main` now includes this work.

Preparation for v1. `tests/v1` states what a family needs for six purposes and runs it against the
kernel. New contract words must serve two purposes, and the core may not name a subject, language or
server. The hard-coded garage example gave way to the template gallery, and
`POST /api/examples/garage` is gone; use `POST /api/templates/apply`. Assistant suggestions name the
household's own collections. Words for intents, bot commands and messages moved to the locale files.
New installations default to UTC and USD. Checks now run on every push to `main`.

## 0.3.0 — 2026-09-07

Telegram Mini App and bot with revocable bearer devices, account linking, invitation
joins, password recovery, group binding, and confirmed voice commands. Durable inboxes
and delivery queues provide personal reminders, private-safe daily group digests,
quiet hours, retries and optional activity posts.

Nine localized templates, yearly reminders and agendas, nine colour palettes, and
personal light/dark/auto preferences. Account export/anonymization and household
deletion/restoration complete the lifecycle. Earlier template batches can be undone
after later batches have been reverted.

JSON request logs, optional sanitized Sentry, private metrics, worker health and
elapsed-time scheduling; versioned images, controlled migrations, scheduled snapshot
backups, pinned upgrade checkpoints and scripted restore drills. CI now includes
browser acceptance and a gated release-image workflow. BotFather, deployment and
operations guides document the owner setup and live acceptance checks.

## 0.2.0 — 2026-09-06

English and Russian UI and voice CRUD; persistent mobile assistant; passkeys;
private scanned attachments; CSV transfer and search; reminders; offline reading;
account, authorization, and worker hardening.

## 0.1.0 — 2026-09-05

Django-Bolt and React household runtime with a typed atomic executor, PostgreSQL
tenant isolation, authorized AI changes, undo, shared households, and local setup.
