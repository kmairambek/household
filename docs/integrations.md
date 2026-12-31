# Connect an outside agent or service

The integration surface has two parts: revocable inbound REST capabilities and signed outbound change notifications. Vendor-specific OAuth adapters are not bundled. Provider credentials, webhook destination approval and privileged household settings are controlled by the human owner/operator; models cannot configure them.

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
