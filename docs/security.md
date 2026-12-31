# Security boundary

The kernel enforces actor-bound autonomy. Ordinary reversible changes execute immediately; no routine confirmation step is introduced. The agent has a finite set of operations and cannot create credentials, change roles, widen an existing policy, run SQL/code, send external messages, or move money.

## Protections present

- Web voice uploads require a current household session and CSRF (or a verified Telegram bearer), with authority rechecked after inference. Only the audio endpoint accepts 8 MB; other requests remain capped at 256 KB. Web audio and raw transcripts are not retained. Bot transcripts are temporarily encrypted until Run, Cancel, or expiry. The local speech process has no database/API credentials, accepts bounded audio formats, rejects clips longer than two minutes, and cannot execute household actions. Sending the reviewed transcript starts a normal permission-checked AI turn; its reply follows the existing conversation retention policy.

- Django database-backed sessions; HttpOnly, SameSite=Strict cookies; cookie rotation at login; logout invalidation; password changes invalidate session auth hashes.
- Django CSRF middleware including login/registration protection and origin validation. Unsafe cookie-authenticated requests without the CSRF token fail. No wildcard CORS is configured.
- Production uses Secure cookies, HTTPS redirects, HSTS, explicit allowed hosts, a same-origin proxy, and a strict CSP. Only `/tg` and `/tg/*` admit the official Telegram SDK script and allow-listed Telegram frame ancestors; ordinary pages retain `frame-ancestors none` and frame denial.
- The browser renders escaped text and trusted components. No `dangerouslySetInnerHTML`, stored CSS, remote images, dynamic component imports, or model-supplied event handlers.
- Authentication resolves current membership in the session-selected household. A stale client household header is rejected before writes. Mutation envelopes cannot impersonate a tenant, actor, source or role. Integration bearer tokens remain bound to their original membership even when a browser switches households. Telegram device sessions select a household independently and revalidate membership on every request.
- Per-household transaction locks, version preconditions, replay hashes, uniqueness constraints, full-batch rollback, and guarded undo.
- Runtime PostgreSQL role with forced tenant RLS on resource, ChangeSet, notification, agent-turn, cloud-request, provider-account, prepared-change, webhook and outbox tables. The migration role is separate and never used by the API or worker.
- Type, row, and field visibility. Hidden fields cannot be filtered, ordered, or aggregated; hidden records are removed before aggregate counts. Private field predicates are prohibited entirely.
- Member-specific history metadata; full historical snapshots are never returned. Stored replies and change summaries are bound to the role at creation, and withheld after role changes. Local model turns recheck permissions and provider consent during inference and before final commit.
- A new installation is claimed with a setup code of 60 bits. It is derived from the server's secret, appears only in the server's log, and works only while no account exists. Of two people with the code, one becomes the owner. Wrong codes count towards the sign-up limit.
- The person who runs the server sees **This installation**: versions, sizes, counts and states of services. It contains no names, entries or settings of any household, and gives no access to them.
- Owner-managed invitations, one-use hash-only invitation tokens, last-owner protection, inactive memberships, account device revocation and password rotation. Ordinary polling cannot overwrite a more recent household switch.
- Scoped hash-only API tokens with expiry, current membership revalidation and consistent revocation lock order. Bearer-authenticated integration routes, Telegram bearer requests, and exact proof-based Telegram/recovery entry points are CSRF-exempt. Telegram requests use an isolated session mapping and ignore browser cookies, so a cookie cannot supply authority to those exemptions.
- Outside assistants enter only through `/mcp`, only after the owner allows it, and only for adults. The permission page names the address that receives the answer, because a program chooses its own name. Codes work once, for two minutes, with PKCE; using one twice closes the connection. Refresh tokens rotate, and reuse of an old one closes the connection. Their access does not work on other routes. The server checks `Origin`, and discovery documents contain no household data.
- A cloud request is recorded before it is sent, and what is sent is byte for byte what was shown. Receipts and provider sign-ins are encrypted, under forced RLS, readable only by their person, and deleted when that person leaves. A person's choice of where messages go is never replaced by another one.
- Transactional outbound metadata events, exact operator-approved webhook destinations, HMAC signatures, stable delivery identifiers, bounded retries, fair household scheduling and a total request deadline. Record values and private summaries are excluded from outbound events.
- Notification payloads are assembled from currently permitted source data at read time. Revoked/archived source records stop appearing. Recipients always belong to the household.
- Input, record, query, model context, response-size, and operation-count limits. Username/client-address exponential backoff plus server request limits. Authenticated password changes and registration have separate budgets. No model-induced recursive workflows.
- Local/cloud endpoint is an operator setting, never a model field. HTTP redirects and environment proxy inheritance are disabled in provider calls. Cloud endpoints require HTTPS and two explicit installation/household switches.
- Application source and bundled fonts remain local. Conversation prompts and provider secrets are not logged. Agent turns retain a request hash and their result; ChangeSets retain source snapshots for undo.

