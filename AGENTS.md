# Rules for anyone changing this project, human or AI

Household is a self-hosted app any family can shape for any purpose: money, films, documents,
health, home movies, or something nobody here thought of. The product is the set of building
blocks. A family's subject is data: their collections, pages, reminders and templates.

## The test for every change

Name two unrelated purposes that need it. If only one does, it is not a core feature.

- A request for one household is a test of the building blocks. When they cannot express it, extend
  a block so the whole class of requests works. Never add a block, prompt line, endpoint, screen or
  default for that one request.
- `daily_totals` is the example to avoid. One family asked for daily spending, so the contract got a
  component, a flag and a prompt paragraph that did only that. It had to be replaced by grouping.
- `tests/v1` enforces this. A new contract word must appear in two purposes, and the core may not
  name a subject, a language or a server. Do not edit `vocabulary.json` or loosen a check to pass:
  ask the owner.

## Where things go

| You have | It belongs in |
| --- | --- |
| A subject: budget, films, vaccines | `household/templates/*.json` |
| Words people read or say | `household/locales/`, `frontend/src/locales/` |
| Something a family needs that does not work yet | `tests/v1/purposes/*.json`, with its `gap` |
| A server address, timezone, currency or limit | `.env`, documented in `.env.example` |
| A new building block | `household_sdk/contracts.py`, then kernel, screens, assistant, tests |

## What must stay true

- Every change goes through `kernel.execute`: one lock, one transaction, history and undo.
- Model output is data checked by the contract. It is never code, SQL or HTML.
- Everything the assistant can do, a person can do on a screen with the assistant turned off.
- Permissions are checked for the person viewing, in the kernel. PostgreSQL row security stays forced.
- Saved household data keeps working after an upgrade.

## How to work

1. Read [docs/v1.md](docs/v1.md) and do one run only. Do not start the next one or add extras.
   Write other ideas under "Ideas" at the end of that file.
2. Before a new block, write the need in two purposes and watch it fail for the reason you expect.
3. Delete the `gap` from each need you close. The run is done when all of its needs pass.
4. Report what you ran and what you did not. Never describe an untested path as working.

## Checks

```sh
uv run ruff check . && uv run ruff format --check .
uv run pytest -q                      # add DATABASE_URL=postgresql://... for locks and row security
uv run pytest tests/v1 -q -rx         # open gaps, by run
cd frontend && npm run lint && npm run typecheck && npm run i18n:check && npm run format:check && npm test
uv run python scripts/eval_assistant.py --suite purposes    # real local model; run after prompt or contract changes
```
