# Household

A self-hosted app your family can shape for any purpose: money, films, documents, health, home
movies, or something nobody here thought of. You build collections, pages, reminders and dashboards
on screen, from a template, or by asking an assistant that can run on your own computer.

- **Your data stays with you.** One Docker Compose file on your own machine or server.
- **Works without AI.** Everything the assistant can do, a person can do on a screen.
- **Made for several people.** Separate accounts, private entries, and a page view of your own.
- **Nothing is lost.** Every change is recorded and can be undone. Removed things can come back.
- **Also in Telegram**, as a Mini App and a bot, if you want it.

The app is close to version 1.0. [The road to v1](docs/v1.md) lists what works and what is missing.

## Try it

You need Docker with Compose. For a local assistant, also install [Ollama](https://ollama.com).

```sh
python3 scripts/local.py up               # or: up --simulator, to skip the model
```

Open **http://localhost:8088**. The demo accounts and their passwords are written to
`.local/LOCAL-ACCESS.md`, which Git ignores. Never use them on a public server.

```sh
python3 scripts/local.py status
python3 scripts/local.py down             # keeps your data
python3 scripts/local.py up --lan         # also reachable from a phone on your network
```

Then follow the [local walkthrough](docs/local-testing.md).

## Run it for your family

[Deploy](docs/deployment.md) on a server with your own domain, then use the
[runbook](docs/runbook.md) for backups, upgrades and restores. The optional
[Telegram guide](docs/telegram.md) sets up the bot.

People have one of four roles. An **owner** manages people and connections. An **adult** builds
collections and pages. A **member** adds and changes entries. A **viewer** can only look. The server
checks permissions for the person asking, every time.

## Connect an assistant

Set a local model in `.env`:

```dotenv
AI_PROVIDER=local
AI_MODEL=qwen3:8b
AI_LOCAL_BASE_URL=http://host.docker.internal:11434/v1
AI_LOCAL_MODELS=qwen3:4b,qwen3:8b
```

```sh
ollama pull qwen3:8b
docker compose up -d api worker
```

A second, smaller model can settle what each message asks for: set `AI_SMALL_MODEL`. It is optional.

On Linux, Ollama must listen on an address the Docker network can reach. Keep that address closed to
everyone else.

A cloud model needs an HTTPS `AI_CLOUD_BASE_URL`, `AI_CLOUD_MODELS`, `AI_API_KEY` and
`AI_ALLOW_CLOUD=true`. An owner must then also allow it for their household under **Connections**.
What is sent and what never leaves is described in [security](docs/security.md).

Each person decides under **Connections** where their own messages go, and sees the exact text before a
cloud request leaves the server.

You can also work the other way round: let Claude, ChatGPT or another assistant you already use read and
change your household. See [connect an assistant](docs/integrations.md#claude-chatgpt-and-other-assistants).

Models make mistakes. Their answer is data that the app checks like any other change. It is never run
as code, SQL or HTML.

## How it works

Django-Bolt, PostgreSQL and React. A small Python package, `household_sdk`, defines the `household.v1`
contract. Every change, whether from a person, the assistant or another program, is one checked
request. The kernel locks the household, applies all of it or none of it, and records it for undo.
PostgreSQL row security separates households.

- [Architecture](docs/architecture.md) and [security](docs/security.md)
- [Connect your own programs](docs/integrations.md)
- [How the assistant plans](docs/assistant-planning.md)
- [Templates](docs/templates.md): give your setup to others, or write one
- [Languages and speech](docs/languages.md)

## Change the code

Read [AGENTS.md](AGENTS.md) first, whether you are a person or an AI. It explains what belongs in the
app: building blocks that serve any purpose, not features for one.

```sh
uv sync --frozen && uv run pytest -q      # SQLite; add DATABASE_URL=postgresql://... for locks and row security
uv run ruff check . && uv run ruff format --check .
cd frontend && npm ci && npm test && npm run lint && npm run typecheck && npm run i18n:check && npm run build
```

Python 3.13, uv, Node 24 and PostgreSQL 17 are the tested versions. For frontend work, run the backend
on `127.0.0.1:8091` with `DJANGO_DEBUG=true` and use `npm run dev`.

## Licence

[MIT](LICENSE)
