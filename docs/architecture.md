# Architecture and implementation decisions

The current design was derived from the user's latest Codex discussion and the [Household Kernel Architecture artifact, v0.1](https://claude.ai/code/artifact/0576f532-2631-4f39-8cb6-445118c62a26). The latest discussion superseded the earlier proposal/approval flow: routine internal changes execute automatically.

## Trust and execution

```text
React web / Telegram Mini App / Python HTTP SDK / external agent
             | session + CSRF, or scoped bearer capability
         Django-Bolt API
             | server-resolved member
         Household executor
             | bounded, validated operations
             | household row lock + version check of each changed item
             | resource changes + history in one transaction
          PostgreSQL

Assistant endpoint -> configured model -> typed plan -> same executor
Reminder worker -> current permissions -> in-app entries + Telegram delivery outbox
Telegram webhook / polling -> encrypted inbox -> worker -> same assistant executor
Bot voice -> encrypted transcript -> explicit Run -> same assistant executor
ChangeSet -> transactional outbox -> bounded worker -> signed webhook recipient
Voice capture/upload -> authenticated audio endpoint -> isolated local speech service
                     -> editable transcript -> ordinary assistant request
```

The model response is data, never a Python module, SQL statement, HTML document, or script. No interpreter or general expression engine is exposed. The backend implementation itself is trusted code and contains the provider adapter in the same process. This is a modular monolith, not a claim of process-level isolation between application and provider code. No model output is executed.

## Several people at once

Saves are applied one at a time under the household lock. `expected_version` is the household version
the caller last read. A save is refused with `version_conflict` only when an item it changes has a
newer version than that, and the message names the item. Items the caller may not see are never named.

People can also change two halves of one thing, such as a saved query and the page that shows it. After
every change to a collection or query, the executor checks what is built on it and refuses the change
with `would_break` if something that worked would stop working.

Undo compares each item with the snapshot from that change. It is refused when someone changed one of
those items later, or when it would hide entries or fields saved since.

A shared page or collection can hold parts its editor may not see. Saving it keeps those parts in place.

Python keeps the contract library, policy checks, Django transactions, worker, and provider code in one language. React renders a finite component catalog. Atomicity comes from PostgreSQL, not language choice. Rust would add a second build and FFI boundary without evidence that validation is the bottleneck; consider it only after profiling the pure contract layer.

The assistant narrows structured output to the requested task. A new space is a typed `SpaceDraft`, compiled by trusted code into one change: a collection with any kind of field, a page with any kind of block, and its reminders. Reminders and page layouts have drafts of their own. When a request does not say what it is about, the turn ends with one question: a `HeldDraft` keeps the unfinished request for ten minutes, only for that person and the same AI service, and the next message continues it. `AI_SMALL_MODEL` may settle what a message asks for; it always runs on the local service, and the chosen model takes over if it fails. Read questions cannot submit mutations. Updates first read permitted records, then use their actual keys and typed fields. The executor still validates every resulting operation and commits the complete batch atomically. Provider requests use a 150-second planning budget checked between stages, HTTP inactivity timeouts of at most 75 seconds, and elapsed-time checks while reading responses; the planning budget is not a preemptive wall-clock deadline.

## Where a request to a model may go

`agent.provider_info(actor)` decides once per turn: the person's own choice inside what the owner and the
operator allow, or the household's connection. An impossible choice disables the assistant for that person.
`cloud.ask` is the only way out of the server. It stores the exact body, stops the turn when the person has
not approved it, and sends that body unchanged. The app then repeats the turn with the same key; answers that
already arrived are reused, so approving the second request of a turn does not send the first one again.

An outside assistant is not a model the app calls. It calls `/mcp`, which turns its tools into `kernel.execute`
and `query_rows` with the same permissions as a cloud model: nothing sealed, and no names.

## Stored primitives