## Limits to understand

The database contains readable household data and historical snapshots. This is **not end-to-end encryption** or a sealed cryptographic vault. `sealed` is a model-disclosure flag, not encryption. Use encrypted disks and encrypted offsite backups for sensitive installations; database and host administrators remain trusted.

RLS limits accidental unscoped access by the runtime role; it does not protect against a fully compromised application that can choose a new tenant setting, nor against a database superuser. The provider adapter shares a process with the application. Process separation is a future hardening option, not a property of this release.

An authorized adult can deliberately place information in a shared page's static text. Static page content is shared authored content; dynamic data bindings are re-authorized on every read. Do not treat policy checks as an automatic information-flow classifier for prose written by an authorized member or model. Initial cloud context omits records, page narratives, and the names of members and the household. A name somebody types into a message or an entry can still be sent; the preview shows it. Cloud record reads require both operator cloud enablement and two owner consents: external inference and separately record access. Reads use the actor's permissions and cloud field filtering, including sealed predicates/aggregates. Turning off consent during inference prevents subsequent reads and commits. Existing households migrate with record consent off.

Local mode relies on the operator's local endpoint remaining local. Cloud model names and Ollama remote-alias metadata are rejected, but a custom proxy can still forward traffic; network egress restrictions are the stronger enforcement. A user can also explicitly type sensitive text into a cloud prompt; field redaction cannot retract that text.

Undo is same-actor and validates current authority plus resource snapshots. Later changes to other items do not block it; a later change to the same item does. Conflict and undo messages name only items the caller may read. Undo retains history and does not erase records. Account and household retention are described below.

Passkeys complement password login using verified WebAuthn ceremonies. Separate second-factor MFA, email verification and recovery email are not implemented. Invitations and account creation are implemented; production open registration is disabled by default, with invitations available after owner bootstrap. Linked accounts with a started bot DM can recover through a ten-minute, three-attempt Telegram code; unlinked accounts still need an operator recovery procedure. The controls target a trusted self-hosted installation; they do not constitute a public-SaaS certification or an independent professional security audit.


## Identity and local cache details

Registration intentionally reports that an existing username is unavailable. Username-based passkey options can reveal credential availability. This is documented enumeration behavior for a self-hosted household installation; open public registration remains disabled by default. Authentication errors otherwise avoid revealing whether a password or account is wrong.

Client addresses are taken from the socket peer unless that peer is in `TRUSTED_PROXY_CIDRS`. The bundled Caddy proxy replaces `X-Real-IP` with the connection address; callers cannot choose their throttle bucket through a forwarded header. The API port must remain internal, and a custom proxy must preserve this overwrite policy.

An opted-in offline snapshot is readable by someone with access to that browser profile. No server can revoke a disconnected copy until the device reconnects. Logout and known household/member/role changes clear cached data. Use this feature only on a trusted device. Files are not part of the offline copy.

## Photos, videos and files

