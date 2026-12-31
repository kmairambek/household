# Connect an outside agent or service

The integration surface has three parts: outside assistants through the Model Context Protocol (MCP), revocable inbound REST tokens, and signed outbound change notifications. Assistants such as Claude and ChatGPT connect through `/mcp`. Provider credentials, webhook destination approval and privileged household settings are controlled by the human owner/operator; models cannot configure them.

## Claude, ChatGPT and other assistants

The assistant you already pay for can read the household and change it, with your own permissions.

1. The server needs a public HTTPS address. Claude and ChatGPT on the web call it from their servers.
2. The owner opens **Connections → Connect Claude or ChatGPT** and allows outside assistants.
3. Add the address shown there, `https://your-household.example/mcp`, as a custom connector. In Claude,
   that is under Settings, Connectors. In ChatGPT, turn on developer mode in the connector settings first.
4. The assistant opens a page of your household. Sign in, check who asks, and choose whether it may save
   changes. Only adults can connect an assistant.

| Tool | Does | Needs |
| --- | --- | --- |
| `describe_household` | Collections, fields, pages, reminders and recent changes | read |
| `find_entries` | One filtered, sorted or grouped query | read |
| `propose_change` | Checks a change and says what it would do. Saves nothing | write |
| `apply_change` | Saves a proposal made in the last 30 minutes, once | write |
| `undo_change` | Undoes one of your own changes | write |

Sealed fields and collections are left out, and so are the names of members and the household. When the
assistant rewrites a page or collection, the server puts its sealed parts back. Changes appear in Activity
as **Outside assistant**. Access lasts an hour and renews itself for up to 90 days. End it with **Revoke**,
or by turning outside assistants off, which disconnects all of them.

What the assistant reads goes to the company that runs it, under your account there.

**Programs on your own computer** do not need a public address. Create an access token in Connections and
let the program start the bridge, which needs only Python:

```json
{
  "mcpServers": {
    "household": {
      "command": "python3",
      "args": ["/path/to/household/scripts/mcp_bridge.py", "--url", "http://localhost:8088"],
      "env": { "HOUSEHOLD_API_TOKEN": "hh_…" }
    }
  }
}
```

For developers: the server speaks MCP 2026-07-28 and the older handshake (2025-03-26 to 2025-11-25) over
stateless HTTP. Sign-in is OAuth 2.1 with PKCE, dynamic registration, rotating refresh tokens and the
`iss` parameter. `MCP_ALLOWED_ORIGINS` lists the websites that may call `/mcp` from a browser.

### Check a real connection

The tests use a stand-in for the assistant. After installing on a public address, check once by hand:
connect it, ask what is in the household, ask for a new entry, see it in Activity, undo it, and revoke the
connection.

## Your own ChatGPT plan inside the app

`AI_ALLOW_CLOUD=true` and the owner's cloud permission let each adult connect their own ChatGPT plan under
**Connections → Where your messages go**. Only that person's messages use it, within their plan's limits.
This uses the sign-in OpenAI publishes for open-source apps. It is a preview: OpenAI may change it, and
sends paid or hosted services to a separate request form. The tokens are encrypted and never reach a
browser. This has been tested only against a stand-in for OpenAI's servers.

When the app does not run on your own computer, the sign-in ends on a `127.0.0.1` page that does not open.
Copy that page's address into the app to finish.

## Inbound API and Python SDK

Create a token in **Connections → API access**. Select `read` for schema/state/query access, and add `write` for changes/undo. Tokens expire, are displayed once, and are stored as SHA-256 digests. Requests use `Authorization: Bearer hh_…`. Browser cookies are not accepted on these routes; CSRF exemption is confined to these bearer-only operations.

| Method | Path | Scope |
| --- | --- | --- |
| GET | `/api/integration/v1/state` | read |
| GET | `/api/integration/v1/schema` | read |
| POST | `/api/integration/v1/query` | read |
| POST | `/api/integration/v1/changes` | write |
| POST | `/api/integration/v1/changes/{id}/undo` | write |