- `Household`: isolation boundary, current version, timezone, locale, currency, cloud consent, outside-assistant consent and model selection.
- `CloudRequest`, `ProviderAccount`, `HeldDraft`, `ConnectionCode`: one person's sent requests, own provider sign-in, prepared changes and one-time connection codes.
- `Member`: one user's role in one household, active flag and unique membership. A user may join multiple households; a session selects one.
- `HouseholdInvite`, `DeviceSession`, `APIToken`: expiring single-use invitations, revocable device sessions, scoped external capabilities. Secret tokens are hashed; device metadata never returns a login cookie.
- `Resource`: an indexed `(household, kind, key)` document with owner, JSONB body, archive flag, and `version`, the household version that last changed it. Kinds: type, record, relation, edge, page, query, workflow, theme, attachment, view. A `view` is one person's arrangement of a page; only its owner can read it.
- `FileObject`: where the bytes of one saved file are, with its size, kind, scan result and small pictures. The bytes live in a private volume under random names.
- `FileUpload`: a file being sent in parts by one person. It is removed after 24 hours unless a saved change uses it.
- `ChangeSet`: immutable-through-API receipts with before/after snapshots, actor, role at commit, source, request digest, idempotency key, and sequential household version. Old-role summaries are redacted after role changes.
- `Notification`: internal recipient, workflow, source record and occurrence (a date, or a date and time); no copied private record text. A repeating reminder keeps no state here: the date is in the entry, and **Done** changes it through the kernel.
- `AgentTurn`: request digest, state, role-bound reply and result receipt; no saved original prompts. Current-role summaries support recent context on local models.
- `Webhook`, `WebhookDelivery`: owner-controlled approved destinations, transactionally queued metadata events, durable retries and leases.

All tenant resource/history/inbox/turn/webhook/outbox tables use forced PostgreSQL RLS. The runtime role lacks `BYPASSRLS`, superuser privileges, and schema ownership. Each scoped transaction sets a transaction-local household ID. Missing scope denies tenant data. Identity tables are managed by trusted authentication code.

## Versioned SDK operations

| Namespace | Implemented operations |
| --- | --- |
| schema | `put_type`, `put_relation` |
| records | `create`, `update`, `archive`, `restore`, `link`, `unlink` |
| query | `save`, read-only query execution |
| ui | `put_page`, `set_theme`, `arrange_page` for the caller's own view of a page |
| workflow | `put` for date, relative, weekly, yearly and repeating (`every`) reminders |
| config | `archive` and `restore` for a collection, page, query, relation or reminder |
| files | `attach`, `archive` and `restore` for a file beside an entry; a file inside a field changes with the entry |
| system | describe, history, undo; redo by undoing an undo |

Field kinds: text, number, money, date, timezone-aware datetime, boolean, choice, tags, link, member, record, file. Money is a bounded decimal string with at most two fractional digits; aggregation uses `Decimal`. Household currency controls display; changing it does not convert stored amounts.

A `member` value is `member_<id>` and must name an active member when it is set. A `record` value is the key of an entry in the collection named by `type_key`. Rows carry the title of each linked entry in `titles`. A target the viewer may not read, or that was removed, is left out of `data` and named in `unseen`; filters never match it, so it cannot be guessed, and grouping counts it under `__unseen__`. A record field is never shown more widely than its target: it becomes adults-only or sealed with it, and a shared collection cannot point to a private one. `tags` hold 1 to 20 unique words, and an entry counts once under each. A `link` is an `https` address without a sign-in. `min` and `max` bound a number and cannot be narrowed past a saved value. The rules live in `household/references.py`.

A `file` value is a list of up to 20 file keys, and `accept` narrows it to `image`, `video`, `audio`, `pdf` or `text`. Rows carry the name, kind and size of each file in `files`. The only filter is whether the field is empty. A file cannot name an entry, sort or group.

### How a file travels

1. The browser asks for an upload with a name, a size and an idempotency key, then sends 5 MB parts. The server answers with the number of bytes it holds, so a phone that lost its connection continues from there. The same key finds the same upload again.
2. On finish the server reads the content, not the name, to decide what the file is. It runs the antivirus, turns photos the right way up and makes WebP copies of 480 and 2,048 pixels without camera or location data.
3. The file belongs to an entry only when a normal change names it. That change is in the history and can be undone.
4. `/api/files/<key>/thumb`, `/view` and `/download` check the viewer on every request. Videos answer range requests in pieces of up to 4 MB, so they play before they are complete. A Telegram session has no cookie, so its pages carry a signed ticket for one file that lasts 12 hours and still checks the member.

Removed files keep their bytes so undo works, and they count towards the quota. An owner can delete them for good. That is the one action outside the history.

A collection can change after use as long as every saved value stays valid. Labels, field order and new optional fields are free. Choices can be added, and removed when no entry uses them, counting archived entries. A required field can become optional, and `hidden` stops asking for a field without losing its values. A field's kind, its audience and the collection's audience stay fixed. The rules live in `household/configuration.py`.

`config.archive` refuses while something live still uses the item and names it, except for another person's private page, which it only counts. `config.restore` checks the item as if it were new. `GET /api/archive` lists what the person may bring back, with the parts each item needs first. Record archival is soft deletion, and only the person who added a record may change who sees it. Relations remain readable and writable for older integrations; new collections use a `record` field instead, and models are no longer offered relations. Relations use explicit endpoints and can only connect records in the same household with the expected types. Both endpoint permissions are checked.

