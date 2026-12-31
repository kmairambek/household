# Model planning and configurable dashboards

The assistant's output is data, never executable code. Every binding, change and
query is re-authorised by the kernel as the current member. Explicit reversible
changes run as one versioned, undoable ChangeSet. The model has no database handles,
SQL, JavaScript, shell or external-write capability.

## Intent and replies

The intent gate checks dashboard/page/entity signals before considering record
commands. Natural phrasing that does not match the direct command tables gets one
bounded model classification using only the current message. Questions remain
read-only; old replies and record content cannot authorise writes. Bare “выполни”
or “do it” does not execute a pending plan: repeat the complete requested change.

`summary` is the 240-character audit title; `reply` is the complete answer, up to
3,500 characters. `limitation` explains unsupported requests. The UI and bot add a
status derived from the actual receipt, not the model's claim. Telegram splits
long replies at text boundaries instead of cutting them. Provider token-limit
responses fail before execution.

## Dashboard grammar 1.1

`ui.put_page` with key `home` replaces the household overview for permitted
viewers. Other keys define spaces. Account and security pages remain app code.
Queries support these household-local periods:

- `this_week`, `last_week`, `this_month`, `last_month`, `this_year`;
- `last_7_days`, `last_30_days`, `last_90_days`, `last_12_months`, `all_time`.

Rolling day periods include today; weeks start Monday. `last_12_months` means the
current calendar month and eleven preceding months. End dates are exclusive.
`compare: previous_period` compares whole periods, including complete prior
calendar months/years. A partial current month therefore compares with the whole
previous month, not the same number of elapsed days.

Aggregates are `count`, `sum`, `avg`, `min`, `max`; numeric aggregates require a
money/number field. Group by a choice, boolean or text field, or a date/datetime
with a `day`, `week`, `month` or `year` bucket. Date groups are zero-filled (empty
averages/minima/maxima are null). Category groups support top-N and an Other fold;
averages for Other are recomputed across its rows, not averages of averages.
Predicates also support `in` (at most 20 values) and `is_empty`.

```json
{
  "type_key": "expense",
  "period": {"kind": "last_30_days", "field": "date"},
  "aggregate": "sum",
  "aggregate_field": "amount",
  "group_by": {"field": "category", "top": 5, "others": true},
  "compare": "previous_period",
  "limit": 10
}
```

Aggregations use every authorised matching record before the display limit, however many there are.
A statement that takes longer than five seconds is stopped with a clear message, and date grouping has a
4,096-bucket ceiling. Private fields cannot filter, order, group or aggregate. Cloud access also
rejects sealed bindings. Cached offline results are historical snapshots.

A `chart` binds to a saved aggregate query: `bar`, `line`, `area`, `donut`, or
`progress`. All except progress need grouping; progress needs an ungrouped query
and positive target. Charts use inline SVG, theme colours and an accessible table.
Negative donut values show the table rather than misleading slices. `list` shows
a title plus up to two fields. Metrics can show previous values and deltas.
Blocks support full/half/third width; two or more blocks sharing a `rail` become a
touch-scrollable strip.

Legacy `period: current_month`, `date_field`, `group_by_day` and `daily_totals`
remain readable. Query normalisation happens in memory; deployment does not
rewrite stored pages. New model schemas exclude `daily_totals`.

## Starting something new

A request to keep something new ends with a collection, a table and a form in one ChangeSet. The
language tables decide first. When they do not recognise the message, or it begins with a making word
but names no part of the app, the model classifies it. `create` needs no second flag, because an empty
collection touches nothing saved and can be undone. Every other change still needs an explicit request.

The model is told when nothing is saved yet. In that case a question gets an answer and no lookup. The
draft compiler picks an unused key, counting removed collections, and refuses a second collection with
the same name. The reply always says who can see the new collection. Hidden fields are never sent to a
model.

`scripts/eval_assistant.py --suite purposes` and `--suite unseen` measure this on a live model. Never
tune prompts or word lists on the unseen cases.

## Visual editor