Every request refreshes the active membership and permissions. Authentication and revocation use the same household lock order; a token validated before waiting for the lock is revalidated afterward. Current field policies, version preconditions, batch limits, idempotency and RLS apply identically to browser, model and external SDK writes. Tokens cannot change memberships, model settings, invitations or credentials.

```python
import os
from household_sdk.client import HouseholdClient
from household_sdk.contracts import Query

with HouseholdClient("http://127.0.0.1:8088", token=os.environ["HOUSEHOLD_API_TOKEN"]) as home:
    print(home.describe()["household"])
    print(home.query(Query(type_key="grocery", aggregate="count")))
```

Codex or another agent can author a JSON plan containing `summary` and `operations`, then submit it through the same boundary:

```sh
# Set HOUSEHOLD_API_TOKEN privately in your shell, using the token copied once.
uv run python scripts/agent_bridge.py /absolute/path/to/plan.json
```

The bridge writes `plan.json.request.json` before sending and reuses that exact request after a crash or transport retry. `409 version_conflict` means an item in your change was changed after the version you read; changes to other items do not cause it. Re-plan against current state and use a new plan file. It does not provide a Codex subscription endpoint, impersonate this conversation, or execute generated code inside the application.

## Outbound webhooks

The operator sets `WEBHOOK_ALLOWED_URLS` to comma-separated **exact HTTPS destinations** and recreates API/worker containers. An owner can then add an allowed destination under Connections. URL credentials, query strings, fragments and redirects are rejected. The only HTTP exception is the bundled receiver hostname in local debug mode. Approving a destination trusts its operator, DNS and infrastructure; approve only services you control or intentionally use.

`changes.committed` is queued inside the same transaction as a successful ChangeSet. A change that only arranges someone's own view of a page sends nothing, so versions in events can skip a number. Rollback removes the event too. Notifications include protocol, household ID, change ID, version, operation count and timestamp. They exclude record data, historical snapshots and free-text summaries. A recipient that needs records must separately use an appropriate scoped token.

Each delivery includes:

```text
X-Household-Delivery: <stable delivery UUID>
X-Household-Signature: t=<unix seconds>,v1=<hex digest>
```

The digest is HMAC-SHA256 of `timestamp + "." + raw_request_body`, keyed by the one-time displayed webhook secret. Verify with constant-time comparison, reject timestamps outside a five-minute window, and deduplicate the stable delivery ID. The reference implementation is `deploy/webhook_receiver.py`.

Delivery is at least once. The worker uses row leases, at most six attempts, exponential backoff, a twelve-second total network deadline and a two-minute recovery lease. It rotates households and handles at most five entries per household per pass, fifty entries overall; cancellations count toward the budget. A disabled connection or loss of its creator's owner permission cancels queued deliveries. An HTTP request already in flight cannot be recalled. Failed deliveries remain visible in Connections; send a fresh test after correcting configuration.

Webhook signing keys derive from the installation secret and connection ID. Rotating `DJANGO_SECRET_KEY` also rotates these keys; create replacement webhook connections and update receivers during that procedure. The keys are not encryption keys for household data.

## External AI provider

Configure `AI_CLOUD_BASE_URL=https://your-service/v1`, `AI_CLOUD_MODELS=<allowed model IDs>`, `AI_API_KEY`, and `AI_ALLOW_CLOUD=true` in the operator's `.env`. Recreate the API. An owner selects a model and enables that household's disclosure switch in Connections.

The adapter uses `/models` for a readiness probe and `/chat/completions` with JSON output for planning. Services vary in model names and JSON-mode support; run the connection check and actual configuration/CRUD requests before relying on it. No live external provider call is required for local testing. Stored record queries are disabled by default. A separate owner opt-in in Connections permits bounded, actor-authorized, unsealed record queries; sealed filter/order/aggregate fields are also denied. Consent is rechecked after each model call and before reading or committing.

Each person sees the exact text of a cloud request before it leaves, unless they turn that off, and can read what was sent for 30 days. The bot cannot show the text, so cloud requests from Telegram are refused while the preview is on. `household/providers.json` holds what a provider says about training and retention, with the date somebody last checked it. Update the date only after reading the linked page again.