Pages use `table`, `list`, `cards`, `gallery`, `form`, `metric`, `agenda`, `chart` and plain `text`. Page replacement is an atomic `ui.put_page`; `home` configures the homepage. Grammar 1.1 adds relative periods, grouped count/sum/avg/min/max, previous-period comparisons, SVG chart marks and swipe rails. Legacy `daily_totals` and `current_month` queries normalise at read time without rewriting stored rows. Every binding retains viewer field/record authorisation. A query is turned into typed SQL by `household/query_sql.py`: every value is a parameter, and the first step keeps only the entries this person may see. Totals and groups cover all of them. A read returns at most 200 entries, and `offset` asks for the next ones; it belongs to the read and is never saved with a block. `tests/test_query_readers.py` compares the SQL with a plain Python reader on random entries, queries and people, on both databases. Both the visual page editor and compact model PageDraft compiler use the same kernel operations. See [dashboard grammar and model planning](assistant-planning.md).

ChangeSets allow up to 200 operations and 200 KB; one request from an assistant holds at most 40. Entries read from a file are the exception: up to 5,000 of them are one change. A household holds at most 100,000 saved items, counting removed ones. [Measurements](deployment.md#how-much-fits) are behind that number; it is not a promise for any size.

## Deliberate differences from the artifact

| Artifact direction | First implementation |
| --- | --- |
| Separate gateway, agent, kernel, objects, worker | One backend image, API process, worker process, PostgreSQL, Caddy frontend; private file volume and isolated antivirus service |
| TypeScript or Rust kernel | Python contracts and executor; no FFI |
| A2UI / AG-UI / CopilotKit | Own versioned component format and React renderer; no claim of protocol compatibility |
| WebSocket patches | Non-overlapping polling for application state, plus authenticated SSE for assistant progress |
| LangGraph checkpointed conversational agent | Durable bounded turn records and commit recovery, no global transcript or shared household chat memory |
| Flexible formulas and graph query joins | Explicit scalar predicates, count/sum, typed edges; no arbitrary expressions |
| Full snapshot restore | Same-actor undo that compares each item with its snapshot; later work on other items does not block it |
| Broad workflows | Date, relative, weekly, yearly and repeating reminders; Telegram and signed metadata delivery; no recursive agent triggers |
| Files, voice, web push | Local voice transcription, and photos, videos and files as fields. No model reads files; web push deferred |

The first usable unit is a household-created data type plus records plus a live page plus a reminder. The shipped templates exercise this path without a model. The model adapter uses the same operations for arbitrary supported domains.

See primary references for [Django transaction semantics](https://docs.djangoproject.com/en/5.2/topics/db/transactions/), [PostgreSQL row security](https://www.postgresql.org/docs/17/ddl-rowsecurity.html), and [Bolt middleware integration](https://bolt.farhana.li/topics/middleware/).

## Telegram, templates and operations

Telegram is one more surface and channel. The
Mini App at `/tg` uses the same renderer with a small typed SDK adapter, an in-memory/session
storage bearer, native navigation/actions and safe-area/theme integration. It does not enroll
in the offline cache. The web surface keeps Strict cookies and CSRF; Telegram uses revocable
`DeviceSession` rows with cookie-independent active-household state.

`TelegramAccount`, hashed `TelegramLinkToken`, encrypted `TelegramUpdate`/identity messages,
and rate budgets are trusted identity tables. `TelegramChat` and `NotificationDelivery` are
tenant tables with forced RLS. Inbound webhooks only authenticate and enqueue; polling feeds
the same inbox. Workers claim leases, run bounded handlers, and reauthorize deliveries against
current identity/membership/resource policy. Daily digests and quiet hours use household time.

Templates are JSON files in one format, `household.template.v1`, whether they ship with the app or come
from another family; see [templates.md](templates.md). `template_build` fills in one language, gives every
part a key nothing uses, and refuses a mention of anything outside the file. A selected set is one change
under one household lock, so it is also one step to undo. Yearly reminders
and date/datetime agendas are additive household.v1 features. Personal light/dark/auto mode
resolves separately from the household's palette/accent and density.

Operations share the existing monolith: sanitized JSON request logs, optional Sentry, private
Prometheus metrics, a durable worker heartbeat, versioned images, and a scheduled backup
container. Backups coordinate a PostgreSQL snapshot and private object archive; a scratch
restore verifies all table counts and object hashes. See the
[runbook](runbook.md).