Adults and owners can choose **Edit page** on a space or the homepage, with the
assistant off. Add blocks, choose a collection or saved query, configure the full
query grammar and see a live authorised preview. Move blocks with arrows or drag,
set widths/rails, title, description and menu order, then **Save page**.

One request saves scoped queries (`q_<page>_<block>`, bounded deterministic keys)
and the page together. Shared source queries are copied so editing a block does
not alter another page. The editor remembers the version it opened. If
someone else saves this page meanwhile, it says so and has to be reopened; other changes do not matter. An uncertain network retry reuses the same
idempotency key. **Activity → Undo** reverses the whole save.

Save first, then **Ask assistant about this page** to open the assistant with the
current page key. The same key is carried by the normal global assistant, including the default homepage before a custom home page exists.

## One question back

A request may not say what it is about. "Create a new list" is recognised from the words alone,
without a model. A model can also return `question` with its draft. Either way nothing is applied, and
the server keeps the unfinished request in a `HeldDraft` for ten minutes. Only the same person can
answer, and only through the same AI service. The app sends the question's `id` as `answers` and shows
which question is being answered; **Ask something else** sets it aside. In a Telegram chat, a message
that is a complete command starts a new request instead. There is never a second question about the same
request.

## What the app reads itself

Some words leave no room for interpretation, and a small model still gets them wrong now and then. The app
reads them from the language files after the model has answered, and they win: "remind us" and "remind
me", "every three months", whether to be early at all, and what a command names first, so "a list with reminders" is a list and "a
reminder about the list" is a reminder. The reply about a new space is written by the app from what was
saved, because a model tends to invent entries and totals.

## A model for each job

`AI_SMALL_MODEL` is optional. When it is set, that local model settles what a message asks for, and the
model chosen under **Connections** does the rest. The small model always runs on the local service, so
with a cloud model one request fewer leaves the server. If it does not answer, the chosen model decides.

## Compact model drafts

Each job has a small draft of its own, and trusted code turns it into operations:

| The message asks for | Draft | Becomes one change with |
| --- | --- | --- |
| A place for something new | `SpaceDraft` | a collection with any kind of field, its page with any kind of block, its reminders |
| A page or dashboard | `PageDraft` | new collections if needed, queries, the page |
| A reminder about something saved | `ReminderDraft` | the reminder, and a date field if one is missing |
| Anything else | `Plan` | the operations or queries themselves |

A block that a new collection has nothing to fill with is left out and named in the reply. The page
draft contains new
collections and flat blocks. Trusted compilation derives keys and date/numeric
defaults, validates references and emits type declarations, queries and the page
in dependency order. Existing blocks are preserved by default.

Drafts accept a redundant title in list fields; the compiler removes the duplicate.
Categorical groups ignore an inapplicable date bucket. A metric with an explicit
grouping or target compiles to a chart so that those instructions remain visible.
A target of zero means there is no goal, so the block shows the number itself.
A singleton swipe hint pairs with another chart of the same collection when available; otherwise the ineffective hint is removed. Quoted "null" references normalise only when no real field has that name. The kernel still validates the final strict contract. Unsupported expressions,
joins and generated code require an honest limitation, not execution.

The model receives compact permitted type summaries and page names instead of full
page bodies. The system prompt describes the general contract, with no household-
specific homepage recipe. Empty builds without a limitation and invalid drafts
get one correction round; rejected drafts never partially commit.

## Reproducible evaluation

```sh
uv run python scripts/eval_assistant.py --model qwen3:4b --output .local/dashboard-eval.json
uv run python scripts/eval_assistant.py --model qwen3:4b --suite spaces
```

The other suites are `purposes`, `unseen`, `fields` and `reminders`. Results are in [v1.md](v1.md).

This uses real Ollama and the production intent/compiler/kernel path in a fresh
temporary SQLite database, never your household. Twenty Russian/English requests
live in `tests/evals/dashboards.jsonl`; each also has a reference draft checked by
unit tests for application and undo. The script reports both valid committed plans
and requested-shape matches, plus latency and model-call count. Synthetic model
responses are written alongside the report for diagnosis. `--case 1` runs only
the original request. PostgreSQL RLS is verified separately in CI.