- **Type.** The content decides, not the name or what the browser claims. Accepted: PNG, JPEG, WebP, HEIC, MP4, MOV, WebM, MP3, M4A, OGG, WAV, PDF, plain text and CSV. SVG, HTML and Office files are refused. Photos over 60 million pixels are refused before they are decoded.
- **Antivirus.** Every file is scanned before it can be used, and a scanner that does not answer means no upload. ClamAV reads at most 95 MB at a time. Larger photos, PDFs and texts are refused. Larger **recordings are scanned in overlapping pieces of 95 MB**. This finds known signatures inside a piece, but it is weaker than one scan of the whole file.
- **Without antivirus.** `FILE_SCANNER=off` accepts files unchecked. The app says "Not checked for viruses" beside each of them. Choose it only when you know what that means.
- **Location.** The pictures shown in the app contain no camera or location data. **The original stays as it was uploaded**, so a downloaded photo or video can still tell where it was taken.
- **Access.** Each request checks the current permission. Answers are private, revalidated on every use and never kept by a shared cache. Signing out clears the browser's cache. Files are sent with `nosniff` and their own restrictive policy, and only pictures, recordings, PDF and text are shown inside the app.
- **Telegram tickets.** Inside Telegram an address contains a signed ticket for one file and one session. It works for 12 hours and stops when the session or the membership ends. Whoever has the address in that time can open the file, so do not pass it on.
- **Models.** No file, picture or file content is ever sent to a model, on this server or in the cloud. The assistant sees only that a field holds files.
- **Deleting for good.** An owner can delete removed files. This cannot be undone. Older backups still contain them until those backups expire.


## Telegram and account lifecycle

Telegram launch data is verified using HMAC, a bounded age, strict field parsing and
constant-time digest comparison. Bearers are random, stored only as hashes, expire after
12 hours, ignore cookies and appear in the device list. Raw launch data and bearer values
never enter logs or URLs. Linking tickets, bind codes and confirmation/recovery tokens are
one-use and purpose-bound. Security confirmations are tied to the requesting session and
current password hash. New household owners require a password; invited Telegram members
may begin without one and receive a persistent password setup prompt.

Bot updates enter a deduplicated encrypted inbox. The worker is the only bot processing path;
a voice message creates an encrypted transcript preview, never an immediate AI command.
Run checks the sender, selected household and current membership again. Telegram identity
messages containing recovery codes are encrypted while queued and cleared after delivery or
expiry. Template/data changes, including bot changes, all use the existing executor.

Personal Telegram reminders are reauthorized against the recipient at send time. Group
messages name only household-visible, unsealed records with household-readable types and
title fields; restricted items contribute only a count. Activity posts carry metadata, not
role-bound AI summaries. Linking Telegram opts into that external delivery channel; the
bot's own messages and Telegram's infrastructure are outside the installation's local storage.

Account export is a private streamed ZIP of current readable household data, the user's
role-bound receipts/replies and profile. It is rate limited to once per ten minutes and bounded
to 256 MB of JSON. It does not include other members' private data or historical snapshots.
Account deletion requires current password or linked Telegram confirmation, refuses the last
active owner, anonymizes the identity, disables memberships and revokes credentials. Shared
household records and the anonymized author reference remain for the other members.

Household deletion requires an owner, proof and the exact household name. Access is lost
immediately. Owners may restore for seven days; at the deadline restoration stops. The worker
then removes tenant rows and private file objects, retrying failures. Existing API tokens,
invitations and outbound bindings do not automatically revive on restore. A sole owner must
transfer ownership, or wait for deletion/purge, before account deletion.

Backups retain 14 daily and 8 weekly recovery points independently of live deletion. Older
snapshots can contain deleted data and deleted files. When restoring a snapshot, reapply later deletion/revocation
requests before reopening the service. Store dumps, private `.env` and restic keys securely;
see [the operations runbook](runbook.md).

## Operational privacy

Application logs contain allow-listed JSON metadata and registered route templates, never
raw paths/query parameters, request bodies, prompts, transcripts, tokens, record values or
exception messages. Caddy generates and overwrites the request ID. Optional Sentry disables
PII, automatic integrations, locals, request bodies, breadcrumbs and tracing; the outgoing
event is rebuilt from a strict allowlist. Metrics expose aggregate counters only, are checked
against raw internal peers, and are blocked entirely at the public proxy route.
